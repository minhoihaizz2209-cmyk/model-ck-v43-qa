"""Test V4.2: schema agent, điều phối, không nhìn trước, nạp dữ liệu có ngày công bố, backtest, máy chủ."""
import json
import re
import sqlite3
import sys
import tempfile
import os
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tests.test_v41 import days, panel  # noqa: E402
from v4 import app, core  # noqa: E402
from v42 import agents as ag, backtest, db, ingest, orchestrator, portfolio, server, sysinfo, worker  # noqa: E402

DAYS = days(420)
NOW = core.dt.datetime(2026, 1, 5, 16, 0)


def fill(con, p, upto=None):
    for s, (ds, c, hi, lo, v) in p.px.items():
        n = len(ds) if upto is None else upto
        con.executemany("INSERT INTO prices VALUES (?,?,?,?,?)", [(s, ds[i], c[i], "test", "t") for i in range(n)])
        con.executemany("INSERT INTO bars VALUES (?,?,?,?,?)", [(s, ds[i], hi[i], lo[i], v[i]) for i in range(n)])
    for name, (ds, c) in p.market.items():
        con.executemany("INSERT INTO market VALUES (?,?,?,?)", [(name, d, x, "test") for d, x in list(zip(ds, c))[:upto]])
    con.commit()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.cons = []

    def tearDown(self):
        for c in self.cons:
            c.close()
        self.tmp.cleanup()

    def db(self, name="a.db", upto=None):
        con = db.open_db(self.dir / name, "TEST")
        fill(con, panel(), upto)
        self.cons.append(con)
        return con

    def payloads(self, con, run_id):
        return {(r["agent"], r["symbol"]): r["payload"] for r in con.execute("SELECT * FROM agent_outputs WHERE run_id=?", (run_id,))}


class Schema(unittest.TestCase):
    def test_validate(self):
        good = ag.out("quant", "T00", "2022-01-03", "BOI_CANH", "x", score=.2, facts=[ag.fact("a", "nguồn", "2022-01-03T10:00")])
        self.assertEqual(ag.validate(good, "2022-01-03"), [])
        for change in ({"status": "TOT"}, {"asof": "2022-01-04"}, {"score": .9}, {"confidence": float("nan")}, {"facts": [ag.fact("a", "", "2022-01-03")]},
                       {"facts": [ag.fact("tin ngày mai", "nguồn", "2022-01-04")]}, {"metrics": {"x": float("inf")}}, {"flags": None}):
            self.assertTrue(ag.validate(good | change, "2022-01-03"), change)


class Pipeline(Base):
    def test_run_seals_once_and_reports_missing_data(self):
        con = self.db()
        core.import_positions(con, [{"book": "SIM", "lot_id": "a", "symbol": "T00", "quantity": 100, "buy_price": 100, "buy_date": DAYS[380]}], NOW)
        r = orchestrator.run(con)
        self.assertEqual((r["status"], r["asof"], r["symbols"], r["sealed"], r["failed"]), ("DAT", DAYS[-1], 12, 36, []))
        self.assertEqual(con.execute("SELECT count(*) FROM agent_runs WHERE run_id=?", (r["run_id"],)).fetchone()[0], 8)
        out = {k: json.loads(v) for k, v in self.payloads(con, r["run_id"]).items()}
        self.assertEqual({out[a, "T00"]["status"] for a in ("fundamental", "news")}, {"THIEU_DU_LIEU"})
        close = con.execute("SELECT close FROM prices WHERE symbol='T00' AND date=?", (DAYS[-1],)).fetchone()[0]
        p = out["portfolio", "*"]["metrics"]
        self.assertAlmostEqual(p["pnl_pct"], close / 100 - 1, places=4)
        self.assertIsNone(p["weights_proposed"])                       # cổng chiến lược chưa đạt thì không đề xuất tỷ trọng
        self.assertLessEqual(out["model", "T00"]["metrics"]["h5"]["shown_confidence"], ag.CONF_CAP)
        self.assertEqual(orchestrator.run(con)["sealed"], 0)           # chạy lại không ghi đè dự báo đã khóa
        with self.assertRaises(Exception):
            con.execute("UPDATE replay_forecast SET p_up=0.9")

    def test_no_lookahead(self):
        """Chạy tại ngày D trên CSDL đầy đủ phải cho đúng output như trên CSDL chỉ có dữ liệu đến D."""
        full, cut = self.db("full.db"), self.db("cut.db", upto=300)
        a, b = orchestrator.run(full, DAYS[299]), orchestrator.run(cut)
        self.assertEqual(b["asof"], DAYS[299])
        pa, pb = self.payloads(full, a["run_id"]), self.payloads(cut, b["run_id"])
        self.assertEqual(len(pa), 12 * 5 + 3)
        self.assertEqual(pa, pb)

    def test_failing_agent_is_isolated_and_blocks_sealing(self):
        class Boom(ag.Agent):
            name = "quant"

            def run(self, ctx):
                raise RuntimeError("hỏng có chủ ý")

        con = self.db()
        r = orchestrator.run(con, pipeline=[Boom()] + [c() for c in ag.PIPELINE[1:]])
        self.assertEqual((r["status"], r["failed"], r["sealed"]), ("LOI", ["quant"], 0))
        rows = {x["agent"]: x for x in con.execute("SELECT * FROM agent_runs")}
        self.assertEqual(len(rows), 8)
        self.assertIn("hỏng có chủ ý", rows["quant"]["error"])
        self.assertEqual(rows["validation"]["status"], "BAC_BO")
        self.assertEqual(con.execute("SELECT count(*) FROM replay_forecast").fetchone()[0], 0)

    def test_validation_rejects_overconfident_model(self):
        class Loud(ag.Model):
            def run(self, ctx):
                for o in super().run(ctx):
                    o["metrics"]["h5"]["shown_confidence"] = .9
                    yield o

        con = self.db()
        r = orchestrator.run(con, pipeline=[c() if c is not ag.Model else Loud() for c in ag.PIPELINE])
        self.assertEqual((r["status"], r["sealed"]), ("BAC_BO", 0))

    def test_bad_schema_is_an_agent_failure(self):
        class Tomorrow(ag.Macro):
            def run(self, ctx):
                for o in super().run(ctx):
                    yield o | {"facts": [ag.fact("số liệu ngày mai", "x", "2999-01-01")]}

        r = orchestrator.run(self.db(), pipeline=[c() if c is not ag.Macro else Tomorrow() for c in ag.PIPELINE])
        self.assertEqual((r["status"], r["failed"]), ("LOI", ["macro"]))


