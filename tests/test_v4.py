"""Chạy: python -m unittest discover -s tests -v"""
import datetime as dt
import json
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools" / "quant")]
import automation_guard as ag  # noqa: E402
import trading_rules as tr  # noqa: E402
from v4 import app, core  # noqa: E402

FRI = dt.datetime(2026, 12, 25, 16, 0, tzinfo=core.ICT)


class Tmp(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)

    def db(self, kind="TEST"):
        con = core.init(self.dir / "t.db", kind)
        self.addCleanup(con.close)
        return con


class TradingRules(unittest.TestCase):
    def test_hnx_move(self):                       # W01: bốn trường hợp bắt buộc
        self.assertEqual(tr.price_limits(20000, "HNX", "2026-12-23"), (18000, 22000))
        self.assertEqual(tr.price_limits(20000, "HNX", "2026-12-28"), (18600, 21400))
        self.assertEqual(tr.price_limits(20000, "UPCOM", "2026-12-28"), (17000, 23000))
        self.assertTrue(tr.is_suspended("HNX", "2026-12-25"))


class Data(Tmp):
    def test_import_is_strict_and_never_overwrites(self):
        con = self.db()
        rows = [("AAA", "2026-12-24", 100), ("aaa", "2026-12-24", 100), ("AAA", "2026-12-24", 101), ("AAA", "2026-12-26", 1), ("AAA", "2026-12-23", -5),
                ("AAA", "2026-12-20", 5), ("A;B", "2026-12-23", 5), ("AAA", "2026-12-22", "nan")]
        r = core.import_prices(con, [dict(zip(("symbol", "date", "close"), x)) for x in rows], "test", FRI)
        self.assertEqual((r["added"], r["same"], len(r["conflicts"]), len(r["errors"])), (1, 1, 1, 5))
        self.assertEqual(con.execute("SELECT close FROM prices").fetchall()[0][0], 100)
        early = core.import_prices(con, [{"symbol": "AAA", "date": "2026-12-25", "close": 9}], "test", FRI.replace(hour=14))
        self.assertEqual(len(early["errors"]), 1)      # phiên chưa đóng

    def test_kinds_do_not_mix(self):
        self.db("TEST")
        with self.assertRaises(ValueError):
            core.init(self.dir / "t.db", "FACT")

    def test_portfolio_known_values(self):
        con = self.db()
        core.import_prices(con, [{"symbol": "AAA", "date": "2026-12-25", "close": 110}, {"symbol": "BBB", "date": "2026-12-22", "close": 45},
                                 {"symbol": "DDD", "date": "2026-12-22", "close": 45}], "test", FRI)
        pos = lambda lot, s, day="2026-12-01": {"book": "SIM", "lot_id": lot, "symbol": s, "quantity": 200, "buy_price": 100 if s == "AAA" else 50, "buy_date": day}
        core.import_positions(con, [pos("1", "AAA"), pos("2", "BBB"), pos("3", "CCC"), pos("4", "DDD", "2026-12-24")], FRI)
        a, b, c, d = core.portfolio(con, FRI)
        self.assertEqual((a["pnl"], a["pnl_pct"], a["freshness"]), (2000, 10.0, "MỚI"))
        self.assertEqual((b["pnl"], b["pnl_pct"], b["freshness"]), (-1000, -10.0, "CŨ"))
        self.assertEqual((c["pnl"], c["last_price"], c["freshness"]), (None, None, "THIẾU GIÁ"))
        self.assertEqual((d["pnl"], d["freshness"]), (None, "GIÁ CŨ HƠN NGÀY MUA"))


class Forecast(Tmp):
    def test_baseline_by_hand(self):
        closes = [100.0]
        for i in range(200):
            closes.append(closes[-1] * (1.1 if i % 4 else 0.9))        # 150 lần +10%, 50 lần -10%
        f = core.baseline(closes, 1)
        self.assertAlmostEqual(f["p_up"], .75)
        self.assertAlmostEqual(f["p_down"], .25)
        self.assertAlmostEqual(f["q10"] / f["ref_price"], .9)
        self.assertAlmostEqual(f["q50"] / f["ref_price"], 1.1)
        self.assertIsNone(core.baseline(closes[:119], 1))
        self.assertIsNone(core.baseline([100.0] * 200, 1))

    def test_replay_has_no_look_ahead(self):
        con = app.demo(self.dir / "a.db", FRI)
        self.addCleanup(con.close)
        cut = sorted(r[0] for r in con.execute("SELECT DISTINCT date FROM prices"))[300]
        before = {r["forecast_id"]: r for r in core.replay_rows(con, (5,)) if r["due_date"] <= cut}
        con.execute("UPDATE prices SET close = close * 3 WHERE date > ?", (cut,))
        after = {r["forecast_id"]: r for r in core.replay_rows(con, (5,)) if r["due_date"] <= cut}
        self.assertGreater(len(before), 500)
        self.assertEqual(before, after)

    def test_ledger_lifecycle(self):
        now = core.now_ict()                                           # trigger của sổ so với đồng hồ thật
        day = core.last_closed_session(now, core.holidays())
        nxt = dt.datetime.combine(dt.date.fromisoformat(core.add_sessions(day, 1, core.holidays())), core.OPEN_TIME, core.ICT)
        if now >= nxt:
            self.skipTest("ngoài khung giờ phát hành, 09:00-15:00 ngày giao dịch")
        con = app.demo(self.dir / "a.db", now)
        self.addCleanup(con.close)
        first, again = core.issue(con, now), core.issue(con, now)
        self.assertEqual((first["issued"], again["issued"], again["existing"]), (24, 0, 24))
        for sql in ("UPDATE forecast_ledger SET ref_price = 1", "DELETE FROM forecast_ledger",
                    "UPDATE forecast_ledger SET resolved_at = '2000-01-01', realized_price = 1"):
            with self.assertRaises(sqlite3.IntegrityError):
                con.execute(sql)
        due = core.add_sessions(day, 1, core.holidays())
        later = dt.datetime.combine(dt.date.fromisoformat(due), dt.time(16), core.ICT)
        self.assertEqual(core.resolve(con, later), {"resolved": 0, "waiting_for_price": 6})
        core.import_prices(con, [{"symbol": "TEST1", "date": due, "close": 12345}], "test", later)
        self.assertEqual(core.resolve(con, later), {"resolved": 1, "waiting_for_price": 5})
        self.assertEqual(con.execute("SELECT realized_price FROM forecast_ledger WHERE resolved_at IS NOT NULL").fetchall()[0][0], 12345)

    def test_score_of_one_day_is_valid_json(self):      # một ngày thì chưa có khoảng tin cậy; NaN làm hỏng JSON.parse của trình duyệt
        row = {"symbol": "AAA", "model_version": "m", "data_asof": "2026-12-24", "horizon_sessions": 1, "ref_price": 100, "flat_band_pct": 1,
               "p_up": .5, "p_down": .3, "p_flat": .2, "q10": 90, "q50": 100, "q90": 110, "realized_price": 105, "due_date": "2026-12-25"}
        g = core.score([core.fe.clean(row)])
        json.dumps(g, allow_nan=False)
        self.assertEqual((g[0]["n"], g[0]["direction"]["accuracy_ci"]), (1, [1.0, None, None]))

    def test_late_issue_is_refused(self):
        con = app.demo(self.dir / "a.db", FRI)
        self.addCleanup(con.close)
        self.assertEqual(core.issue(con, dt.datetime(2026, 12, 28, 9, 30, tzinfo=core.ICT))["issued"], 0)


