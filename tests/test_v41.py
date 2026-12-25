"""Test V4.1 trên dữ liệu giả, không đụng data/research.db."""
import contextlib
import io
import random
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from v41 import agents, experiment as ex, store  # noqa: E402
from v4 import core  # noqa: E402


def days(n, start="2021-01-04"):
    d, out = core.dt.date.fromisoformat(start), []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += core.dt.timedelta(days=1)
    return out


def panel(n=420, syms=12, momentum=0.0, seed=3):
    rng, ds, px = random.Random(seed), days(n), {}
    for k in range(syms):
        c, drift = [100.0], (k - syms / 2) * momentum
        for _ in range(n - 1):
            c.append(c[-1] * (1 + drift + rng.gauss(0, .015)))
        px[f"T{k:02}"] = (ds, c, [x * 1.01 for x in c], [x * .99 for x in c], [rng.uniform(1, 2) * 1e6 for _ in ds])
    idx = [100.0]
    for _ in range(n - 1):
        idx.append(idx[-1] * (1 + rng.gauss(0, .01)))
    return store.Panel(px, {"VNINDEX": (ds, idx), "USDVND": (ds, [23000 + i for i in range(n)])})


def build(p, protocol="CAL7"):
    wins = ex.windows(p.sessions(), protocol)
    weeks, truths = ex.prepare(p, wins), []
    for w, part in zip(weeks, ex.split(len(weeks))):
        w["part"] = part
        t = ex.reveal(p, w)
        w["ic"] = ex.ic_of(w, t)
        truths.append(t)
    return weeks, truths


class Windows(unittest.TestCase):
    def test_calendar_days_sessions_and_holidays(self):
        ds = [d for d in days(300) if not "2022-01-31" <= d <= "2022-02-04"]            # nghỉ Tết cả tuần
        cal = {e: (p, n) for p, e, n in ex.windows(ds, "CAL7")}
        self.assertEqual(cal["2022-01-21"], ("2022-01-14", 5))
        self.assertEqual(cal["2022-02-11"], ("2022-01-28", 5))                         # 7 ngày trước là ngày nghỉ, lùi về phiên thật gần nhất
        self.assertNotIn("2022-02-04", cal)
        self.assertTrue(all(n == 7 for _, _, n in ex.windows(ds, "SES7")))

    def test_split_is_chronological(self):
        s = ex.split(200)
        self.assertEqual((s.count("train"), s.count("val"), s.count("test")), (80, 60, 60))
        self.assertEqual(s, sorted(s, key=["train", "val", "test"].index))


class NoLookAhead(unittest.TestCase):
    def test_future_cannot_change_any_model(self):
        a = panel()
        cut = a.sessions()[300]
        bend = lambda ds, v, k: [x * (k if d > cut else 1) for d, x in zip(ds, v)]
        b = store.Panel({s: (t[0], *(bend(t[0], v, 3) for v in t[1:])) for s, t in a.px.items()}, {s: (t[0], bend(t[0], t[1], .5)) for s, t in a.market.items()})
        for parts in ([], ["pool", "mom", "rev", "lowvol", "sector", "regime"], ["ens", "cal"]):
            ra, rb = (ex.run(parts, *build(x), "CAL7", "m")[0] for x in (a, b))
            pa, pb = ({(r["symbol"], r["date"]): r["p"] for r in r0 if r["date"] <= cut} for r0 in (ra, rb))
            self.assertGreater(len(pa), 300)
            self.assertEqual(pa, pb)

    def test_view_hides_the_future_and_lags_fx(self):
        p = panel()
        d = p.sessions()[200]
        v = p.view(d)
        self.assertEqual(max(t[0][-1] for t in v.px.values()), d)
        self.assertLess(v.market["USDVND"][0][-1], d)


class Learning(unittest.TestCase):
    def test_planted_signal_is_found_and_noise_is_not(self):
        """Tín hiệu cài sẵn phải được chấp nhận; bước ngẫu nhiên thì không yếu tố nào được dùng."""
        weeks, truths = build(panel(700, 20, momentum=.0008))
        _, (w, _) = ex.run(["ens"], weeks, truths, "CAL7", "m")
        self.assertGreater(w.get("mom", 0), .3)
        new, old = (ex.pick(ex.run(p, weeks, truths, "CAL7", "m")[0], "val") for p in (["pool", "mom"], ["pool"]))
        self.assertLess(ex.brier_gap(new, old, .99)[0][2], 0)
        weeks, truths = build(panel(700, 20))
        self.assertEqual(ex.run(["ens"], weeks, truths, "CAL7", "m")[1][0], {})

    def test_audit_rejects(self):
        v = panel().view("2021-12-31")
        ok = agents.audit(v, "2021-12-31", (.4, .3, .3), {}, {})
        self.assertTrue(all(ok.values()))
        self.assertFalse(all(agents.audit(v, "2021-12-30", (.4, .3, .3), {}, {}).values()))
        self.assertFalse(all(agents.audit(v, "2021-12-31", (.4, .3, .3), {"mom": 1}, {"mom": (.02, 1.1)}).values()))
        self.assertFalse(all(agents.audit(v, "2021-12-31", (.9, .05, .05), {}, {}).values()))


