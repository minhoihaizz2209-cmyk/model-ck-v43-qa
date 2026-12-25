"""Kiểm tra độc lập V4.3: tính lại từ CSDL bằng SQL riêng rồi so với API đang chạy. Không dùng code của v43/.

  py -3.13 scripts/check_v43.py [http://127.0.0.1:8768] [đường dẫn CSDL]
"""
import json
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
root = Path(__file__).resolve().parent.parent
url = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8768"
db = Path(sys.argv[2]) if len(sys.argv) > 2 else root / "data" / "research.db"
get = lambda p: json.load(urllib.request.urlopen(url + p, timeout=60))
for _ in range(30):
    try:
        health = get("/health")
        break
    except urllib.error.HTTPError as e:
        sys.exit(f"KHÔNG ĐẠT: /health trả HTTP {e.code}")
    except OSError:
        time.sleep(.5)
else:
    sys.exit("KHÔNG ĐẠT: máy chủ không trả lời")
con, bad = sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True), 0
one = lambda sql, *a: con.execute(sql, a).fetchone()[0]


def check(name, ok):
    global bad
    bad += not ok
    print("ĐẠT       " if ok else "KHÔNG ĐẠT ", name)


# 1. phong bì nguồn dữ liệu trên mọi route, không route nào trả 5xx, không route giá nào nhận là trực tuyến
META = {"data_source", "data_status", "as_of_timestamp", "fetched_at", "is_stale", "stale_reason"}
STAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+07:00$")
routes = ["/health", "/api/system/version", "/api/home", "/api/book", "/api/position?s=FPT", "/api/market", "/api/symbol?s=FPT", "/api/news", "/api/forecasts", "/api/history?h=5",
          "/api/performance", "/api/memory", "/api/live", "/api/agents", "/api/settings"]
got, wrong = {}, []
for r in routes:
    try:
        got[r] = get(r)
        m = got[r].get("meta") or {}
        if set(m) & META != META or not STAMP.match(m["as_of_timestamp"]) or not STAMP.match(m["fetched_at"]) or m["data_source"] not in ("SSI_FC_DATA", "LOCAL_DB", "MODEL_ENGINE", "DEMO_FIXTURE") \
                or m["data_status"] not in ("LIVE", "DELAYED", "CACHED", "SIMULATED", "PREDICTED", "DEMO"):
            wrong.append(r + ": phong bì thiếu hoặc sai")
    except urllib.error.HTTPError as e:
        wrong.append(f"{r}: HTTP {e.code}")
check(f"{len(routes)} route GET: đều trả 200 kèm phong bì nguồn dữ liệu đủ 6 trường, giờ +07:00" + ("" if not wrong else " -> " + "; ".join(wrong)), not wrong)
if wrong:
    sys.exit(1)
last = one("SELECT max(date) FROM prices")
price_routes = ["/api/home", "/api/book", "/api/market", "/api/symbol?s=FPT", "/api/forecasts", "/api/performance"]
check(f"giá mới nhất {last}: không route giá nào mang nhãn LIVE; /health báo không có giá thời gian thực",
      all(got[r]["meta"]["data_status"] != "LIVE" for r in price_routes) and health["realtime"] is False and health["latest_price_date"] == last)
check("sổ danh mục mang nhãn SIMULATED, dự báo mang nhãn PREDICTED", got["/api/book"]["meta"]["data_status"] == "SIMULATED" and got["/api/forecasts"]["meta"]["data_status"] == "PREDICTED"
      and got["/api/home"]["data"]["book"]["provenance"]["data_status"] == "SIMULATED" and got["/api/home"]["data"]["insights"]["provenance"]["data_status"] == "PREDICTED")
age = (time.time() - time.mktime(time.strptime(last, "%Y-%m-%d"))) / 86400
check(f"giá cũ {age:.0f} ngày: các route giá đều báo is_stale", age < 4 or all(got[r]["meta"]["is_stale"] and got[r]["meta"]["stale_reason"] for r in ("/api/home", "/api/book", "/api/market")))

