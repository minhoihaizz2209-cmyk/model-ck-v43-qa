"""Kiểm tra độc lập host đang chạy: tính lại số liệu thẳng từ DB, không dùng v4/core.py.

  python scripts/check_host.py data/v4_test.db [http://127.0.0.1:8765]
"""
import json
import sqlite3
import sys
import time
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")
db, url = sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8765"


def get(path):
    with urllib.request.urlopen(url + path, timeout=30) as r:
        return json.load(r)


for _ in range(20):
    try:
        health = get("/health")
        break
    except OSError:
        time.sleep(.5)
else:
    sys.exit("KHÔNG ĐẠT: host không trả lời")

con, bad = sqlite3.connect(f"file:{db}?mode=ro", uri=True), []


def check(name, ok):
    print(("ĐẠT       " if ok else "KHÔNG ĐẠT ") + name)
    if not ok:
        bad.append(name)


check(f"health ok, dữ liệu {health['data_kind']}", health["status"] == "ok")
check("số dòng giá khớp DB", health["price_rows"] == con.execute("SELECT count(*) FROM prices").fetchone()[0])
sql = """SELECT p.book || p.lot_id, round((x.close - p.buy_price) * p.quantity, 2), round((x.close / p.buy_price - 1) * 100, 2)
         FROM positions p JOIN prices x ON x.symbol = p.symbol
         WHERE x.date = (SELECT max(date) FROM prices WHERE symbol = p.symbol) AND x.date >= p.buy_date"""
want = {k: (a, b) for k, a, b in con.execute(sql)}
got = {r["book"] + r["lot_id"]: (r["pnl"], r["pnl_pct"]) for r in get("/api/portfolio") if r["pnl"] is not None}
check(f"lãi/lỗ của {len(want)} vị thế khớp phép tính SQL", want.keys() == got.keys() and all(abs(a - b) < .02 for k in want for a, b in zip(want[k], got[k])))
fc = get("/api/forecasts")
check(f"{len(fc)} dự báo có xác suất cộng bằng 1", all(abs(r["p_up"] + r["p_down"] + r["p_flat"] - 1) < 1e-9 for r in fc))
check("khoảng giá đúng thứ tự", all(r["q10"] <= r["q50"] <= r["q90"] for r in fc))
check("giá tham chiếu khớp giá đóng cửa trong DB", all(con.execute("SELECT close FROM prices WHERE symbol=? AND date=?", (r["symbol"], r["data_asof"][:10])).fetchone()[0]
                                                       == r["ref_price"] for r in fc))
check("dự báo chưa đến hạn không có kết quả", all((r["realized_price"] is None) == (r["resolved_at"] is None) for r in fc))
rep = get("/api/replay")
if rep:
    check("backtest cùng nhãn dữ liệu với DB", rep["kind"] == health["data_kind"])
    if rep["kind"] == "TEST":
        check("không tìm ra lợi thế giả trên bước ngẫu nhiên", all(g["verdict"] != "HON_MOC" for g in rep["groups"]))
sys.exit(f"{len(bad)} mục không đạt" if bad else 0)