class Ingest(Base):
    def test_published_time_gates_visibility(self):
        con, d = self.db(), DAYS[400]
        news = lambda t, title: {"symbol": "T00", "published_at": t, "title": title, "source": "nguồn thử", "source_rank": "chính thức"}
        r = ingest.load(con, "news", [news(f"{d}T10:00", "trước giờ đóng cửa"), news(f"{d}T16:00", "sau giờ đóng cửa"), news(d, "chỉ có ngày"), news("2999-01-01", "tương lai"),
                                      {"symbol": "T00", "published_at": d, "title": "", "source": "x"}], NOW)
        self.assertEqual((r["added"], len(r["errors"])), (3, 2))
        f = lambda pub, v: {"symbol": "T00", "period": "2022Q1", "metric": "EPS", "value": v, "published_at": pub, "source": "BCTC thử"}
        self.assertEqual(ingest.load(con, "fundamentals", [f(f"{d}T09:00", 2000), f(f"{d}T09:00", 9999), f(f"{DAYS[401]}T09:00", 3000)], NOW)["added"], 2)
        self.assertEqual(con.execute("SELECT value FROM fundamentals WHERE published_at LIKE ?", (d + "%",)).fetchone()[0], 2000)      # dòng trùng không ghi đè

        def at(day):
            run = orchestrator.run(con, day)
            out = {k: json.loads(v) for k, v in self.payloads(con, run["run_id"]).items()}
            return out["news", "T00"], out["fundamental", "T00"], run

        n0, f0, _ = at(DAYS[399])
        self.assertEqual((n0["status"], f0["status"]), ("THIEU_DU_LIEU", "THIEU_DU_LIEU"))
        n1, f1, run = at(d)
        self.assertEqual((run["status"], n1["metrics"]["count_7d"], f1["metrics"]["eps"]), ("DAT", 1, 2000))
        self.assertEqual([x["text"] for x in n1["facts"]], ["trước giờ đóng cửa"])
        n2, f2, _ = at(DAYS[401])
        self.assertEqual((n2["metrics"]["count_7d"], f2["metrics"]["eps"]), (3, 3000))
        self.assertEqual(con.execute("SELECT count(*) FROM agent_outputs WHERE agent='fundamental' AND symbol='T01' AND status<>'THIEU_DU_LIEU'").fetchone()[0], 0)


