"""Kiểm tra độc lập V4.2: tính lại từ data/research.db bằng SQL riêng rồi so với API đang chạy. Không dùng code của v42/.

  python scripts/check_v42.py [http://127.0.0.1:8767]
"""
import json
import sqlite3
import sys
import time
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
url = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8767"
db = Path(__file__).resolve().parent.parent / "data" / "research.db"
get = lambda p: json.load(urllib.request.urlopen(url + p, timeout=30))
for _ in range(30):
    try:
        health = get("/health")
        break
    except OSError:
        time.sleep(.5)
else:
    sys.exit("KHÔNG ĐẠT: máy chủ không trả lời")
con, bad = sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True), 0


def check(name, ok):
    global bad
    bad += not ok
    print("ĐẠT       " if ok else "KHÔNG ĐẠT ", name)


last = con.execute("SELECT max(date) FROM prices").fetchone()[0]
check(f"health ok, không có giá thời gian thực, giá mới nhất {last}", health["status"] == "ok" and health["realtime"] is False and health["latest_price_date"] == last)
bt = get("/api/backtest")["backtest"]
for h in (1, 5, 10):
    for part in ("val", "test"):
        rows = con.execute("""SELECT f.p_up, f.p_down, f.ref, o.realized FROM replay_forecast f JOIN replay_outcome o USING (protocol, symbol, asof)
                              WHERE f.model='v42_baseline' AND f.protocol=? AND f.part=?""", (f"D{h}", part)).fetchall()
        d = [(u > dn) == (real > ref) for u, dn, ref, real in rows if u != dn and real != ref]
        s = bt["horizons"][str(h)][part]["score"]
        check(f"T+{h} {part}: {len(rows)} dự báo, đúng hướng {sum(d)}/{len(d)} = {sum(d) / len(d):.1%}",
              s["n"] == len(rows) and s["direction"]["n"] == len(d) and abs(s["direction"]["accuracy_ci"][0] - sum(d) / len(d)) < 6e-4)
check("mọi dự báo: giá tham chiếu là giá đóng cửa đúng ngày dự báo", con.execute(
    "SELECT count(*) FROM replay_forecast f LEFT JOIN prices p ON p.symbol=f.symbol AND p.date=f.asof WHERE f.model='v42_baseline' AND (p.close IS NULL OR p.close<>f.ref)").fetchone()[0] == 0)
check("mọi kết quả T+h là giá đóng cửa của đúng phiên thứ h sau ngày dự báo", con.execute(
    """SELECT count(*) FROM replay_outcome o JOIN replay_forecast f USING (protocol, symbol, asof)
       WHERE f.model='v42_baseline' AND (o.realized <> (SELECT close FROM prices p WHERE p.symbol=f.symbol AND p.date=f.due)
          OR (SELECT count(*) FROM prices p WHERE p.symbol=f.symbol AND p.date>f.asof AND p.date<=f.due) <> f.sessions)""").fetchone()[0] == 0)
check("không dự báo nào được khóa sau khi kết quả của nó được ghi", con.execute(
    "SELECT count(*) FROM replay_forecast f JOIN replay_outcome o USING (protocol, symbol, asof) WHERE f.sealed_at > o.revealed_at").fetchone()[0] == 0)
check("tập huấn luyện, kiểm định, ngoài mẫu không chồng ngày", con.execute(
    "SELECT count(*) FROM (SELECT asof FROM replay_forecast WHERE model='v42_baseline' GROUP BY asof HAVING count(DISTINCT part) > 1)").fetchone()[0] == 0)
ov = get("/api/overview")
for r in ov["rows"]:
    close = con.execute("SELECT close FROM prices WHERE symbol=? AND date=?", (r["symbol"], ov["run"]["asof"])).fetchone()
    sim = con.execute("SELECT sum(quantity * buy_price) / sum(quantity) FROM positions WHERE book='SIM' AND symbol=? GROUP BY symbol", (r["symbol"],)).fetchone()
    if close is None or close[0] != r["close"] or (sim is None) != (r["sim"] is None) or (sim and abs(sim[0] - r["sim"]["buy_price"]) > 1e-9):
        check(f"{r['symbol']}: giá trên trang khớp CSDL", False)
        break
else:
    check(f"{len(ov['rows'])} mã: giá đóng cửa và giá mua mô phỏng trên trang khớp CSDL", len(ov["rows"]) == 30)
val, cost = (con.execute(f"SELECT sum(quantity * {x}) FROM positions p WHERE book='SIM'").fetchone()[0]
             for x in ("(SELECT close FROM prices WHERE symbol=p.symbol ORDER BY date DESC LIMIT 1)", "buy_price"))
check(f"lãi/lỗ sổ mô phỏng {val / cost - 1:+.2%}", abs(ov["portfolio"]["metrics"]["pnl_pct"] - (val / cost - 1)) < 6e-5)
check("lượt chạy agent mới nhất đạt kiểm định, không đề xuất tỷ trọng", ov["run"]["status"] == "DAT" and ov["portfolio"]["metrics"]["weights_proposed"] is None)
sys.exit(1 if bad else 0)
