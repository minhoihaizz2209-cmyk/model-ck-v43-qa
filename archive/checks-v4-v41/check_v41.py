"""Tính lại kết quả tập khóa thẳng từ data/research.db, không dùng v41/ hay forecast_eval, rồi so với API đang chạy.

  python scripts/check_v41.py [http://127.0.0.1:8766]
"""
import json
import sqlite3
import sys
import time
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
url = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8766"
db = Path(__file__).resolve().parent.parent / "data" / "research.db"
get = lambda p: json.load(urllib.request.urlopen(url + p, timeout=20))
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


check(f"health ok, dữ liệu {health['data_kind']}", health["status"] == "ok" and health["data_kind"] == "RESEARCH")
api = get("/api/summary")["holdout"]["protocols"]
for proto in ("CAL7", "SES7"):
    for model in ("v4_baseline", "v41_agents", "v41_learn"):
        rows = con.execute("""SELECT f.p_up, f.p_down, f.p_flat, f.band, f.ref, f.q50, o.realized FROM replay_forecast f JOIN replay_outcome o USING (protocol, symbol, asof)
                              WHERE f.part='test' AND f.protocol=? AND f.model=?""", (proto, model)).fetchall()
        hit = n = 0
        brier = mae = 0.0
        for u, d, z, band, ref, q50, real in rows:
            r = 100 * (real / ref - 1)
            o = (r > band, r < -band, -band <= r <= band)
            brier += sum((p - x) ** 2 for p, x in zip((u, d, z), o)) / len(rows)
            mae += 100 * abs(real - q50) / ref / len(rows)
            if u != d and real != ref:
                n += 1
                hit += (u > d) == (real > ref)
        s = api[proto][model]["holdout"]["score"]
        a = s.get("direction", {"n": 0, "accuracy_ci": [0]})
        check(f"{proto} {model}: đúng hướng {hit}/{n} = {hit / max(n, 1):.1%}, Brier {brier:.4f}, MAE {mae:.2f}%",
              a["n"] == n and abs(a["accuracy_ci"][0] - hit / max(n, 1)) < 6e-4 and abs(s["brier"] - brier) < 6e-5 and abs(s["range"]["mae_pct"] - mae) < 6e-4)
check("mọi giá tham chiếu là giá đóng cửa của đúng ngày dự báo", con.execute(
    "SELECT count(*) FROM replay_forecast f LEFT JOIN prices p ON p.symbol=f.symbol AND p.date=f.asof WHERE p.close IS NULL OR p.close<>f.ref").fetchone()[0] == 0)
check("mọi kết quả là giá đóng cửa của ngày đến hạn hoặc phiên gần nhất trước đó", con.execute(
    """SELECT count(*) FROM replay_outcome o JOIN (SELECT DISTINCT protocol, symbol, asof, due FROM replay_forecast) f USING (protocol, symbol, asof)
       WHERE o.realized <> (SELECT close FROM prices p WHERE p.symbol=o.symbol AND p.date<=f.due ORDER BY date DESC LIMIT 1)""").fetchone()[0] == 0)
check("CAL7: ngày dự báo cách ngày đánh giá ít nhất 7 ngày lịch", con.execute(
    "SELECT count(*) FROM replay_forecast WHERE protocol='CAL7' AND julianday(due)-julianday(asof) < 7").fetchone()[0] == 0)
sys.exit(1 if bad else 0)