class Backtest(Base):
    def test_replay_uses_only_the_past(self):
        ds, c, hi, lo, _ = panel().px["T00"]
        full = {(h, d): f for _, h, d, _, f, *_ in backtest.replay_symbol("T00", ds, c, hi, lo)}
        short = {(h, d): f for _, h, d, _, f, *_ in backtest.replay_symbol("T00", ds[:300], c[:300], hi[:300], lo[:300])}
        self.assertGreater(len(short), 400)
        self.assertTrue(all(full[k] == f for k, f in short.items()))
        self.assertEqual(max(d for _, d in short), ds[298])            # T+1 cần ít nhất một phiên sau để chấm

    def test_run_on_random_walk(self):
        con, dev = self.db(), self.dir / "dev.json"
        dev.write_text(json.dumps({"holdout_from": DAYS[330]}), encoding="utf-8")
        res = backtest.run(con, out=self.dir, dev=dev)
        self.assertEqual(res["calculation_mismatches"], 0)
        self.assertEqual(sorted(res["horizons"]), ["1", "10", "5"])
        for h, v in res["horizons"].items():
            self.assertNotEqual(v["test"]["score"]["verdict"], "HON_MOC", h)        # bước ngẫu nhiên thì không được kết luận hơn mốc
            self.assertNotEqual(v["test"]["score"]["direction"]["target"]["verdict"], "DAT_MUC_TIEU", h)
        self.assertLess(res["partitions"]["train"]["to"], res["partitions"]["val"]["from"])
        self.assertLess(res["partitions"]["val"]["to"], res["partitions"]["test"]["from"])
        self.assertEqual(res["partitions"]["test"]["from"], DAYS[330])
        bad = con.execute("""SELECT count(*) FROM replay_outcome o JOIN replay_forecast f USING (protocol, symbol, asof) JOIN prices p ON p.symbol=f.symbol AND p.date=f.due
                             WHERE abs(p.close - o.realized) > 1e-9 OR f.sealed_at > o.revealed_at""").fetchone()[0]
        self.assertEqual(bad, 0)
        self.assertEqual(con.execute("SELECT count(*) FROM replay_outcome").fetchone()[0], con.execute("SELECT count(*) FROM replay_forecast").fetchone()[0])
        self.assertGreater(res["weekly_strategy"]["costs_per_week_pct"], 0)
        self.assertNotEqual(res["weekly_strategy"]["strategy"]["verdict"], "DAT")
        n = backtest.feedback(con, res)
        self.assertGreater(n, 0)
        self.assertEqual(backtest.feedback(con, res), 0)               # chạy lại không tạo phiên bản trí nhớ mới
        self.assertEqual(con.execute("SELECT count(*) FROM memory WHERE status='DA_KIEM_CHUNG' AND (n < 30 OR clusters < 8)").fetchone()[0], 0)
        with self.assertRaises(SystemExit):
            backtest.run(con, out=self.dir, dev=dev)                   # đã khóa thì không chạy đè
        backtest.register(res, self.dir / "registry.json")
        self.assertEqual(json.loads((self.dir / "registry.json").read_text(encoding="utf-8"))[-1]["version"], ag.Model.version)


class Web(Base):
    def test_api_and_page(self):
        con = self.db()
        orchestrator.run(con)
        s = app.make_server(self.dir / "a.db", 0, server.Handler)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        get = lambda p: urllib.request.urlopen(f"http://127.0.0.1:{s.server_port}{p}", timeout=10)
        try:
            h = json.load(get("/health"))
            self.assertEqual((h["status"], h["realtime"], h["last_run"]["status"]), ("ok", False, "DAT"))
            o = json.load(get("/api/overview"))
            self.assertEqual(len(o["rows"]), 12)
            self.assertEqual(o["rows"][0]["forecast"]["h5"]["calibrated"], False)
            d = json.load(get("/api/symbol?s=T00"))
            self.assertEqual((len(d["prices"]), d["prices"][-1][0], len(d["history"])), (250, DAYS[-1], 3))
            self.assertEqual(set(d["outputs"]), {"quant", "fundamental", "macro", "news", "model", "risk", "portfolio", "validation"})
            self.assertEqual(json.load(get("/api/history?h=10"))["total"], 12)
            self.assertEqual(len(json.load(get("/api/agents"))["runs"][0]["agents"]), 8)
            json.load(get("/api/backtest"))
            json.load(get("/api/memory"))
            for bad in ("/api/symbol?s=../x", "/api/history?h=7"):
                with self.assertRaises(urllib.error.HTTPError) as e:
                    get(bad)
                self.assertEqual(e.exception.code, 400)
                e.exception.close()
            page = get("/").read().decode()
            ids = set(re.findall(r'id="([\w-]+)"', page))
            self.assertFalse(set(re.findall(r"\$\('([\w-]+)'\)", page)) - ids)
            self.assertIn("KHÔNG CÓ GIÁ THỜI GIAN THỰC", page)
            opened = []
            self.assertTrue(server.open_when_ready(s.server_port, opener=lambda u: opened.append(u) or True, tries=4))
            self.assertEqual(opened, [f"http://127.0.0.1:{s.server_port}/"])
        finally:
            s.shutdown()
            s.server_close()

    def test_browser_not_opened_when_server_is_down(self):
        opened = []
        self.assertFalse(server.open_when_ready(9, opener=opened.append, tries=1))
        self.assertEqual(opened, [])