class Host(Tmp):
    def test_http(self):
        app.demo(self.dir / "a.db", FRI).close()
        s = app.make_server(self.dir / "a.db", 0)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        url = f"http://127.0.0.1:{s.server_port}"
        get = lambda p, **h: urllib.request.urlopen(urllib.request.Request(url + p, headers=h), timeout=10)
        self.assertEqual(json.load(get("/health"))["status"], "ok")
        rows = json.load(get("/api/portfolio"))
        self.assertEqual(len(rows), 4)
        for r in rows:
            self.assertAlmostEqual(r["pnl"], (r["last_price"] - r["buy_price"]) * r["quantity"], 1)
        self.assertIn("model-ck V4", get("/").read().decode())
        for path, headers, code in (("/x", {}, 404), ("/../core.py", {}, 404), ("/health", {"Host": "evil.example"}, 403)):
            with self.assertRaises(urllib.error.HTTPError) as e:
                get(path, **headers)
            self.assertEqual(e.exception.code, code)
            e.exception.close()


    def test_burst_of_connections(self):               # trình duyệt mở nhiều kết nối cùng lúc; hàng đợi nhỏ làm Windows từ chối bớt
        app.demo(self.dir / "a.db", FRI).close()
        s = app.make_server(self.dir / "a.db", 0)
        self.addCleanup(s.server_close)
        socks = []
        self.addCleanup(lambda: [c.close() for c in socks])
        for _ in range(40):                            # máy chủ chưa nhận kết nối nào: tất cả phải nằm được trong hàng đợi
            socks.append(socket.create_connection(("127.0.0.1", s.server_port), timeout=5))
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.shutdown)
        for c in socks:
            c.sendall(b"GET /health HTTP/1.0\r\nHost: localhost\r\n\r\n")
        self.assertTrue(all(b" 200 " in c.recv(100) for c in socks))


class Guard(Tmp):
    def run_guard(self, body, minutes=1):
        (self.dir / "job.py").write_text(body, encoding="utf-8")
        cfg = {"jobs": [{"name": "j", "type": "daily", "not_before": "00:00", "timeout_minutes": minutes, "cmd": ["python3", "job.py"]}]}
        (self.dir / "automation.json").write_text(json.dumps(cfg), encoding="utf-8")
        code = subprocess.run([sys.executable, str(ROOT / "automation_guard.py"), "once", "--root", str(self.dir)], capture_output=True, timeout=60).returncode
        return code, json.loads((self.dir / "data" / "automation_state.json").read_text(encoding="utf-8"))["jobs"]["j"]["last_result"]

    def test_success_and_failure(self):
        self.assertEqual(self.run_guard("raise SystemExit(4)"), (1, "lỗi: 4"))
        (self.dir / "data" / "automation_state.json").unlink()
        self.assertEqual(self.run_guard("print('ok')"), (0, "ok"))

    def test_timeout_kills_the_whole_tree(self):
        child = "import time,pathlib; time.sleep(4); pathlib.Path('leaked').touch()"
        code, result = self.run_guard(f"import subprocess,sys; subprocess.run([sys.executable, '-c', {child!r}])", minutes=1 / 60)
        self.assertEqual((code, result), (1, "lỗi: timeout"))
        time.sleep(4)
        self.assertFalse((self.dir / "leaked").exists())

    def test_second_instance_is_refused(self):
        (self.dir / "automation.json").write_text('{"jobs": []}', encoding="utf-8")
        (self.dir / "data").mkdir()
        with (self.dir / "data" / "automation.lock").open("w") as f:
            ag.lock_file(f)
            r = subprocess.run([sys.executable, str(ROOT / "automation_guard.py"), "once", "--root", str(self.dir)], capture_output=True, timeout=30)
        self.assertEqual(r.returncode, 3)


if __name__ == "__main__":
    unittest.main()