# 2. sổ tiền: tính lại NAV, tiền mặt, lãi/lỗ bằng SQL
K = 1000
dep, wd = (one("SELECT coalesce(sum(amount), 0) FROM ledger WHERE kind=?", k) for k in ("DEPOSIT", "WITHDRAW"))
buys = one("SELECT coalesce(sum(amount + fee), 0) FROM ledger WHERE kind='BUY'")
sells = one("SELECT coalesce(sum(amount - fee - tax), 0) FROM ledger WHERE kind='SELL'")
cash = dep - wd - buys + sells
qty = dict(con.execute("SELECT symbol, sum(quantity) FROM positions WHERE book='SIM' GROUP BY symbol"))
for s, q in con.execute("SELECT symbol, sum(quantity) FROM ledger WHERE kind='SELL' GROUP BY symbol"):
    qty[s] -= q
value = sum(round(q * one("SELECT close FROM prices WHERE symbol=? ORDER BY date DESC LIMIT 1", s) * K) for s, q in qty.items() if q)
opening = one("SELECT coalesce(sum(quantity * buy_price * 1000), 0) FROM positions WHERE book='SIM' AND lot_id NOT IN (SELECT lot_id FROM ledger WHERE lot_id IS NOT NULL)")
contributed = dep - wd + opening
s = got["/api/book"]["data"]["summary"]
check(f"tiền mặt {cash:,.0f} đ = nạp − rút − mua (gồm phí) + bán (trừ phí, thuế)".replace(",", "."), abs(s["cash"] - cash) <= 1)
check(f"NAV {cash + value:,.0f} đ = tiền mặt + số cổ còn lại × giá đóng cửa {last}".replace(",", "."), abs(s["nav"] - (cash + value)) <= len(qty))
check(f"vốn góp ròng {contributed:,.0f} đ; lãi/lỗ đã thực hiện + chưa thực hiện = NAV − vốn góp".replace(",", "."),
      abs(s["contributed"] - contributed) <= len(qty) and abs((s["realized"] + s["unrealized"]) - (cash + value - contributed)) <= 2 * len(qty) + 2)
gross = dep + opening                                       # tổng vốn đã góp, không trừ tiền rút (G43-05)
check(f"lợi nhuận lũy kế {(cash + value - contributed) / gross:+.2%} từ {s['baseline_date']} = (NAV − vốn góp ròng) / tổng vốn đã góp" if gross else "chưa có vốn góp",
      not gross or abs(s["cum_return"] - (cash + value - contributed) / gross) < 1e-6)
check("trang đầu dùng đúng các số của sổ", got["/api/home"]["data"]["book"]["summary"] == s)
held = {h["symbol"]: h for h in got["/api/book"]["data"]["holdings"]}
check(f"{len(held)} vị thế: số lượng và giá khớp CSDL", set(held) == {k for k, q in qty.items() if q} and all(
    h["quantity"] == qty[k] and h["price"] == one("SELECT close FROM prices WHERE symbol=? ORDER BY date DESC LIMIT 1", k) for k, h in held.items()))
check("phí, thuế trong sổ: thuế chỉ có ở lệnh bán và bằng 0,1% giá trị bán", one("SELECT count(*) FROM ledger WHERE (kind<>'SELL' AND tax<>0) OR (kind='SELL' AND abs(tax - amount * 0.001) > 1)") == 0)
check("mọi lệnh mua bán trong sổ là bội số lô 100 hoặc bán hết phần lẻ", one("SELECT count(*) FROM ledger WHERE kind='BUY' AND quantity % 100 <> 0") == 0)

# 3. bảng giá: giá, tham chiếu, mã màu
days = [r[0] for r in con.execute("SELECT DISTINCT date FROM prices ORDER BY date DESC LIMIT 2")]
m, mism = got["/api/market"]["data"], []
for r in m["rows"]:
    c, ref = (one("SELECT close FROM prices WHERE symbol=? AND date=?", r["symbol"], d) for d in days)
    pct = c / ref - 1
    color = "CEILING" if pct >= 0.0695 else "FLOOR" if pct <= -0.0695 else "UP" if c > ref else "DOWN" if c < ref else "REF"
    if (r["close"], r["ref"]) != (c, ref) or (r["color"] != color and abs(abs(pct) - 0.07) > 0.004) or not c * 0.93 - 1e-9 <= r["next_floor"] <= c <= r["next_ceiling"] <= c * 1.07 + 1e-9:      # trần/sàn phiên tới tính từ giá đóng cửa, nằm trong ±7%
        mism.append(r["symbol"])