class Portfolio(Base):
    """Phân loại ngắn hạn/dài hạn, kế hoạch và ghi chú: dữ liệu thực tế, nhận định AI và ghi chú người dùng không trộn vào nhau."""

    def book(self):
        con = self.db()
        for s in ("T00", "T01", "T02", "T03"):                                     # sổ mô phỏng: mua 1.000 cổ ở giá đóng cửa 20 phiên trước
            px = con.execute("SELECT close FROM prices WHERE symbol=? AND date=?", (s, DAYS[-20])).fetchone()[0]
            r = core.import_positions(con, [{"book": "SIM", "lot_id": f"sim-{s}", "symbol": s, "quantity": 1000, "buy_price": px, "buy_date": DAYS[-20]}])
            self.assertEqual((r["added"], r["errors"]), (1, []))
        orchestrator.run(con)
        return con, [r[0] for r in con.execute("SELECT DISTINCT symbol FROM positions WHERE book='SIM' ORDER BY symbol")]

    def test_facts_match_independent_sql(self):
        con, syms = self.book()
        s = syms[0]
        day = con.execute("SELECT date FROM prices WHERE symbol=? ORDER BY date DESC LIMIT 1 OFFSET 3", (s,)).fetchone()[0]
        portfolio.add_lot(con, s, 300, 12.5, day)                                  # lô thứ hai: giá vốn phải là bình quân theo số lượng
        rows = portfolio.positions(con)
        for r in rows:
            q, cost = con.execute("SELECT sum(quantity), sum(quantity * buy_price) FROM positions WHERE book='SIM' AND symbol=?", (r["symbol"],)).fetchone()
            px = con.execute("SELECT close FROM prices WHERE symbol=? ORDER BY date DESC LIMIT 1", (r["symbol"],)).fetchone()[0]
            f = r["facts"]
            self.assertAlmostEqual(f["avg_price"], cost / q)
            self.assertAlmostEqual(f["value"], q * px)
            self.assertAlmostEqual(f["pnl"], q * px - cost)
            self.assertAlmostEqual(f["pnl_pct"], q * px / cost - 1)
        self.assertEqual(next(r for r in rows if r["symbol"] == s)["facts"]["lots"], 2)
        t = portfolio.summary(rows)
        self.assertAlmostEqual(t["value"], sum(r["facts"]["value"] for r in rows))
        self.assertAlmostEqual(t["pnl"], t["value"] - t["cost"])
        self.assertAlmostEqual(sum(g["weight"] for g in t["by_sector"]), 1)
        self.assertEqual([g["name"] for g in t["by_strategy"]], ["CHUA_PHAN_LOAI"])
        for bad in ((s, 0, 10, day), (s, 10, -1, day), (s, 10, 10, "2031-01-01"), ("ZZZ", 10, 10, day)):
            with self.assertRaises(ValueError):
                portfolio.add_lot(con, *bad)
        self.assertEqual(con.execute("SELECT count(*) FROM positions WHERE symbol=?", (s,)).fetchone()[0], 2)

    def test_plan_is_versioned_validated_and_never_autofilled(self):
        con, syms = self.book()
        s, other = syms[0], syms[1]
        ai = server.ai_views(con)[0]
        before = portfolio.positions(con, ai)
        self.assertTrue(all(r["user"] is None and r["strategy"] is None for r in before))        # hệ thống không tự phân loại, không tự điền
        self.assertTrue(all(r["ai"] and "thesis" not in r["ai"] for r in before))
        p = portfolio.save_plan(con, s, "SHORT", {"thesis": "  mua theo kế hoạch  ", "target_price": "120.5", "stop_loss": 95, "risk_level": "Cao", "last_review": "2025-12-01", "exit_conditions": ""})
        self.assertEqual((p["strategy"], p["versions"], p["fields"]), ("SHORT", 1, {"thesis": "mua theo kế hoạch", "target_price": 120.5, "stop_loss": 95.0, "risk_level": "Cao", "last_review": "2025-12-01"}))
        p = portfolio.save_plan(con, s, "LONG", {"thesis": "giữ dài hạn", "dividend": "chưa rõ"})
        self.assertEqual((p["strategy"], p["versions"]), ("LONG", 2))
        self.assertEqual(con.execute("SELECT count(*) FROM investment_plan").fetchone()[0], 2)                # bản cũ còn nguyên
        after = portfolio.positions(con, ai)
        self.assertEqual([(r["facts"], r["ai"]) for r in after], [(r["facts"], r["ai"]) for r in before])  # ghi chú không làm đổi số liệu hay nhận định AI
        self.assertEqual({r["symbol"]: r["strategy"] for r in after}[s], "LONG")
        self.assertEqual({g["name"]: g["positions"] for g in portfolio.summary(after)["by_strategy"]}, {"LONG": 1, "CHUA_PHAN_LOAI": len(syms) - 1})
        bad = [(s, "SHORT", {"target_price": -1}), (s, "SHORT", {"target_price": "abc"}), (s, "SHORT", {"target_price": "nan"}), (s, "SHORT", {"last_review": "2999-01-01"}),
               (s, "SHORT", {"risk_level": "Rất cao"}), (s, "SHORT", {"dividend": "x"}), (s, "MID", {}), ("ZZZ", "SHORT", {}), (s, "LONG", {"thesis": "x" * 2001})]
        for b in bad:
            with self.assertRaises(ValueError, msg=str(b)):
                portfolio.save_plan(con, *b)
        self.assertEqual(con.execute("SELECT count(*) FROM investment_plan").fetchone()[0], 2)
        self.assertIsNone(portfolio.plan(con, other))

    def test_notes_are_append_only(self):
        con, syms = self.book()
        s = syms[0]
        portfolio.add_note(con, s, "ly_do_mua", "định giá rẻ")
        n = portfolio.add_note(con, s, "dieu_kien_sai", "biên lợi nhuận giảm 2 quý liền")
        self.assertEqual([(x["kind_label"], x["text"]) for x in n], [("Điều kiện khiến giả thuyết sai", "biên lợi nhuận giảm 2 quý liền"), ("Lý do mua", "định giá rẻ")])
        for bad in ((s, "ly_do_mua", "  "), (s, "khong_co", "x"), (s, "khac", "x" * 2001), ("ZZZ", "khac", "x")):
            with self.assertRaises(ValueError):
                portfolio.add_note(con, *bad)
        portfolio.save_plan(con, s, "SHORT", {"thesis": "a"})
        for sql in ("UPDATE investment_note SET text='x'", "DELETE FROM investment_note", "UPDATE investment_plan SET fields='{}'", "DELETE FROM investment_plan"):
            with self.assertRaises(sqlite3.DatabaseError, msg=sql):
                con.execute(sql)
        self.assertEqual(len(portfolio.notes(con, s)), 2)

    def test_http_read_and_write(self):
        con, syms = self.book()
        s, srv = syms[0], app.make_server(self.dir / "a.db", 0, server.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_port}"
        get = lambda p: json.load(urllib.request.urlopen(base + p, timeout=10))

        def post(path, body, headers=None, raw=None):
            r = urllib.request.Request(base + path, data=raw if raw is not None else json.dumps(body).encode(), method="POST",
                                       headers={"X-Requested-With": "model-ck", "Content-Type": "application/json"} if headers is None else headers)
            try:
                with urllib.request.urlopen(r, timeout=10) as f:
                    return f.status, json.load(f)
            except urllib.error.HTTPError as e:
                with e:
                    return e.code, json.load(e)
        try:
            p = get("/api/portfolio")
            self.assertEqual((len(p["rows"]), p["summary"]["positions"], set(p["rows"][0]) >= {"facts", "ai", "user", "strategy"}), (len(syms), len(syms), True))
            self.assertEqual(set(p["fields"]), {"SHORT", "LONG"})
            evil = "<img src=x onerror=alert(1)>"
            self.assertEqual(post("/api/plan", {"symbol": s, "strategy": "SHORT", "fields": {"thesis": evil, "target_price": "50"}})[0], 200)
            self.assertEqual(post("/api/note", {"symbol": s, "kind": "gia_thuyet", "text": evil})[0], 200)
            d = get(f"/api/position?s={s}")
            self.assertEqual((d["position"]["user"]["fields"], d["notes"][0]["text"], d["position"]["strategy"]), ({"thesis": evil, "target_price": 50.0}, evil, "SHORT"))
            self.assertEqual(post("/api/plan", {"symbol": s, "strategy": "SHORT", "fields": {"thesis": "x"}}, headers={"Content-Type": "application/json"})[0], 403)   # trang web khác không gửi được header riêng
            for path, body in (("/api/plan", {"symbol": s, "strategy": "SHORT", "fields": {"target_price": -3}}), ("/api/plan", {"symbol": s}), ("/api/note", {"symbol": s, "kind": "khac"}),
                               ("/api/lot", {"symbol": s, "quantity": "abc", "buy_price": 1, "buy_date": DAYS[-1]}), ("/api/note", [1, 2])):
                code, j = post(path, body)
                self.assertEqual((code, bool(j["error"])), (400, True), (path, body))
            self.assertEqual(post("/api/note", None, raw=b"{khong phai json")[0], 400)
            self.assertEqual(post("/api/note", None, raw=b"x" * 30_000)[0], 400)
            self.assertEqual(post("/api/khong-co", {})[0], 404)
            self.assertEqual((len(get(f"/api/position?s={s}")["notes"]), portfolio.plan(con, s)["versions"]), (1, 1))     # các yêu cầu bị từ chối không ghi gì
            self.assertEqual(post("/api/lot", {"symbol": s, "quantity": 50, "buy_price": 10, "buy_date": DAYS[-2]})[0], 200)
            self.assertEqual(get(f"/api/position?s={s}")["position"]["facts"]["lots"], 2)
            a = get("/api/agent?a=quant")
            self.assertEqual((len(a["outputs"]), a["run"]["status"]), (12, "DAT"))
            with self.assertRaises(urllib.error.HTTPError) as e:
                get("/api/agent?a=../x")
            self.assertEqual(e.exception.code, 400)
            e.exception.close()
            i = get("/api/info")
            self.assertEqual((i["database"]["missing_locks"], i["database"]["integrity"], i["entry_point"]), ([], "ok", "START_V42.ps1"))
            self.assertIn("investment_note", [t["name"] for t in i["database"]["tables"]])
            self.assertNotIn("missing_locks", get("/health"))
        finally:
            srv.shutdown()
            srv.server_close()

    def test_every_sidebar_entry_is_a_real_page(self):
        page = server.Handler.page.read_text(encoding="utf-8")
        nav = page[page.index("const NAV ="):page.index("const PAGES =")]
        groups = re.findall(r"\['([A-Z ]+)', \[\[", nav)
        self.assertEqual(groups, ["OVERVIEW", "INVESTMENT", "INTELLIGENCE", "AI CONTROL ROOM", "SYSTEM"])
        entries = re.findall(r"\['([a-z-]+)', '([^']+)', (?:\(\) => )?(p\w+)", nav)
        self.assertEqual(len(entries), 24)
        for _id, title, fn in entries:
            self.assertRegex(page, rf"async function {fn}\(", f"{title} không có hàm dựng trang")
        ids = {e[0] for e in entries}
        targets = set(re.findall(r"link\('([a-z-]+)'", page)) | set(re.findall(r"chip\('([a-z-]+)'", page))
        self.assertFalse(targets - ids, "liên kết trỏ tới trang không tồn tại")
        self.assertNotIn("innerHTML", page)                                         # nội dung người dùng nhập chỉ được đưa vào trang dưới dạng chữ
        self.assertNotIn("document.write", page)


