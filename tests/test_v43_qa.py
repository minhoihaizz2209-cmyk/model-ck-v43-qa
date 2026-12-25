"""Test tái hiện các phát hiện của Gemini trong đợt QA đối kháng V4.3 (docs/reviews/gemini_v43_qa.md). Tên test mang mã phát hiện G43-xx.

Mỗi test ở đây đã được chạy trên mã trước khi sửa và KHÔNG ĐẠT, rồi mới sửa mã cho tới khi đạt (kết quả ghi trong V43_RELEASE_REPORT.md).
"""
import json
import sys
import threading
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import tests.test_v43 as t43  # noqa: E402
from v4 import core  # noqa: E402
from v42 import agents as ag  # noqa: E402
from v43 import book, budget, db, news, rules  # noqa: E402
from v43.ssi import http, trading  # noqa: E402


def clone(con, src, dst, upto=None, volume=True):
    """Thêm mã `dst` có giá như `src` tới hết ngày `upto`; volume=False thì khối lượng để trống."""
    for r in con.execute("SELECT * FROM prices WHERE symbol=? ORDER BY date", (src,)).fetchall():
        if upto is None or r[1] <= upto:
            con.execute("INSERT INTO prices VALUES (?,?,?,?,?)", (dst, *tuple(r)[1:]))
    for r in con.execute("SELECT * FROM bars WHERE symbol=? ORDER BY date", (src,)).fetchall():
        if upto is None or r[1] <= upto:
            con.execute("INSERT INTO bars VALUES (?,?,?,?,?)", (dst, r[1], r[2], r[3], r[4] if volume else None))
    con.commit()


