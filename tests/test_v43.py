"""Test V4.3: quy tắc thị trường, sổ tiền mô phỏng, tin tức, ngân sách, phong bì nguồn dữ liệu trên mọi API, phiên bản, lớp SSI (máy chủ giả)."""
import io
import json
import os
import re
import sqlite3
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tests.test_v41 import panel  # noqa: E402
from tests.test_v42 import Base as Base42, fill  # noqa: E402
from v4 import app, core  # noqa: E402
from v42 import portfolio  # noqa: E402
from v43 import book, budget, db, news, provenance as pv, rules, server  # noqa: E402
from v43.ssi import account_portfolio, auth, config, http, market_data, streaming, trading  # noqa: E402

MODULES = ["TỔNG QUAN", "DANH MỤC ĐẦU TƯ", "THỊ TRƯỜNG", "TIN TỨC", "PHÂN TÍCH CỔ PHIẾU", "AI DỰ BÁO", "QUẢN LÝ NGÂN SÁCH", "LỊCH SỬ HIỆU SUẤT", "AI CONTROL ROOM", "CÀI ĐẶT HỆ THỐNG"]
META = {"data_source", "data_status", "as_of_timestamp", "fetched_at", "is_stale", "stale_reason"}


class Base(Base42):
    def db(self, name="a.db", lots=True):
        con = db.open_db(self.dir / name, "TEST")
        self.p = panel()
        fill(con, self.p)
        self.days = self.p.px["T00"][0]
        self.cons.append(con)
        if lots:                                             # ba lô mở đầu, mua từ 30 phiên trước
            d = self.days[-30]
            core.import_positions(con, [{"book": "SIM", "lot_id": f"open-{s}", "symbol": s, "quantity": 1000, "buy_price": self.close(s, d), "buy_date": d} for s in ("T00", "T01", "T02")])
        return con

    def close(self, sym, day):
        ds, c = self.p.px[sym][:2]
        return round(c[ds.index(day)], 2)


class Rules(unittest.TestCase):
    def test_bands_ticks_colors(self):
        self.assertEqual(rules.limits(107.0, "HOSE"), (99.6, 114.4))        # 107 ± 7%, làm tròn vào trong theo bước giá 100 đ
        lo, hi = rules.limits(20.0, "HNX")
        self.assertEqual((lo, hi), (18.0, 22.0))
        self.assertEqual(rules.limits(10.0, "UPCOM"), (8.5, 11.5))
        self.assertEqual([rules.tick(p) for p in (9.99, 10.0, 49.95, 50.0)], [0.01, 0.05, 0.05, 0.1])
        self.assertEqual([rules.color(c, 107.0) for c in (114.4, 110.0, 107.0, 100.0, 99.6)], ["CEILING", "UP", "REF", "DOWN", "FLOOR"])
        for ref in (9.5, 23.45, 61.3, 107.0, 250.0):                          # trần/sàn không bao giờ vượt biên độ
            lo, hi = rules.limits(ref)
            self.assertLessEqual(hi, ref * 1.07 + 1e-9)
            self.assertGreaterEqual(lo, ref * 0.93 - 1e-9)

    def test_lots_costs_rr(self):
        self.assertEqual([rules.round_lot(x) for x in (99, 100, 250.9, 1999)], [0, 100, 200, 1900])
        self.assertEqual(rules.sell_costs(100_000_000, 0.0015), (150_000, 100_000))        # phí 0,15% và thuế bán 0,1%
        self.assertAlmostEqual(rules.risk_reward(100, 120, 90), 2.0)
        self.assertIsNone(rules.risk_reward(100, 120, None))
        self.assertIsNone(rules.risk_reward(100, 90, 95))                     # mục tiêu thấp hơn giá vào: không có R:R