class Live(Base):
    def setUp(self):
        super().setUp()
        self.old, db.RUN = db.RUN, self.dir / "run"

    def tearDown(self):
        db.RUN = self.old
        super().tearDown()

    def test_worker_runs_only_when_there_is_something_to_do(self):
        self.db().close()
        w = worker.Worker(self.dir / "a.db", db.RUN, interval=1, kind="TEST")
        r = w.tick()
        self.assertEqual((r["status"], r["sealed"], w.s["last_run"]["reason"]), ("DAT", 36, "dữ liệu thay đổi"))
        self.assertIsNone(w.tick())                                    # dữ liệu không đổi thì không chạy lại
        (db.RUN / "trigger").write_text("x")
        self.assertEqual(w.tick()["sealed"], 0)
        self.assertFalse((db.RUN / "trigger").exists())
        s = worker.read_status()
        self.assertEqual((s["state"], s["runs"], s["pid"], s["agents"]["model"]["phase"], s["agents"]["model"]["outputs"]), ("NGHI", 2, os.getpid(), "CHO", 12))
        self.assertTrue(worker.is_online(s))
        self.assertFalse(worker.is_online(s, now=time.time() + 600))    # nhịp tim cũ thì coi là offline dù PID còn sống
        self.assertFalse(worker.is_online(s | {"pid": 999999}))                # PID không tồn tại
        self.assertIsNone(worker.Worker(self.dir / "a.db", db.RUN, kind="TEST").tick())      # khởi động lại không chạy thừa

    def test_outcomes_are_recorded_when_prices_arrive(self):
        con, p = self.db(upto=405), panel()
        w = worker.Worker(self.dir / "a.db", db.RUN, kind="TEST")
        self.assertEqual(w.tick()["sealed"], 36)
        self.assertEqual(orchestrator.resolve(con), 0)                 # chưa có giá mới thì chưa có kết quả
        for s, (ds, c, hi, lo, v) in p.px.items():
            con.executemany("INSERT INTO prices VALUES (?,?,?,?,?)", [(s, ds[i], c[i], "test", "t") for i in range(405, 410)])
            con.executemany("INSERT INTO bars VALUES (?,?,?,?,?)", [(s, ds[i], hi[i], lo[i], v[i]) for i in range(405, 410)])
        con.commit()
        r = w.tick()
        self.assertEqual((w.s["last_resolved"]["outcomes"], r["asof"], r["sealed"]), (24, DAYS[409], 36))       # T+1 và T+5 đến hạn, T+10 chưa
        got = con.execute("SELECT realized, worst_low FROM replay_outcome WHERE protocol='D5' AND symbol='T00' AND asof=?", (DAYS[404],)).fetchone()
        self.assertEqual(got[0], p.px["T00"][1][409])
        self.assertEqual(got[1], min(p.px["T00"][3][405:410]))
        self.assertEqual(con.execute("SELECT count(*) FROM replay_outcome WHERE protocol='D10'").fetchone()[0], 0)

    def test_monitor_reports_real_state(self):
        con = self.db()
        orchestrator.run(con)
        s = app.make_server(self.dir / "a.db", 0, server.Handler)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{s.server_port}"
        get = lambda p: json.load(urllib.request.urlopen(base + p, timeout=10))
        post = lambda **h: urllib.request.urlopen(urllib.request.Request(base + "/api/run", method="POST", headers=h), timeout=10)
        try:
            st = {x["name"].split(" (")[0]: x for x in get("/api/system")["services"]}
            self.assertEqual((st["Backend API"]["status"], st["Backend API"]["pid"], st["AI orchestration worker"]["status"]), ("ONLINE", os.getpid(), "OFFLINE"))
            self.assertEqual({x["status"] for k, x in st.items() if k in ("Nguồn giá thời gian thực", "Agent LLM chạy nền")}, {"NOT_IMPLEMENTED"})
            self.assertEqual(st["Giám sát backend"]["status"], "OFFLINE")                  # test không chạy qua tiến trình giám sát
            d = get("/api/live")
            self.assertEqual({a["state"] for a in d["agents"]}, {"OFFLINE"})               # worker tắt thì không agent nào được báo là đang chạy
            self.assertEqual(len(d["agents"]), 8)
            self.assertEqual(d["agents"][4]["last"]["outputs"], 12)
            for headers, code in (({}, 403), ({"X-Requested-With": "model-ck"}, 409)):
                with self.assertRaises(urllib.error.HTTPError) as e:
                    post(**headers)
                self.assertEqual(e.exception.code, code)
                e.exception.close()
            w = worker.Worker(self.dir / "a.db", db.RUN, kind="TEST")                      # worker "bật": PID của chính tiến trình test, nhịp tim mới
            d = get("/api/live")
            self.assertEqual((d["worker"]["status"], d["worker"]["pid"], {a["state"] for a in d["agents"]}), ("ONLINE", os.getpid(), {"CHO"}))
            w.event("risk", "DANG_XU_LY", {"asof": DAYS[-1], "symbols": 12, "role": "Biến động."})
            risk = get("/api/live")["agents"][5]
            self.assertEqual(risk["state"], "DANG_XU_LY")
            self.assertIn(DAYS[-1], risk["task"])
            self.assertEqual(post(**{"X-Requested-With": "model-ck"}).status, 202)
            self.assertTrue((db.RUN / "trigger").exists())
            sy = get("/api/system")
            self.assertGreaterEqual(sy["requests"]["total"], 5)
            self.assertEqual(sy["model"]["status"], "SAN_SANG")
            self.assertEqual(sy["latest_prediction"]["asof"], DAYS[-1])
            if sysinfo.WIN:
                self.assertGreater(sy["host"]["ram_total"], sy["host"]["ram_used"])
                self.assertGreater(sy["host"]["backend_rss"], 1e6)
        finally:
            s.shutdown()
            s.server_close()