class Ledger(t43.Base):
    def test_g01_write_is_atomic(self):
        con = self.db()
        d = self.days[-5]
        book.cash(con, "DEPOSIT", 100_000_000, d)
        real = book._insert

        def broken(*a):
            raise RuntimeError("đĩa đầy")
        book._insert = broken
        try:
            with self.assertRaises(RuntimeError):
                book.trade(con, "BUY", "T03", 100, self.close("T03", d), d)
        finally:
            book._insert = real
        con.rollback()
        self.assertEqual(con.execute("SELECT count(*) FROM positions").fetchone()[0], 3)       # không để lại lô mồ côi khi dòng sổ không ghi được
        self.assertEqual(book.summary(con)["summary"]["positions"], 3)

    def test_g01_two_buys_at_once(self):
        con = self.db()
        d = self.days[-5]
        book.cash(con, "DEPOSIT", 100_000_000, d)
        px = self.close("T03", d)
        qty, gate, got = rules.round_lot(60_000_000 / (px * 1000)), threading.Barrier(2), []

        def buy():
            c = db.open_db(self.dir / "a.db", "TEST")
            try:
                gate.wait(10)
                book.trade(c, "BUY", "T03", qty, px, d)
                got.append("ok")
            except ValueError as e:
                got.append(str(e))
            finally:
                c.close()
        ts = [threading.Thread(target=buy) for _ in range(2)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(30)
        self.assertEqual(sorted(x == "ok" for x in got), [False, True], got)                   # đủ tiền cho một lệnh: đúng một lệnh được ghi
        s = book.summary(con)["summary"]                                                       # sổ vẫn chạy lại được
        self.assertGreaterEqual(s["cash"], 0)
        self.assertEqual(len({r[0] for r in con.execute("SELECT lot_id FROM positions")}), con.execute("SELECT count(*) FROM positions").fetchone()[0])

    def test_g02_unsettled_sale_cannot_be_withdrawn(self):
        con = self.db()
        last = self.days[-1]
        s = book.trade(con, "SELL", "T00", 1000, self.close("T00", last), last)
        net = s["amount"] - s["fee"] - s["tax"]
        with self.assertRaisesRegex(ValueError, "T\\+2"):
            book.cash(con, "WITHDRAW", net, last)                                              # tiền bán hôm nay chưa về
        px = self.close("T05", last)
        book.trade(con, "BUY", "T05", rules.round_lot(net * 0.9 / (px * 1000)), px, last)      # mua bằng tiền bán chờ về thì được (sức mua)
        sm = book.summary(con)["summary"]
        self.assertEqual(sm["cash_pending"], net)
        self.assertEqual(sm["cash_available"], 0)                                              # số rút được không bao giờ âm
        with self.assertRaises(ValueError):
            book.cash(con, "WITHDRAW", 1_000_000, last)
        old = self.days[-6]                                                                    # bán từ 5 phiên trước thì tiền đã về, rút được
        s2 = book.trade(con, "SELL", "T01", 1000, self.close("T01", old), old)
        book.cash(con, "WITHDRAW", 1_000_000, self.days[-3])
        self.assertGreater(s2["amount"], 0)

    def test_g05_return_after_withdrawing_most_capital(self):
        con = self.db("b.db", lots=False)
        d0, d1, d2 = self.days[-12], self.days[-9], self.days[-5]
        book.cash(con, "DEPOSIT", 100_000_000, d0)
        px = self.close("T03", d0)
        book.trade(con, "BUY", "T03", rules.round_lot(90_000_000 / (px * 1000)), px, d0)
        book.trade(con, "SELL", "T03", rules.round_lot(90_000_000 / (px * 1000)), self.close("T03", d1), d1)
        cash = book.summary(con)["summary"]["cash"]
        book.cash(con, "WITHDRAW", cash - 5_000_000, d2)
        sm = book.summary(con)["summary"]
        self.assertEqual(sm["nav"], 5_000_000)
        self.assertAlmostEqual(sm["cum_return"], sm["realized"] / 100_000_000, places=9)       # trên tổng vốn đã góp, không phải trên phần còn lại sau khi rút
        self.assertAlmostEqual(sm["realized_pct"], sm["realized"] / 100_000_000, places=9)
        self.assertLess(abs(sm["cum_return"]), 0.5)
        book.cash(con, "WITHDRAW", 5_000_000, d2)                                              # rút hết: vốn góp ròng có thể âm nếu đã lãi, tỷ suất vẫn phải cùng dấu với lãi/lỗ
        sm = book.summary(con)["summary"]
        self.assertEqual((sm["cum_return"] > 0) - (sm["cum_return"] < 0), (sm["realized"] > 0) - (sm["realized"] < 0))

    def test_g06_missing_and_halted_prices(self):
        con = self.db("c.db", lots=False)
        last, d = self.days[-1], self.days[-30]
        clone(con, "T05", "HLT", upto=self.days[-4])                                           # mã ngừng giao dịch 3 phiên gần nhất
        core.import_positions(con, [{"book": "SIM", "lot_id": "no-price", "symbol": "ZZZ", "quantity": 1000, "buy_price": 50.0, "buy_date": d},
                                    {"book": "SIM", "lot_id": "halted", "symbol": "HLT", "quantity": 1000, "buy_price": self.close("T05", d), "buy_date": d}])
        b = book.summary(con)
        h = {x["symbol"]: x for x in b["holdings"]}
        self.assertEqual(b["summary"]["missing_price"], ["ZZZ"])
        self.assertEqual((h["ZZZ"]["unrealized"], h["ZZZ"]["value"], h["ZZZ"]["priced"]), (0, 50_000_000, False))      # thiếu giá: ghi theo giá vốn, không coi như mất trắng
        self.assertEqual((h["HLT"]["day_pnl"], h["HLT"]["day_change"], h["HLT"]["color"]), (None, None, "REF"))        # không có giá phiên mới nhất: không có thay đổi trong phiên
        self.assertEqual(b["summary"]["day_pnl"], 0)
        self.assertAlmostEqual(b["summary"]["nav"] - b["summary"]["contributed"], b["summary"]["realized"] + b["summary"]["unrealized"], delta=2)
        book.cash(con, "DEPOSIT", 500_000_000, last)
        lo, close = con.execute("SELECT b.low, p.close FROM bars b JOIN prices p USING (symbol, date) WHERE symbol='T03' AND date=?", (last,)).fetchone()
        self.assertNotEqual(lo, close)
        book.trade(con, "BUY", "T03", 1000, lo, last)                                          # mua trong phiên hôm nay tại giá thấp nhất
        t = next(x for x in book.summary(con)["holdings"] if x["symbol"] == "T03")
        self.assertEqual(t["day_pnl"], round(1000 * (close - lo) * 1000))                      # lãi trong phiên tính từ giá mua, không phải từ giá tham chiếu

    def test_g16_lot_dated_outside_sessions(self):
        con = self.db("d.db", lots=False)
        early = (core.dt.date.fromisoformat(self.days[0]) - core.dt.timedelta(days=7)).isoformat()
        self.assertNotIn(early, self.days)
        r = core.import_positions(con, [{"book": "SIM", "lot_id": "early", "symbol": "T00", "quantity": 500, "buy_price": 10.0, "buy_date": early}])
        self.assertEqual(r["added"], 1)
        b = book.summary(con)                                                                  # trước đây: KeyError
        self.assertEqual((b["holdings"][0]["quantity"], b["holdings"][0]["sellable"]), (500, 500))


class Rules(unittest.TestCase):
    def test_g07_ceiling_floor_only_at_the_limit(self):
        self.assertEqual(rules.limits(50.0), (46.5, 53.5))
        self.assertEqual([rules.color(c, 50.0) for c in (53.5, 53.4, 50.0, 46.6, 46.5)], ["CEILING", "UP", "REF", "DOWN", "FLOOR"])
        self.assertEqual(rules.color(1.0, 1.0, "HNX"), "REF")                                  # đứng giá không bao giờ là trần
        self.assertEqual(rules.limits(0.5, "HNX"), (0.4, 0.6))                                 # biên độ nhỏ hơn một bước giá: trần/sàn cách tham chiếu một bước giá
        self.assertEqual(rules.color(0.6, 0.5, "HNX"), "CEILING")

    def test_g07_g17_preview_checks(self):
        self.assertFalse(trading.preview("BUY", "FPT", 100, 107.03, 107.0)["valid"])           # sai bước giá 100 đ
        self.assertTrue(trading.preview("BUY", "FPT", 100, 107.1, 107.0)["valid"])
        self.assertTrue(trading.preview("BUY", "PVS", 100, 42.0, 39.0, exchange="HNX")["valid"])      # HNX ±10%
        self.assertFalse(trading.preview("BUY", "PVS", 100, 42.0, 39.0)["valid"])
        for bad in (float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                trading.preview("BUY", "FPT", 100, bad, 107.0)
        with self.assertRaises(ValueError):
            trading.preview("BUY", "FPT", 100, 107.0, 0)


class Budget(t43.Base):
    def test_g10_cap_redistribution(self):
        out = budget.cap({"A": 0.9, "B": 0.0, "C": 0.0}, 0.5)
        self.assertAlmostEqual(out["B"], 0.2)
        self.assertAlmostEqual(out["C"], 0.2)
        out = budget.cap({"A": 0.6, "B": 0.4}, 0.5, {"A": "x", "B": "y"}, None)                # không có trần ngành thì không được lỗi
        self.assertLessEqual(max(out.values()), 0.5 + 1e-9)
        for w in ({"A": 0.7, "B": 0.2, "C": 0.1}, {"A": 0.34, "B": 0.33, "C": 0.33}, {f"S{i}": 0.1 for i in range(10)}):
            self.assertTrue(all(v <= 0.3 + 1e-9 for v in budget.cap(w, 0.3).values()))

    def test_g08_stale_symbol_left_out(self):
        con = self.db()
        clone(con, "T05", "OLD", upto=self.days[-40])
        book.watch(con, "OLD")
        book.watch(con, "T08")
        p = budget.plan(con, {"extra_budget": 300_000_000}, {})
        self.assertNotIn("OLD", p["universe"])
        self.assertTrue(any("OLD" in n for n in p["notes"]))
        for s in p["scenarios"]:
            for a in s["allocations"]:
                self.assertAlmostEqual(a["price"], self.close(a["symbol"], self.days[-1]), delta=0.006, msg=a["symbol"])      # mọi mã tính theo giá của đúng phiên ghi trên trang

    def test_g09_null_volume_cash_floor_and_real_risk(self):
        con = self.db()
        clone(con, "T06", "NUL", volume=False)
        for s in ("NUL", "T03", "T04", "T05", "T06", "T07", "T08", "T09"):
            book.watch(con, s)
        p = budget.plan(con, {"extra_budget": 10_000_000_000, "min_cash": 10, "max_single": 20, "max_drawdown": 1}, {})      # trước đây: TypeError vì khối lượng trống
        days, closes, _ = budget.history(con, p["universe"])
        for s in p["scenarios"]:
            self.assertGreaterEqual(s["cash_weight"], 0.10 - 1e-9, s["key"])                   # dự trữ tiền tối thiểu vẫn giữ sau khi trừ phí
            spent = sum(a["value"] for a in s["allocations"])
            rets = budget.basket(days, closes, {a["symbol"]: a["value"] / spent for a in s["allocations"] if a["value"]})
            real = budget.risk(days, [x * s["equity_weight"] for x in rets])
            self.assertAlmostEqual(s["risk"]["portfolio_max_drawdown"], real["max_drawdown"], places=9)      # rủi ro tính trên tỷ trọng thật sau làm tròn lô
            self.assertLessEqual(-s["risk"]["portfolio_max_drawdown"], 0.01 + 1e-9, s["key"])  # không vượt mức sụt giảm người dùng chấp nhận
            self.assertTrue(s["guard"])

    def test_g09_t2_blocked_sells(self):
        con = self.db()
        last = self.days[-1]
        book.cash(con, "DEPOSIT", 2_000_000_000, last)
        px = self.close("T03", last)
        book.trade(con, "BUY", "T03", 20_000, px, last)                                        # mua hôm nay: chưa bán được
        p = budget.plan(con, {"max_single": 1}, {})
        for s in p["scenarios"]:
            self.assertIn("T03", s["rebalance"]["t2_blocked"])
            self.assertTrue(any("T+2" in w for w in s["warnings"]))


class News(t43.Base):
    def feeds(self, url):
        f = self.dir / "feeds.json"
        f.write_text(json.dumps({"feeds": [{"url": url, "source": "Nguồn thử"}]}), encoding="utf-8")
        old, news.FEEDS = news.FEEDS, f
        self.addCleanup(setattr, news, "FEEDS", old)

    def test_g04_private_hosts_and_redirects(self):
        con, called = self.db(), []
        self.feeds("https://localhost/rss")
        out = news.fetch(con, opener=lambda *a, **k: called.append(a))
        self.assertEqual(called, [])                                                           # không mở kết nối tới địa chỉ nội bộ
        self.assertIn("không công khai", out[0]["error"])
        with self.assertRaises(ValueError):
            news.public_host("https://127.0.0.1/x")
        self.assertIs(news.fetch.__defaults__[0], news.SAFE_OPEN)                              # mặc định: không theo chuyển hướng
        with self.assertRaisesRegex(ValueError, "chuyển hướng"):
            news._NoRedirect().redirect_request(None, None, 302, "Found", {}, "http://127.0.0.1:8768/api/settings")

    def test_g18_date_without_weekday(self):
        rss = "<rss><channel><item><title>Tin A</title><link>https://example.vn/a</link><pubDate>05 Jan 2026 02:00:00 GMT</pubDate></item></channel></rss>"
        rows = news.parse_feed(rss, {"source": "Báo thử"}, set())
        self.assertEqual([r["published_at"][:16] for r in rows], ["2026-01-05T02:00"])


class SSI(t43.SSI):
    test_documented_flow = test_rate_limit_backoff_and_token_refresh = test_errors_are_structured = test_secrets_and_order_lock = None
    test_preview_and_stream_helpers = test_env_example_and_gitignore = None                    # chỉ mượn máy chủ giả, không chạy lại test gốc

    def test_g11_bad_200_is_not_cached(self):
        md = self.md(t43.TOKEN, {"status": 500, "message": "lỗi tạm", "data": None}, t43.OHLC)
        with self.assertRaises(http.SSIError):
            md.daily_ohlc("SSI", "2026-01-01", "2026-01-05")
        r = md.daily_ohlc("SSI", "2026-01-01", "2026-01-05")                                   # lần sau phải gọi lại SSI, không trả lỗi cũ từ bộ đệm
        self.assertEqual((len(r["data"]), r["meta"]["data_status"]), (1, "DELAYED"))

    def test_g11_units_dates_page_size_and_cache_time(self):
        t = [0.0]
        md = self.md(t43.TOKEN, t43.OHLC, clock=lambda: t[0])
        r = md.daily_ohlc("SSI", "2026-01-01", "2026-01-05")
        self.assertEqual((r["data"][0]["date"], r["meta"]["price_unit"]), ("2026-01-02", "VND"))
        t[0] = 200.0
        again = md.daily_ohlc("SSI", "2026-01-01", "2026-01-05")
        self.assertEqual(again["meta"]["data_status"], "CACHED")
        age = core.dt.datetime.fromisoformat(r["meta"]["fetched_at"]) - core.dt.datetime.fromisoformat(again["meta"]["fetched_at"])
        self.assertGreater(age.total_seconds(), 190)                                           # bản lưu mang thời điểm lấy thật, không phải lúc đọc lại
        with self.assertRaises(ValueError):
            md.call("securities", pageSize=5)                                                  # tài liệu SSI chỉ cho 10, 20, 50, 100, 1000

    def test_g17_retry_after_http_date(self):
        self.assertGreaterEqual(http.backoff(1, retry_after="Wed, 21 Oct 2026 07:28:00 GMT", rng=lambda: 1.0), 0)
        md = self.md(t43.TOKEN, t43.http_error(429, {"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}), t43.OHLC)
        self.assertEqual(len(md.daily_ohlc("SSI", "2026-01-01", "2026-01-05")["data"]), 1)


class Worker(t43.Base):
    def test_g12_portfolio_agent_reads_ledger(self):
        from v43 import worker as w43
        con = self.db()
        before = w43.fingerprint(con)
        d = self.days[-5]
        book.trade(con, "SELL", "T00", 1000, self.close("T00", d), d)
        self.assertNotEqual(w43.fingerprint(con), before)                                      # lệnh bán làm chuỗi agent chạy lại
        ctx = types.SimpleNamespace(con=con, asof=self.days[-1])
        rows = ag.Portfolio.holdings(ctx)
        self.assertEqual(sorted(r["symbol"] for r in rows), ["T01", "T02"])                    # mã đã bán hết không còn trong báo cáo của agent
        self.assertEqual(sorted(r["symbol"] for r in ag.Portfolio.holdings(types.SimpleNamespace(con=con, asof=self.days[-10]))), ["T00", "T01", "T02"])      # trước ngày bán: vẫn còn
        self.assertTrue(all(r["quantity"] == 1000 and r["last"] for r in rows))


if __name__ == "__main__":
    unittest.main()