class Ledger(Base):
    def test_identity_fees_tax_settlement(self):
        con = self.db()
        s0 = book.summary(con)["summary"]
        self.assertEqual((s0["cash"], s0["realized"], s0["positions"]), (0, 0, 3))
        self.assertEqual(s0["nav"] - s0["contributed"], s0["unrealized"])     # chưa bán gì: lãi/lỗ toàn bộ là chưa thực hiện
        d0, d1, d2 = self.days[-10], self.days[-9], self.days[-8]
        book.cash(con, "DEPOSIT", 500_000_000, d0)
        px = self.close("T03", d0)
        e = book.trade(con, "BUY", "T03", 500, px, d0)
        self.assertEqual((e["amount"], e["fee"], e["tax"]), (round(500 * px * 1000), round(round(500 * px * 1000) * 0.0015), 0))
        with self.assertRaisesRegex(ValueError, "T\\+2"):                    # mua hôm trước, hôm sau chưa bán được
            book.trade(con, "SELL", "T03", 500, self.close("T03", d1), d1)
        sp = self.close("T03", d2)
        s = book.trade(con, "SELL", "T03", 500, sp, d2)
        value = round(500 * sp * 1000)
        self.assertEqual((s["fee"], s["tax"]), (round(value * 0.0015), round(value * 0.001)))
        b = book.summary(con)
        sm = b["summary"]
        expect = (value - s["fee"] - s["tax"]) - (e["amount"] + e["fee"])     # lãi/lỗ đã thực hiện: sau phí hai chiều và thuế
        self.assertAlmostEqual(sm["realized"], expect, delta=1)
        self.assertAlmostEqual(sm["cash"], 500_000_000 + expect, delta=1)
        self.assertAlmostEqual(sm["nav"] - sm["contributed"], sm["realized"] + sm["unrealized"], delta=2)
        self.assertEqual((sm["fees_paid"], sm["taxes_paid"]), (e["fee"] + s["fee"], s["tax"]))
        self.assertEqual(len(b["closed"]), 1)
        last = self.days[-1]                                                  # tiền bán về sau 2 phiên
        self.assertEqual(sm["cash_pending"], 0 if self.days.index(last) - self.days.index(d2) >= 2 else value - s["fee"] - s["tax"])

    def test_rejects(self):
        con, d = self.db(), None
        d = self.days[-5]
        px = self.close("T03", d)
        with self.assertRaisesRegex(ValueError, "tiền mặt âm"):
            book.trade(con, "BUY", "T03", 100, px, d)                         # chưa nạp tiền
        book.cash(con, "DEPOSIT", 50_000_000, d)
        for qty, price, msg in ((150, px, "lô chẵn"), (100, px * 1.5, "ngoài khoảng"), (-100, px, "nguyên dương"), (10 ** 7, px, "tiền mặt âm")):
            with self.assertRaisesRegex(ValueError, msg):
                book.trade(con, "BUY", "T03", qty, price, d)
        with self.assertRaises(ValueError):
            book.trade(con, "SELL", "T05", 100, self.close("T05", d), d)      # không có cổ để bán
        with self.assertRaises(ValueError):
            book.cash(con, "WITHDRAW", 60_000_000, d)                         # rút quá số tiền có
        with self.assertRaises(ValueError):
            book.cash(con, "DEPOSIT", 1_000_000, "2031-01-01")                # ngày không có phiên
        self.assertEqual(con.execute("SELECT count(*) FROM ledger").fetchone()[0], 1)      # các lệnh sai không để lại dòng nào
        self.assertEqual(con.execute("SELECT count(*) FROM positions").fetchone()[0], 3)

    def test_append_only_and_settings(self):
        con = self.db()
        book.cash(con, "DEPOSIT", 1_000_000, self.days[-3])
        for sql in ("UPDATE ledger SET amount=1", "DELETE FROM ledger"):
            with self.assertRaises(sqlite3.DatabaseError):
                con.execute(sql)
        self.assertEqual(book.fee_rate(con), rules.DEFAULT_FEE)
        book.set_fee_rate(con, 0.002)
        self.assertEqual(book.fee_rate(con), 0.002)
        for bad in (-0.1, 0.5, float("nan")):
            with self.assertRaises(ValueError):
                book.set_fee_rate(con, bad)
        book.watch(con, "T07")
        book.watch(con, "T07")
        self.assertEqual(book.watchlist(con), ["T07"])
        book.watch(con, "T07", False)
        self.assertEqual(book.watchlist(con), [])
        with self.assertRaises(ValueError):
            book.watch(con, "KHONGCO")