check(f"bảng giá {len(m['rows'])} mã phiên {days[0]}: giá, tham chiếu, mã màu khớp CSDL; trần/sàn phiên tới trong ±7%" + (f" -> lệch: {mism}" if mism else ""), not mism and len(m["rows"]) == one("SELECT count(DISTINCT symbol) FROM prices WHERE date=?", days[0]))
check("độ rộng thị trường: năm nhóm màu cộng lại bằng số mã", sum(m["breadth"][k] for k in ("CEILING", "UP", "REF", "DOWN", "FLOOR")) == m["breadth"]["total"] == len(m["rows"]))
ix = con.execute("SELECT date, close FROM market WHERE series='VNINDEX' AND date<=? ORDER BY date DESC LIMIT 1", (days[0],)).fetchone()
check(f"VN-Index {ix[1]:.2f} ngày {ix[0]} khớp CSDL; VN30, HNX, UPCoM ghi là không có", m["index"]["close"] == ix[1] and len(m["unavailable_indices"]) == 3)

# 4. kiểm toán mô hình: các loại bản ghi không trộn, n khớp CSDL
p = got["/api/performance"]["data"]
seg = {x["key"]: x for x in p["segments"]}
n = lambda parts: {f"T+{h}": one(f"SELECT count(*) FROM replay_forecast WHERE model=? AND protocol=? AND part IN ({','.join('?' * len(parts))})", p["model_version"], f"D{h}", *parts) for h in (1, 5, 10)}
check("5 loại bản ghi tách riêng; số dự báo trong mẫu, ngoài mẫu, tiến khớp CSDL; giao dịch thật n = 0", list(seg) == ["IN_SAMPLE", "BACKTEST_OOS", "LIVE_FORWARD", "PAPER", "LIVE_EXECUTED"]
      and all({k: v["sealed"] for k, v in seg[key]["counts"].items()} == n(parts) for key, parts in (("IN_SAMPLE", ["train", "val"]), ("BACKTEST_OOS", ["test"]), ("LIVE_FORWARD", ["open"]))) and seg["LIVE_EXECUTED"]["counts"] == {})
rows = con.execute("""SELECT f.p_up, f.p_down, f.ref, o.realized FROM replay_forecast f JOIN replay_outcome o USING (protocol, symbol, asof) WHERE f.model=? AND f.protocol='D5' AND f.part='test'""", (p["model_version"],)).fetchall()
d = [(u > dn) == (real > ref) for u, dn, ref, real in rows if u != dn and real != ref]
sc = p["backtest"]["horizons"]["5"]["test"]["score"]
check(f"T+5 ngoài mẫu: đúng hướng {sum(d)}/{len(d)} = {sum(d) / len(d):.1%}, khớp trang Lịch sử hiệu suất", sc["direction"]["n"] == len(d) and abs(sc["direction"]["accuracy_ci"][0] - sum(d) / len(d)) < 6e-4)
check("không dự báo nào được khóa sau khi kết quả của nó được ghi", one("SELECT count(*) FROM replay_forecast f JOIN replay_outcome o USING (protocol, symbol, asof) WHERE f.sealed_at > o.revealed_at") == 0)

# 5. phiên bản, trang đầu, khóa bí mật
v, f = got["/api/system/version"]["data"], json.loads((root / "config" / "version.json").read_text(encoding="utf-8"))
check(f"phiên bản {v['label']} build {v['build']} ({v['environment']}) lấy từ config/version.json", (v["version"], v["environment"], v["released"]) == (f["version"], f["environment"], f["released"]) and health["version"] == f["version"])
home = json.dumps(got["/api/home"]["data"])
check("trang TỔNG QUAN không chứa CPU, RAM, PID, log, số request", not any(k in home for k in ("cpu_pct", "ram_used", "backend_rss", '"pid"', '"logs"', "heartbeat")))
env = root / ".env"
secrets = [x.split("=", 1)[1].strip() for x in env.read_text(encoding="utf-8").splitlines() if "=" in x and not x.lstrip().startswith("#")] if env.exists() else []
secrets = [x for x in secrets if len(x) >= 8]
page = urllib.request.urlopen(url + "/", timeout=30).read().decode("utf-8")
check(f"trang cài đặt và file giao diện không chứa giá trị khóa nào trong .env ({len(secrets)} giá trị được dò)", not any(x in json.dumps(got["/api/settings"]) or x in page for x in secrets))
orders = {i["key"]: i["state"] for i in got["/api/settings"]["data"]["integrations"]}
check("đặt lệnh SSI ở trạng thái LOCKED", orders.get("ssi_orders") == "LOCKED")
sys.exit(1 if bad else 0)