class Store(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.con = store.open_db(Path(t.name) / "r.db", "TEST")
        self.addCleanup(self.con.close)

    def test_forecasts_are_sealed_before_outcomes(self):
        row = ("m", "CAL7", "AAA", "2025-01-03", "2025-01-10", 5, 10, .4, .3, .3, 1, 9, 10, 11, .1, "x", "test", "t")
        q = "INSERT INTO replay_forecast VALUES (" + ",".join("?" * 18) + ")"
        self.con.execute(q, row)
        self.con.execute("INSERT INTO replay_outcome VALUES ('CAL7','AAA','2025-01-03',11,9,12,'t')")
        for sql, args in ((q, ("m2", *row[1:])), ("UPDATE replay_forecast SET p_up=1", ()), ("DELETE FROM replay_forecast", ()), ("UPDATE replay_outcome SET realized=1", ())):
            with self.assertRaises(sqlite3.IntegrityError):
                self.con.execute(sql, args)

    def test_one_mistake_never_becomes_a_rule(self):
        with self.assertRaises(sqlite3.IntegrityError):
            store.remember(self.con, "ERROR", "k", "c", {}, "s", "cao", "DA_KIEM_CHUNG", n=1, clusters=1)
        self.assertEqual(store.remember(self.con, "ERROR", "k", "c", {}, "s", "thấp", "DE_XUAT", n=1, clusters=1), 1)
        self.assertEqual(store.remember(self.con, "ERROR", "k", "c2", {}, "s", "cao", "DA_KIEM_CHUNG", n=50, clusters=10), 2)
        with self.assertRaises(sqlite3.IntegrityError):
            self.con.execute("DELETE FROM memory")


class Measure(unittest.TestCase):
    def test_no_direction_ties_and_overlap(self):
        """Không dự báo nào nghiêng hướng thì không được hỏng; hòa điểm thì bằng mua đều; cửa sổ chồng lấn thì không ghép lãi."""
        weeks, truths = build(panel(300, 8))
        rows = [r | {"p": (.35, .35, .3), "score": 0.0} for r in ex.pick(ex.run([], weeks, truths, "CAL7", "m")[0], "val")]
        m = ex.measure(rows, 8)
        self.assertNotIn("direction", m["score"])
        self.assertIsNone(m["mean_adverse_pct"])
        self.assertEqual(m["strategy"]["total_return_pct"], m["equal_weight"]["total_return_pct"])
        self.assertIsNone(ex.measure([r | {"h": 7} for r in rows], 8)["strategy"])

    def test_entry_is_the_next_session(self):
        p = panel(300, 8)
        wk = build(p)[0][3]
        ds, c = p.px["T00"][:2]
        self.assertEqual(ex.reveal(p, wk)["T00"][3], c[ds.index(wk["P"]) + 1])


class Calibration(unittest.TestCase):
    def test_learns_from_raw_probabilities(self):
        weeks, truths = build(panel(420, 12, momentum=.0008))
        base = {(r["symbol"], r["date"]): r["p"] for r in ex.run([], weeks, truths, "CAL7", "m")[0]}
        seen, real = [], ex.calibrate.fit
        ex.calibrate.fit = lambda rows, asof: (seen.extend(rows), real(rows, asof))[1]
        try:
            ex.run(["cal"], weeks, truths, "CAL7", "m")
        finally:
            ex.calibrate.fit = real
        self.assertGreater(len(seen), 300)
        self.assertTrue(all(r["p"] == base[r["symbol"], r["date"]] for r in seen))


class HoldoutOnce(unittest.TestCase):
    def test_crash_rolls_back_and_success_locks(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            con, p = store.open_db(d / "r.db", "TEST"), panel(400, 10)
            for s, (ds, c, hi, lo, v) in p.px.items():
                con.executemany("INSERT INTO prices VALUES (?,?,?,'t','t')", [(s, a, b) for a, b in zip(ds, c)])
                con.executemany("INSERT INTO bars VALUES (?,?,?,?,?)", [(s, *x) for x in zip(ds, hi, lo, v)])
            for s, (ds, c) in p.market.items():
                con.executemany("INSERT INTO market VALUES (?,?,?,'t')", [(s, a, b) for a, b in zip(ds, c)])
            con.commit()
            ex.write_json("dev.json", {"trials": [1] * 9, "stages": {"v4_baseline": [], "v41_agents": ["ens"], "v41_learn": ["ens", "cal"]}}, d)
            count = lambda: con.execute("SELECT count(*) FROM replay_forecast").fetchone()[0]
            real, ex.causes = ex.causes, lambda rows: 1 / 0
            try:
                with self.assertRaises(ZeroDivisionError):
                    ex.cmd_holdout(con, d)
            finally:
                ex.causes = real
            self.assertEqual((count(), (d / "holdout.lock").exists(), (d / "holdout.json").exists()), (0, False, False))
            with contextlib.redirect_stdout(io.StringIO()):
                ex.cmd_holdout(con, d)
            self.assertGreater(count(), 500)
            with self.assertRaises(SystemExit):
                ex.cmd_holdout(con, d)
            con.close()


class Golden(unittest.TestCase):
    def test_numbers_do_not_drift(self):
        """Đổi code mà làm đổi con số thì phải là cố ý. Giá trị chuẩn ghi ngày 25/12/2026."""
        weeks, truths = build(panel(300, 8))
        rows = ex.run(["pool", "mom", "regime"], weeks, truths, "CAL7", "m")[0]
        got = [len(rows), round(sum(r["p"][0] for r in rows), 6), round(sum(r["real"] / r["ref"] for r in rows), 6), round(sum(r["score"] for r in rows), 6)]
        self.assertEqual(got, GOLDEN)


GOLDEN = [288, 83.511752, 287.751107, -14.986568]

if __name__ == "__main__":
    unittest.main()