class News(Base):
    NOW = core.dt.datetime(2026, 1, 5, 16, 0)

    def rows(self):
        r = lambda sym, at, title, cat, src, rank="": {"symbol": sym, "published_at": at, "event_at": "", "title": title, "category": cat, "source": src, "source_rank": rank, "url": ""}
        return [r("T05", "2026-01-05 09:00", "T05 công bố kết quả kinh doanh quý 4", "kết quả kinh doanh", "Báo A"),
                r("T00", "2026-01-05 08:00", "T00 bị xử phạt vi phạm công bố thông tin", "pháp lý", "UBCKNN", "chính thức"),
                r("T00", "2026-01-05 10:30", "T00 bị xử phạt vi phạm công bố thông tin", "pháp lý", "Báo B"),
                r("T09", "2026-01-05 11:00", "T09 ký hợp đồng lớn", "doanh nghiệp", "Báo A"),
                r("*", "2026-01-05 07:00", "Ngân hàng Nhà nước giữ nguyên lãi suất điều hành", "vĩ mô", "NHNN", "chính thức")]

    def test_rank_dedup_verification(self):
        con = self.db()
        out = news.load(con, self.rows(), self.NOW)
        self.assertEqual((out["added"], out["errors"]), (5, []))
        news.load(con, [{"symbol": "T01", "published_at": "2026-01-05 12:00", "title": "liên kết độc", "source": "x", "url": "javascript:alert(1)"},
                        {"symbol": "T01", "published_at": "2026-01-05 12:01", "title": "liên kết thường", "source": "x", "url": "https://example.vn/x"}], self.NOW)
        self.assertEqual([r[0] for r in con.execute("SELECT url FROM news WHERE symbol='T01' ORDER BY published_at")], [None, "https://example.vn/x"])      # javascript: không được lưu
        con.execute("DELETE FROM news WHERE symbol='T01'")
        items = news.ranked(con, {"T00"}, {"T09"}, self.NOW)
        self.assertEqual(len(items), 4)                                       # hai bài cùng sự kiện của T00 gộp làm một
        self.assertEqual([i["symbols"] for i in items][:2], [["T00"], ["T09"]])      # danh mục trước, rồi watchlist
        top = items[0]
        self.assertEqual((top["tier"], top["duplicates"], top["verification"], top["other_sources"]), (1, 1, "CONFIRMED", ["Báo B"]))
        self.assertEqual(items[1]["verification"], "UNVERIFIED")
        self.assertLess(next(i for i in items if not i["symbols"])["tier"], next(i for i in items if i["symbols"] == ["T05"])["tier"] + 10)
        for i in items:                                                       # hệ thống không tự viết tóm tắt hay chiều tác động
            self.assertIsNone(i.get("ai_summary"))
            self.assertIsNone(i.get("impact_direction"))
        v = news.views(con, {"T00"}, {"T09"}, self.NOW)
        self.assertEqual([i["symbols"] for i in v["portfolio"]], [["T00"]])
        self.assertEqual(v["total_rows"], 5)

    def test_load_rejects_and_feed(self):
        con = self.db()
        bad = [{"symbol": "T00", "published_at": "2030-01-01 09:00", "title": "tin từ tương lai", "source": "x"}, {"symbol": "T00", "published_at": "2026-01-05 09:00", "title": "", "source": "x"},
               {"symbol": "abc def", "published_at": "2026-01-05 09:00", "title": "a", "source": "x"}]
        out = news.load(con, bad, self.NOW)
        self.assertEqual((out["added"], len(out["errors"])), (0, 3))
        rss = """<rss><channel><item><title>T03 chia cổ tức &lt;b&gt;10%&lt;/b&gt;</title><link>https://example.vn/a</link><pubDate>Mon, 05 Jan 2026 02:00:00 GMT</pubDate></item>
                 <item><title>Thị trường đi ngang</title><link>http://example.vn/b</link><pubDate>Mon, 05 Jan 2026 03:00:00 GMT</pubDate></item><item><title>không có ngày</title></item></channel></rss>"""
        rows = news.parse_feed(rss, {"source": "Báo thử", "category": "doanh nghiệp"}, {"T03"})
        self.assertEqual([(r["symbol"], r["url"]) for r in rows], [("T03", "https://example.vn/a"), ("*", "")])      # chỉ nhận liên kết https; mục thiếu ngày bị bỏ
        self.assertFalse(news.fetch(con, opener=lambda *a, **k: self.fail("không được gọi mạng khi chưa khai nguồn")))


class Budget(Base):
    def test_cap_invariants(self):
        w = {f"S{i}": x for i, x in enumerate((0.5, 0.2, 0.1, 0.1, 0.05, 0.05))}
        groups = {"S0": "a", "S1": "a", "S2": "b", "S3": "b", "S4": "c", "S5": "c"}
        out = budget.cap(w, 0.25, groups, 0.45)
        self.assertLessEqual(sum(out.values()), 1 + 1e-9)
        self.assertTrue(all(v <= 0.25 + 1e-9 for v in out.values()))
        for g in "abc":
            self.assertLessEqual(sum(v for k, v in out.items() if groups[k] == g), 0.45 + 1e-9)
        self.assertLessEqual(sum(budget.cap({"A": 0.6, "B": 0.4}, 0.2).values()), 0.4 + 1e-9)       # không đủ mã thì phần dư ở lại tiền mặt

    def test_plan(self):
        con = self.db()
        book.cash(con, "DEPOSIT", 200_000_000, self.days[-3])
        book.watch(con, "T08")
        before = con.total_changes
        p = budget.plan(con, {"extra_budget": 300_000_000, "max_single": 15, "min_cash": 10, "assumed_return": 10, "short_share": 40}, {"T00": "SHORT"})
        self.assertEqual(con.total_changes, before)                           # chỉ tính, không ghi gì
        self.assertEqual([s["label"] for s in p["scenarios"]], ["Thận trọng", "Cân bằng", "Tăng trưởng"])
        self.assertEqual(p["capital"], p["current"]["nav"] + 300_000_000)
        self.assertEqual(set(p["universe"]), {"T00", "T01", "T02", "T08"})
        for s in p["scenarios"]:
            spent = sum(a["value"] for a in s["allocations"])
            self.assertAlmostEqual(spent + s["cash_reserve"] + s["rebalance"]["est_costs"], p["capital"], delta=len(s["allocations"]))      # tiền dự trữ đã trừ phí, thuế ước tính
            self.assertGreaterEqual(s["cash_weight"], 0.10 - 1e-9)
            for a in s["allocations"]:
                self.assertEqual(a["shares"] % 100, 0)
                self.assertLessEqual(a["weight"], 0.15 + 1e-9)
                self.assertEqual(a["delta_shares"], a["shares"] - a["current_shares"])
            self.assertIsNone(s["returns"]["MODEL_FORECAST"])                 # mô hình chưa chứng minh được: không dùng để chiếu lợi nhuận
            self.assertTrue(s["returns"]["MODEL_FORECAST_reason"])
            self.assertEqual(s["risk"]["basis"], "HISTORICAL")
            self.assertEqual(s["returns"]["HYPOTHETICAL_ASSUMPTION"]["annual_return_on_equity"], 0.10)
        cash = [s["cash_weight"] for s in p["scenarios"]]
        self.assertEqual(cash, sorted(cash, reverse=True))                    # thận trọng giữ nhiều tiền nhất
        self.assertIsNone(budget.plan(con, {}, {})["scenarios"][0]["returns"]["HYPOTHETICAL_ASSUMPTION"])
        for raw in ({"extra_budget": -1}, {"max_single": 0}, {"risk_tolerance": "liều"}, {"assumed_return": "abc"}, {"extra_budget": "1e99"}):
            with self.assertRaises(ValueError):
                budget.plan(con, raw, {})

    def test_blocked_when_empty(self):
        con = self.db("empty.db", lots=False)
        self.assertIn("blocked", budget.plan(con, {}, {}))