class GeminiQA(Base):
    """Mỗi test tái hiện một phát hiện trong docs/v4.2/QA_GEMINI.md."""

    def out(self, con, run):
        return {k: json.loads(v) for k, v in self.payloads(con, run["run_id"]).items()}

    def test_qa01_risk_five_day_returns(self):
        con = self.db()
        m = self.out(con, orchestrator.run(con))["risk", "T00"]["metrics"]
        c = panel().px["T00"][1]
        r5 = sorted(b / a - 1 for a, b in zip(c[-505:], c[-500:][5:] if len(c) > 505 else c[5:]))
        self.assertAlmostEqual(m["worst_5d"], round(r5[0], 4))
        self.assertLess(m["var5_5d"], 0)

    def test_qa02_qa10_ingest_time_and_bad_rows(self):
        con, d = self.db(), DAYS[400]
        n = lambda t, title, **kw: {"symbol": "T00", "published_at": t, "title": title, "source": "nguồn"} | kw
        r = ingest.load(con, "news", [n(f"{d}T08:30+00:00", "UTC, tức 15:30 giờ Việt Nam"), n(f"{d}T15:00:30", "sau đóng cửa 30 giây"), n(f"{d}T14:59:00", "kịp", event_at="2999-01-01"),
                                      n(f"{d}T10:00", None), {"symbol": "T00", "published_at": f"{d}T10:00", "title": "thiếu nguồn", "source": None}], NOW)
        self.assertEqual((r["added"], len(r["errors"])), (3, 2))
        self.assertEqual(con.execute("SELECT published_at FROM news WHERE title LIKE 'UTC%'").fetchone()[0][:16], f"{d}T15:30")
        self.assertEqual([f["text"] for f in self.out(con, orchestrator.run(con, d))["news", "T00"]["facts"]], ["kịp"])
        same_day = core.dt.datetime.fromisoformat(d + "T18:00")
        self.assertEqual(ingest.load(con, "news", [n(d, "chỉ có ngày, nạp cùng ngày")], same_day)["added"], 1)
        self.assertEqual(self.out(con, orchestrator.run(con, d))["news", "T00"]["metrics"]["count_7d"], 1)

    def test_qa03_past_run_does_not_cite_later_reports(self):
        con = self.db()
        o = self.out(con, orchestrator.run(con, DAYS[299]))            # năm 2022, trước mọi báo cáo kiểm định
        self.assertIn("chưa có phép kiểm IC", " ".join(f["text"] for f in o["quant", "T00"]["facts"]))
        self.assertEqual(o["portfolio", "*"]["metrics"]["gate"], "CHUA_CO")

    def test_qa05_qa06_lots_and_halted_symbol(self):
        con = self.db()
        con.execute("DELETE FROM prices WHERE symbol='T01' AND date IN (?,?,?)", DAYS[-40:-37])        # T01 nghỉ giao dịch 3 phiên
        lot = lambda i, s, q, px: {"book": "SIM", "lot_id": i, "symbol": s, "quantity": q, "buy_price": px, "buy_date": DAYS[380]}
        core.import_positions(con, [lot("a", "T00", 100, 100), lot("b", "T00", 300, 120), lot("c", "T01", 100, 100)], NOW)
        run = orchestrator.run(con)
        m = self.out(con, run)["portfolio", "*"]["metrics"]
        px = lambda s: con.execute("SELECT close FROM prices WHERE symbol=? AND date=?", (s, DAYS[-1])).fetchone()[0]
        self.assertAlmostEqual(m["cost"], 56000, places=1)
        self.assertAlmostEqual(m["value"], 400 * px("T00") + 100 * px("T01"), places=1)
        self.assertEqual(m["positions"], 2)
        rows = {r["symbol"]: r for r in server.overview(con)["rows"]}
        self.assertEqual((rows["T00"]["sim"]["quantity"], rows["T00"]["sim"]["buy_price"]), (400, 115))
        ds = [d for d in DAYS if d not in DAYS[-40:-37]][-121:]         # 120 ngày chung gần nhất
        ret = lambda s, a, b: con.execute("SELECT (SELECT close FROM prices WHERE symbol=? AND date=?) / (SELECT close FROM prices WHERE symbol=? AND date=?) - 1", (s, b, s, a)).fetchone()[0]
        w0 = 400 * px("T00") / m["value"]
        port = [w0 * ret("T00", a, b) + (1 - w0) * ret("T01", a, b) for a, b in zip(ds, ds[1:])]
        from statistics import stdev
        self.assertAlmostEqual(m["vol_annual"], round(stdev(port) * 252 ** .5, 4), places=4)

    def test_qa07_overlapping_days_are_not_independent_clusters(self):
        self.assertEqual(backtest.clusters(DAYS[:20], 10), 2)
        self.assertEqual(backtest.clusters(DAYS[:20], 1), 20)
        self.assertEqual(backtest.clusters([], 5), 0)

    def test_qa09_short_fx_series_and_empty_db(self):
        con = self.db()
        con.execute("DELETE FROM market WHERE series='USDVND' AND date < ?", (DAYS[-6],))
        self.assertEqual(orchestrator.run(con)["status"], "DAT")
        empty = db.open_db(self.dir / "empty.db", "TEST")
        self.cons.append(empty)
        with self.assertRaisesRegex(ValueError, "chưa có dữ liệu giá"):
            orchestrator.run(empty)

    def test_qa11_qa12_rejected_run_and_dropped_trigger(self):
        class Loud(ag.Model):
            def run(self, ctx):
                for o in super().run(ctx):
                    o["metrics"]["h5"] |= {"shown_confidence": .9, "p_up": .99, "p_down": .005, "p_flat": .005}
                    yield o

        con = self.db()
        good = orchestrator.run(con)
        bad = orchestrator.run(con, pipeline=[c() if c is not ag.Model else Loud() for c in ag.PIPELINE])
        self.assertEqual(bad["status"], "BAC_BO")
        o = server.overview(con)
        self.assertEqual((o["run"]["run_id"], o["run"]["status"]), (good["run_id"], "DAT"))
        self.assertLess(o["rows"][0]["forecast"]["h5"]["p_up"], .9)
        self.assertIn("BAC_BO", o["warning"])
        self.assertEqual(server.health(con)["status"], "ok")
        con.execute("DROP TRIGGER replay_forecast_update")
        self.assertNotEqual(server.health(con)["status"], "ok")

    def test_qa13_qa16_qa19(self):
        con = self.db()
        orchestrator.run(con)
        self.assertEqual(con.execute("SELECT count(*) FROM replay_forecast WHERE regime IS NULL").fetchone()[0], 0)
        late = ag.out("news", "T00", "2022-01-03", "BOI_CANH", "x", facts=[ag.fact("tin sau giờ đóng cửa", "nguồn", "2022-01-03T15:30")])
        self.assertTrue(ag.validate(late, "2022-01-03"))

        class Twice(ag.Macro):
            def run(self, ctx):
                yield from list(super().run(ctx)) * 2

        r = orchestrator.run(con, pipeline=[c() if c is not ag.Macro else Twice() for c in ag.PIPELINE])
        self.assertEqual((r["status"], r["failed"]), ("LOI", ["macro"]))
        with self.assertRaisesRegex(ValueError, "quá ít"):
            backtest.parts(DAYS[:2], DAYS[1])


if __name__ == "__main__":
    unittest.main()