class Web(Base):
    GETS = ["/health", "/api/system/version", "/api/home", "/api/book", "/api/position?s=T00", "/api/market", "/api/symbol?s=T00", "/api/news", "/api/forecasts", "/api/history?h=5",
            "/api/performance", "/api/memory", "/api/live", "/api/agents", "/api/settings"]

    def setUp(self):
        super().setUp()
        self.db().close()
        self.cons.clear()
        self.real = mock.patch.object(pv, "demo", lambda con: False, create=True)      # các test dưới kiểm tra nhãn của CSDL thật; nhãn DEMO của CSDL thử có test riêng (G43-13)
        self.real.start()
        self.addCleanup(self.real.stop)
        off = mock.patch.object(server.s42, "worker_state", lambda: {"status": "OFFLINE"})      # test không được phụ thuộc hay tác động tới worker thật đang chạy trên máy
        off.start()
        self.addCleanup(off.stop)
        self.srv = app.make_server(self.dir / "a.db", 0, server.Handler)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def get(self, path):
        return json.load(urllib.request.urlopen(self.url + path, timeout=30))

    def post(self, path, body, header=True):
        req = urllib.request.Request(self.url + path, json.dumps(body).encode(), {"Content-Type": "application/json"} | ({"X-Requested-With": "model-ck"} if header else {}))
        try:
            with urllib.request.urlopen(req, timeout=30) as f:
                return f.status, json.load(f)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)

    def check_meta(self, m, where):
        self.assertEqual(set(m) & META, META, where)
        self.assertIn(m["data_source"], pv.SOURCES, where)
        self.assertIn(m["data_status"], pv.STATUSES, where)
        self.assertNotIn(m["data_status"], ("LIVE", "DELAYED") if m["data_source"] != "LOCAL_DB" or "tính" in where else (), where)
        for k in ("as_of_timestamp", "fetched_at"):
            if k == "as_of_timestamp" and m[k] is None and "news" in where:      # chưa có tin nào: không có thời điểm để ghi
                continue
            self.assertRegex(m[k], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+07:00$", where)
        self.assertIsInstance(m["is_stale"], bool, where)
        if m["is_stale"]:
            self.assertTrue(m["stale_reason"], where)

    def test_every_route_has_provenance(self):
        for path in self.GETS:
            d = self.get(path)
            self.check_meta(d["meta"], path)
            if path != "/health":
                self.assertIn("data", d, path)

        def walk(x, where):                                                   # mọi phong bì lồng bên trong cũng phải đủ trường
            if isinstance(x, dict):
                if "provenance" in x:
                    self.check_meta(x["provenance"], where + ".provenance")
                for k, v in x.items():
                    walk(v, f"{where}.{k}")
            elif isinstance(x, list):
                for v in x[:3]:
                    walk(v, where)
        for path in ("/api/home", "/api/book", "/api/position?s=T00", "/api/symbol?s=T00", "/api/news"):
            walk(self.get(path)["data"], path)

    def test_statuses_never_pretend_realtime(self):
        home = self.get("/api/home")["data"]
        self.assertEqual(home["book"]["provenance"]["data_status"], "SIMULATED")           # sổ tự ghi không được mang nhãn thật
        self.assertEqual(home["insights"]["provenance"]["data_status"], "PREDICTED")
        self.assertEqual(home["market"]["provenance"]["data_status"], "CACHED")
        self.assertTrue(home["market"]["provenance"]["is_stale"])                          # giá của dữ liệu test đã cũ nhiều năm
        self.assertEqual(self.get("/api/book")["meta"]["data_status"], "SIMULATED")
        self.assertEqual(self.get("/api/forecasts")["meta"]["data_source"], "MODEL_ENGINE")
        for path in ("/api/home", "/api/book", "/api/market", "/api/symbol?s=T00", "/api/forecasts", "/api/performance", "/api/news"):
            self.assertNotEqual(self.get(path)["meta"]["data_status"], "LIVE", path)
        self.assertEqual([i["name"] for i in home["market"]["unavailable_indices"]], ["VN30", "HNX-Index", "UPCoM-Index"])

    def test_home_has_no_system_telemetry(self):
        text = json.dumps(self.get("/api/home")["data"])
        for k in ("cpu_pct", "ram_used", "backend_rss", "heartbeat", '"pid"', '"logs"', "requests"):
            self.assertNotIn(k, text)
        s = self.get("/api/home")["data"]["book"]["summary"]
        for k in ("nav", "cash_available", "invested", "realized", "unrealized", "cum_return", "baseline_date"):
            self.assertIn(k, s)

    def test_version_single_source(self):
        v = self.get("/api/system/version")["data"]
        f = json.loads((ROOT / "config" / "version.json").read_text(encoding="utf-8"))
        self.assertEqual((v["version"], v["environment"], v["release_date"]), (f["version"], f["environment"], f["release_date"]))
        self.assertIn(v["environment"], ("DEVELOPMENT", "STAGING", "PRODUCTION", "DEMO"))
        self.assertTrue(v["build"] and v["label"].startswith("MODEL-CK V4.3"))
        self.assertEqual(self.get("/health")["version"], f["version"])
        self.assertEqual(self.get("/api/settings")["data"]["version"]["version"], f["version"])
        self.assertTrue(all({"version", "date", "status", "features", "fixes", "model", "data"} <= set(c) for c in v["changelog"]))
        self.assertEqual(f["released"], "dev" not in f["version"])                         # bản chưa phát hành phải mang hậu tố dev

    def test_writes(self):
        d = self.get("/api/book")["data"]["summary"]["price_date"]
        self.assertEqual(self.post("/api/ledger", {"kind": "DEPOSIT", "amount": 1e8, "date": d}, header=False)[0], 403)      # trang web khác không ghi được
        self.assertEqual(self.post("/api/ledger", {"kind": "DEPOSIT", "amount": 1e8, "date": d})[0], 200)
        q = self.get("/api/symbol?s=T04")["data"]["quote"]
        code, r = self.post("/api/ledger", {"kind": "BUY", "symbol": "T04", "quantity": 150, "price": q["close"], "date": d})
        self.assertEqual(code, 400)
        self.assertIn("lô chẵn", r["error"])
        self.assertEqual(self.post("/api/ledger", {"kind": "BUY", "symbol": "T04", "quantity": 200, "price": q["close"], "date": d})[0], 200)
        b = self.get("/api/book")["data"]
        h = next(x for x in b["holdings"] if x["symbol"] == "T04")
        self.assertEqual((h["quantity"], h["sellable"], h["pending"]), (200, 0, 200))
        self.assertEqual(b["summary"]["cash"], 100_000_000 - round(200 * q["close"] * 1000) - round(round(200 * q["close"] * 1000) * 0.0015))
        self.assertEqual(self.post("/api/watchlist", {"symbol": "T09"})[0], 200)
        self.assertIn("T09", self.get("/api/market")["data"]["watchlist"])
        price = next(x for x in b["holdings"] if x["symbol"] == "T00")["price"]
        self.assertEqual(self.post("/api/plan", {"symbol": "T00", "strategy": "SHORT", "fields": {"thesis": "<b>x</b>", "target_price": price * 1.1, "entry_conditions": "vượt MA20"}})[0], 200)
        p = self.get("/api/position?s=T00")["data"]
        self.assertEqual((p["position"]["strategy"], p["position"]["plan"]["fields"]["entry_conditions"], p["position"]["risk_reward"]), ("SHORT", "vượt MA20", None))
        self.assertTrue(any("chưa có giá cắt lỗ" in a["text"] for a in p["alerts"]))       # ngắn hạn thiếu cắt lỗ phải cảnh báo
        self.assertEqual(self.post("/api/plan", {"symbol": "T00", "strategy": "SHORT", "fields": {"target_price": price * 1.05, "stop_loss": price * 0.9}})[0], 200)
        p = self.get("/api/position?s=T00")["data"]
        self.assertAlmostEqual(p["position"]["risk_reward"], 0.5, places=2)
        self.assertTrue(any("lợi nhuận/rủi ro" in a["text"] for a in p["alerts"]))         # R:R < 1,5 phải cảnh báo
        code, r = self.post("/api/budget", {"extra_budget": 1e8})
        self.assertEqual((code, r["meta"]["data_status"], len(r["data"]["scenarios"])), (200, "SIMULATED", 3))
        self.assertEqual(self.post("/api/budget", {"extra_budget": -5})[0], 400)
        self.assertEqual(self.post("/api/settings", {"fee_rate_pct": 0.2})[0], 200)
        self.assertEqual(self.post("/api/settings", {"fee_rate_pct": 80})[0], 400)
        self.assertEqual(self.post("/api/khongco", {})[0], 404)
        self.assertEqual(self.post("/api/run", {})[0], 409)                                # worker không chạy trong test: phải báo OFFLINE, không giả vờ xếp hàng

    def test_g13_test_db_is_labelled_demo(self):
        self.real.stop()                                                                   # CSDL của test mang kind=TEST: mọi phong bì phải là DEMO
        try:
            for path in self.GETS:
                m = self.get(path)["meta"]
                self.assertEqual((m["data_source"], m["data_status"]), ("DEMO_FIXTURE", "DEMO"), path)
            self.assertEqual(self.get("/api/home")["data"]["book"]["provenance"]["data_status"], "DEMO")
        finally:
            self.real.start()
        perf = self.get("/api/performance")["data"]
        self.assertIsNone(perf["backtest"])                                                # báo cáo backtest của dữ liệu thật không được ghép vào CSDL thử
        self.assertEqual(self.get("/api/forecasts")["data"]["verdicts"], {})

    def test_g13_g14_settings_and_write_envelopes(self):
        d = self.get("/api/settings")
        self.assertEqual(d["meta"]["data_status"], "LIVE")                                 # trạng thái tiến trình là số đo trực tiếp
        self.assertEqual((d["data"]["data_provenance"]["data_status"], d["data"]["data_provenance"]["is_stale"]), ("CACHED", True))      # còn nguồn giá và CSDL thì không
        self.assertLessEqual({"ledger", "watchlist", "settings"}, {t["name"] for t in d["data"]["database"]["tables"]})
        self.assertEqual(d["data"]["database"]["missing_locks"], [])
        con = sqlite3.connect(self.dir / "a.db")
        con.execute("DROP TRIGGER ledger_delete")
        con.commit()
        con.close()
        self.assertEqual(self.get("/api/settings")["data"]["database"]["missing_locks"], ["ledger_delete"])      # trang Cài đặt phải báo thiếu khóa của sổ V4.3
        day = self.get("/api/book")["data"]["summary"]["price_date"]
        code, r = self.post("/api/ledger", {"kind": "DEPOSIT", "amount": 1e6, "date": day})
        self.assertEqual(code, 200)
        self.check_meta(r["meta"], "POST /api/ledger")
        self.assertEqual(r["meta"]["data_status"], "SIMULATED")

    def test_g15_g18_by_symbol_and_empty_news(self):
        n = self.get("/api/news")["data"]
        self.assertEqual((n["total_rows"], n["provenance"]["as_of_timestamp"]), (0, None))        # chưa có tin thì không mượn ngày của giá cổ phiếu
        for r in self.get("/api/performance")["data"]["by_symbol"]:
            self.assertGreaterEqual(r["n_all"], r["n"])
            self.assertGreaterEqual(r["n"], r["hits"] or 0)

    def test_page(self):
        html = urllib.request.urlopen(self.url + "/", timeout=30).read().decode("utf-8")
        self.assertIn("b.disabled = true", html)                                           # G43-01: khóa nút trong lúc gửi để bấm đúp không tạo hai dòng sổ
        nav = re.search(r"const NAV = \[(.*?)\];", html, re.S).group(1)
        self.assertEqual(re.findall(r"\['[a-z]+', '([^']+)'", nav), MODULES)
        self.assertIn("KHÔNG CÓ GIÁ THỜI GIAN THỰC", html)
        for bad in ("innerHTML", "TODO", "lorem", "Math.random", "eval(", "http://", "https://"):        # không chèn HTML, không dữ liệu giả, không tải gì từ ngoài
            self.assertNotIn(bad, html.replace("http://www.w3.org/2000/svg", ""), bad)
        for token in ("--ceil:", "--up:", "--ref:", "--down:", "--floor:", "tabular-nums", "[data-theme=light]"):
            self.assertIn(token, html)
        try:
            urllib.request.urlopen(urllib.request.Request(self.url + "/api/home", headers={"Host": "evil.example"}), timeout=30)
            self.fail("Host lạ phải bị từ chối")
        except urllib.error.HTTPError as e:
            self.assertEqual(e.code, 403)
        for path in ("/api/symbol?s=<script>", "/api/position?s=", "/api/history?h=7"):
            with self.assertRaises(urllib.error.HTTPError) as c:
                self.get(path)
            self.assertEqual(c.exception.code, 400, path)


class FakeSSI:
    """Máy chủ SSI giả: trả lần lượt các phản hồi đã xếp sẵn và ghi lại mọi yêu cầu."""

    def __init__(self, *replies):
        self.replies, self.seen = list(replies), []

    def __call__(self, req, timeout=None):
        self.seen.append({"url": req.full_url, "method": req.get_method(), "auth": req.get_header("Authorization"), "body": json.loads(req.data) if req.data else None})
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return io.BytesIO(json.dumps(r).encode())


def http_error(code, headers=None):
    return urllib.error.HTTPError("https://x", code, "x", headers or {}, None)


TOKEN = {"status": 200, "data": {"accessToken": "tok-1"}}
OHLC = {"status": "Success", "data": [{"Symbol": "SSI", "TradingDate": "02/01/2026", "Open": "28600", "High": "29000", "Low": "28500", "Close": "28900", "Volume": "1200300", "Value": ""}]}


class SSI(unittest.TestCase):
    def md(self, *replies, **kw):
        self.fake, self.sleeps = FakeSSI(*replies), []
        client = http.Client(config.DATA_BASE, opener=self.fake, sleep=self.sleeps.append, **kw)
        return market_data.MarketData(auth.DataAuth(client, ("my-id", "my-secret")))

    def test_documented_flow(self):
        md = self.md(TOKEN, OHLC)
        r = md.daily_ohlc("SSI", "2026-01-01", "2026-01-05")
        t, q = self.fake.seen
        self.assertEqual((t["method"], t["url"], t["body"]), ("POST", "https://fc-data.ssi.com.vn/api/v2/Market/AccessToken", {"consumerID": "my-id", "consumerSecret": "my-secret"}))
        self.assertTrue(q["url"].startswith("https://fc-data.ssi.com.vn/api/v2/Market/DailyOhlc?"))
        self.assertIn("fromDate=01%2F01%2F2026", q["url"])                    # ngày dạng dd/mm/yyyy theo tài liệu
        self.assertIn("symbol=SSI", q["url"])
        self.assertEqual((q["method"], q["auth"]), ("GET", "Bearer tok-1"))
        self.assertEqual(r["data"][0], {"symbol": "SSI", "date": "2026-01-02", "open": 28600.0, "high": 29000.0, "low": 28500.0, "close": 28900.0, "volume": 1200300.0, "value": None})
        self.assertEqual((r["meta"]["data_source"], r["meta"]["data_status"], r["meta"]["is_stale"]), ("SSI_FC_DATA", "DELAYED", False))
        again = md.daily_ohlc("SSI", "2026-01-01", "2026-01-05")              # trong thời hạn đệm: không gọi mạng lần nữa
        self.assertEqual((len(self.fake.seen), again["meta"]["data_status"]), (2, "CACHED"))

    def test_rate_limit_backoff_and_token_refresh(self):
        md = self.md(TOKEN, http_error(429, {"Retry-After": "3"}), http_error(503), OHLC)
        md.daily_ohlc("SSI", "2026-01-01", "2026-01-05")
        self.assertEqual(self.sleeps[0], 3.0)                                 # tôn trọng Retry-After
        self.assertTrue(1.0 <= self.sleeps[1] <= 2.0)                         # lần hai: lùi dần 2 giây, có nhiễu
        md = self.md(TOKEN, http_error(401), {"data": {"accessToken": "tok-2"}}, OHLC)
        md.daily_ohlc("SSI", "2026-01-01", "2026-01-05")
        self.assertEqual([s["auth"] for s in self.fake.seen], [None, "Bearer tok-1", None, "Bearer tok-2"])      # 401 thì xin token mới đúng một lần
        md = self.md(TOKEN, *[http_error(429)] * 4)
        with self.assertRaises(http.SSIError) as c:
            md.daily_ohlc("SSI", "2026-01-01", "2026-01-05")
        self.assertEqual((c.exception.kind, len(self.sleeps)), ("RATE_LIMIT", 3))          # bỏ cuộc sau 4 lần, không thử vô hạn
        md = self.md(TOKEN, urllib.error.URLError("x"), OHLC)
        self.assertEqual(len(md.daily_ohlc("SSI", "2026-01-01", "2026-01-05")["data"]), 1)
        self.assertEqual([http.backoff(n, rng=lambda: 1.0) for n in (1, 2, 3, 9)], [1.0, 2.0, 4.0, 30.0])

    def test_errors_are_structured(self):
        with self.assertRaises(http.SSIError) as c:
            self.md(TOKEN).call("place_order")
        self.assertEqual(c.exception.kind, "LOCKED")                          # endpoint chưa đối chiếu thì không gọi
        self.assertEqual(self.fake.seen, [])
        with self.assertRaises(ValueError):
            self.md(TOKEN).call("securities", pageIndex=11)
        with self.assertRaises(http.SSIError) as c:
            self.md(*[{"status": 401, "message": "sai khóa", "data": None}] * 2).daily_ohlc("SSI", "2026-01-01", "2026-01-02")
        self.assertEqual(c.exception.kind, "AUTH")
        with self.assertRaises(http.SSIError) as c:
            self.md(TOKEN, {"status": "NoDataFound", "message": "No data found"}).daily_ohlc("SSI", "2026-01-01", "2026-01-02")
        self.assertEqual(c.exception.kind, "BAD_RESPONSE")
        for e in (c.exception,):
            self.assertNotIn("my-secret", str(e))

    def test_secrets_and_order_lock(self):
        keys = {"SSI_DATA_CONSUMER_ID": "id-abc123", "SSI_DATA_CONSUMER_SECRET": "s3cr3t-data-xyz", "SSI_TRADING_CONSUMER_ID": "tid-777", "SSI_TRADING_CONSUMER_SECRET": "s3cr3t-trade-xyz",
                "SSI_TRADING_PRIVATE_KEY": "MIIEvQIBADANBgkq", "SSI_TRADING_EXECUTION_ENABLED": "true"}
        old = {k: os.environ.get(k) for k in keys}
        os.environ.update(keys)
        config.reload()
        try:
            st = config.status()
            text = json.dumps(st, ensure_ascii=False)
            for v in keys.values():
                if v != "true":
                    self.assertNotIn(v, text)                                 # trạng thái gửi xuống giao diện không chứa giá trị khóa
            by = {s["key"]: s for s in st}
            self.assertEqual(by["ssi_data"]["state"], "CONFIGURED_NOT_TESTED")
            self.assertEqual(by["ssi_orders"]["state"], "LOCKED")
            self.assertTrue(config.execution_enabled())
            with self.assertRaises(http.SSIError) as c:
                trading.place_order("BUY", "SSI", 100, 30.0)                  # công tắc bật vẫn không đặt được lệnh
            self.assertEqual(c.exception.kind, "LOCKED")
        finally:
            for k, v in old.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
            config.reload()
        self.assertFalse(config.execution_enabled())                          # mặc định tắt
        self.assertEqual({s["key"]: s["state"] for s in config.status()}["ssi_data"], "NOT_CONFIGURED")
        with self.assertRaises(http.SSIError):
            streaming.connect()
        with self.assertRaises(http.SSIError) as c:
            auth.DataAuth(http.Client(config.DATA_BASE, opener=FakeSSI())).token()
        self.assertEqual(c.exception.kind, "NOT_CONFIGURED")
        for name in ("trading.py", "streaming.py"):                           # hai module bị khóa không có mã gọi mạng
            src = (ROOT / "v43" / "ssi" / name).read_text(encoding="utf-8")
            self.assertNotRegex(src, r"\.request\(|urlopen|socket")
        acct = (ROOT / "v43" / "ssi" / "account_portfolio.py").read_text(encoding="utf-8")
        self.assertNotRegex(acct, r"NewOrder|ModifyOrder|CancelOrder|X-Signature")
        with self.assertRaises((http.SSIError, ValueError)):
            account_portfolio.Account(http.Client(config.TRADE_BASE, opener=FakeSSI()), ("a", "b"), "0001").read("newOrder")

    def test_preview_and_stream_helpers(self):
        ok = trading.preview("SELL", "FPT", 200, 110.0, 107.0)
        self.assertEqual((ok["valid"], ok["sent"], ok["data_status"], ok["fee"], ok["tax"]), (True, False, "SIMULATED", 33000, 22000))
        self.assertFalse(trading.preview("BUY", "FPT", 150, 120.0, 107.0)["valid"])
        self.assertEqual((streaming.channel("X-QUOTE", "SSI"), streaming.channel("MI", "VN30")), ("X-QUOTE:SSI", "MI:VN30"))
        d = streaming.reconnect_delays(6)
        self.assertEqual(d, sorted(d))
        self.assertTrue(streaming.is_silent(0, 10 ** 6) and not streaming.is_silent(100, 101))

    def test_env_example_and_gitignore(self):
        ex = (ROOT / ".env.example").read_text(encoding="utf-8")
        for k in ("SSI_DATA_CONSUMER_ID", "SSI_DATA_CONSUMER_SECRET", "SSI_TRADING_CONSUMER_ID", "SSI_TRADING_CONSUMER_SECRET"):
            self.assertRegex(ex, rf"(?m)^{k}=\s*$")                           # file mẫu không chứa giá trị
        self.assertRegex(ex, r"(?m)^SSI_TRADING_EXECUTION_ENABLED=false\s*$")
        self.assertRegex((ROOT / ".gitignore").read_text(encoding="utf-8"), r"(?m)^\.env$")
        self.assertNotRegex(ex, r"(?m)^[A-Z_]*(PIN|OTP|PRIVATE_KEY)[A-Z_]*=")      # không có chỗ khai PIN, OTP hay khóa RSA


if __name__ == "__main__":
    unittest.main(verbosity=2)
