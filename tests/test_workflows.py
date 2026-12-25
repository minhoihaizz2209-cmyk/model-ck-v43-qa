"""Phase 4: pipeline on synthetic data, P&L reconciliation, Brier and error taxonomy, leakage detection, promotion gate and rollback, readiness, self-check."""
import datetime as dt
import json
import subprocess
import sys

import pytest

from backtest import walk_forward as wf
from helpers import build_research_db, flat, weekdays
from knowledge.llm import OfflineClient
from knowledge.sync_manager import MockDrive
from orchestrator.outcomes import Deferred, Escalated
from orchestrator.state_store import StateStore
from trading import strategy
from trading.market_data import MarketData
from workflows import forecasts as fc
from workflows import friday_audit, live_readiness, self_check, weekend_evolution, weekly_pipeline as wp
from workflows.context import Context

DAYS = weekdays("2025-01-02", "2025-08-01")
WEEK = ["2025-07-21", "2025-07-22", "2025-07-23", "2025-07-24", "2025-07-25"]


def zigzag(days, start, up, down, volume=300_000):
    """Alternating up/down closes (a trend with pullbacks), high/low 0.3 around the close."""
    rows, c = [], start
    for i, d in enumerate(days):
        c = round(c + (up if i % 2 == 0 else -down), 2)
        rows.append((d, c, round(c + 0.3, 2), round(c - 0.3, 2), volume))
    return rows


@pytest.fixture
def world(cfg, tmp_path, clock):
    build_research_db(cfg["resolved"]["research_db"], {"UPA": zigzag(DAYS, 20.0, 0.25, 0.10), "UPB": zigzag(DAYS, 30.0, 0.30, 0.15), "DNA": zigzag(DAYS, 60.0, 0.10, 0.25), "FLT": flat(DAYS)},
                      index=[(d, 1200.0 + i) for i, d in enumerate(DAYS)])
    drive = MockDrive()
    ctx = Context(cfg, StateStore(cfg["resolved"]["state_db"]), clock, transport=drive, llm_client=OfflineClient())
    ctx.store.register_jobs(cfg["jobs"])

    def at(day, hhmm):
        return clock.set(dt.datetime.fromisoformat(f"{day}T{hhmm}:00"))

    def trade_day(day):
        out = {"premarket": wp.premarket(ctx, at(day, "08:15")), "open": wp.execute(ctx, at(day, "09:00")), "atc": wp.execute(ctx, at(day, "14:30")), "eod": wp.eod(ctx, at(day, "15:15"))}
        for job, hhmm in (("premarket", "08:15"), ("eod", "15:15")):                 # what the daemon would have recorded
            ctx.store.create_run(ctx.store.job(job)["job_id"], dt.datetime.fromisoformat(f"{day}T{hhmm}:00"), clock(), "DONE")
        return out
    yield type("World", (), {"ctx": ctx, "cfg": cfg, "at": staticmethod(at), "trade_day": staticmethod(trade_day), "drive": drive, "tmp": tmp_path, "clock": clock})
    ctx.close()


# ---------- forecasts ----------
def test_forecasts_must_be_registered_before_0900_and_are_immutable(world):
    con = world.ctx.broker.con
    f = {"symbol": "UPA", "horizon_sessions": 1, "direction": "UP", "target_low": 20.0, "target_high": 21.0, "confidence": 0.6, "invalidation_level": 19.0, "ref_price": 20.0}
    with pytest.raises(fc.LateForecast):
        fc.register(con, dt.datetime(2025, 7, 21, 9, 0), "2025-07-21", [f], "v1.0.0")
    with pytest.raises(fc.LateForecast):
        fc.register(con, dt.datetime(2025, 7, 22, 8, 0), "2025-07-21", [f], "v1.0.0")              # backdating is refused
    assert fc.register(con, dt.datetime(2025, 7, 21, 8, 59), "2025-07-21", [f], "v1.0.0") == 1
    assert fc.register(con, dt.datetime(2025, 7, 21, 8, 59), "2025-07-21", [f], "v1.0.0") == 0     # idempotent
    for sql in ("UPDATE predictions SET confidence=0.99", "UPDATE predictions SET direction='DOWN'", "UPDATE predictions SET created_at='2025-07-20T08:00:00'", "DELETE FROM predictions"):
        with pytest.raises(Exception, match="cannot be changed|permanent"):
            con.execute(sql)
    con.execute("UPDATE predictions SET resolved_at='x', hit=1")
    with pytest.raises(Exception, match="cannot be changed"):
        con.execute("UPDATE predictions SET hit=0")                                                # resolved once, never re-scored


def test_brier_and_hit_rate_math(world):
    assert fc.brier([{"confidence": 0.7, "hit": 1}, {"confidence": 0.6, "hit": 0}, {"confidence": 0.5, "hit": 1}]) == pytest.approx((0.09 + 0.36 + 0.25) / 3)
    assert fc.brier([{"confidence": 1.0, "hit": 1}]) == 0 and fc.brier([{"confidence": 1.0, "hit": 0}]) == 1 and fc.brier([]) is None
    ctx, con = world.ctx, world.ctx.broker.con
    rows = [{"symbol": s, "horizon_sessions": 1, "direction": d, "target_low": lo, "target_high": hi, "confidence": c, "invalidation_level": inv, "ref_price": ref}
            for s, d, lo, hi, c, inv, ref in (("UPA", "UP", 30.0, 31.0, 0.7, 25.0, 30.42), ("DNA", "UP", 49.0, 50.0, 0.6, 40.0, 49.75), ("FLT", "DOWN", 19.0, 20.0, 0.55, 22.0, 20.0))]
    fc.register(con, world.at("2025-07-21", "08:15"), "2025-07-21", rows, "v1.0.0")
    ctx.market.set_asof("2025-07-21")
    done = {r["symbol"]: r for r in fc.resolve(con, ctx.market, "2025-07-21", world.at("2025-07-21", "15:15"))}
    bars = {s: ctx.market.bar(s, "2025-07-21")["close"] for s in ("UPA", "DNA", "FLT")}
    assert done["UPA"]["hit"] == int(bars["UPA"] > 30.42) and done["DNA"]["hit"] == int(bars["DNA"] > 49.75) and done["FLT"]["hit"] == 0      # FLT closed unchanged: a DOWN call is wrong
    m = fc.metrics(con)
    hits = [done[s]["hit"] for s in ("UPA", "DNA", "FLT")]
    assert m["resolved"] == 3 and m["hits"] == sum(hits) and m["brier"] == pytest.approx(sum((c - h) ** 2 for c, h in zip((0.7, 0.6, 0.55), hits)) / 3)
    assert fc.resolve(con, ctx.market, "2025-07-21", world.clock()) == []                          # nothing is resolved twice


def test_error_taxonomy(world):
    md = world.ctx.market
    md.set_asof("2025-07-25")
    p = {"symbol": "UPA", "direction": "UP", "trade_date": "2025-07-21", "created_at": "2025-07-21T08:15:00"}
    miss, hit, hit_inv = {"hit": 0, "invalidated": 0}, {"hit": 1, "invalidated": 0}, {"hit": 1, "invalidated": 1}
    assert fc.classify(p, hit, md, "2025-07-23") is None
    assert fc.classify(p, hit_inv, md, "2025-07-23") == "sizing_error"
    assert fc.classify(p, hit, md, "2025-07-23", losing_symbols={"UPA"}) == "sizing_error"
    assert fc.classify(p, miss, md, "2025-07-23") == "technical_false_signal"                      # index rising and above its average: only the signal is to blame
    card = {"front": {"tickers": ["UPA"], "date": "2025-07-22", "published_at": "2025-07-22T10:00:00", "sentiment": -0.6}}
    assert fc.classify(p, miss, md, "2025-07-23", cards=[card]) == "news_lag"
    early = {"front": {"tickers": ["UPA"], "date": "2025-07-20", "published_at": "2025-07-20T10:00:00", "sentiment": -0.6}}
    assert fc.classify(p, miss, md, "2025-07-23", cards=[early]) == "technical_false_signal"       # known before registration: not a lag
    down = p | {"direction": "DOWN"}
    assert fc.classify(down, miss, md, "2025-07-23") == "regime_mismatch"                          # a DOWN call against an index above its 50-session average
    md._index[1][md._index[0].index("2025-07-23")] = 1500.0                                        # index +11% over the horizon
    assert fc.classify(down, miss, md, "2025-07-23") == "macro_miss"


# ---------- pipeline, P&L reconciliation ----------
def test_week_runs_end_to_end_and_reconciles(world):
    ctx = world.ctx
    results = [world.trade_day(d) for d in WEEK]
    mon = results[0]
    assert mon["premarket"]["forecasts"] >= 2 and set(mon["premarket"]["candidates"]) == {"UPA", "UPB"}
    assert [o["symbol"] for o in mon["open"]["placed"]] and all(o["side"] == "BUY" for o in mon["open"]["placed"])
    assert results[1]["open"]["placed"] == []                                                      # idempotent: already holding both candidates
    broker = ctx.broker
    fills = broker.get_trade_history()
    assert {f.symbol for f in fills if f.side == "BUY"} == {"UPA", "UPB"} and all(f.quantity % 100 == 0 for f in fills)
    audit = friday_audit.compute(ctx, dt.date(2025, 7, 25))
    cash = 100_000_000 - sum(f.gross + f.fee for f in fills if f.side == "BUY") + sum(f.gross - f.fee - f.tax for f in fills if f.side == "SELL")
    ctx.market.set_asof("2025-07-25")
    holdings = sum(p.total_qty * ctx.market.bar(p.symbol, "2025-07-25")["close"] * 1000 for p in broker.get_positions())
    assert audit["nav_end"] == round(cash + holdings) == broker.nav_history()[-1]["nav"]           # independent recomputation
    assert audit["nav_return"] == pytest.approx(audit["nav_end"] / 100_000_000 - 1)
    assert audit["index_return"] == pytest.approx((1200 + DAYS.index("2025-07-25")) / (1200 + DAYS.index("2025-07-18")) - 1)
    assert audit["alpha"] == pytest.approx(audit["nav_return"] - audit["index_return"])
    assert audit["costs"]["fees"] == sum(f.fee for f in fills) and audit["unrealized_pnl"] == sum(p.unrealized_pnl for p in broker.get_positions())
    assert audit["sessions"] == 5 and audit["rule_violations"] == 0 and friday_audit.reconcile(ctx, audit) == []
    out = friday_audit.run(ctx, world.at("2025-07-25", "15:30"))
    report = ctx.vault.read_text(out["artifact"])
    assert out["artifact"] == "03_Weekly_Reviews/2025-W30/WEEKLY_AUDIT_2025-W30.md" and "READY_FOR_SSI_INTEGRATION: false" in report and "Còn thiếu:" in report
    assert "Kiểm toán tuần 2025-W30" in report and "Brier" in report
    card = json.loads(open(world.cfg["resolved"]["scorecard"], encoding="utf-8").read())
    assert card["READY_FOR_SSI_INTEGRATION"] is False and card["criteria"][0]["value"] == 5 and card["trading_mode"] == "PAPER_DEMO"
    daily = ctx.vault.read_text("03_Weekly_Reviews/2025-W30/daily_2025-07-23.md")
    assert "Báo cáo cuối ngày 23/07/2025" in daily and "PAPER_DEMO" in daily
    assert any(f.endswith("daily_2025-07-25.md") for f in world.drive.files)                       # synced to (mock) Drive
    assert fc.metrics(broker.con)["resolved"] > 0


def test_reconciliation_detects_a_tampered_ledger(world):
    ctx = world.ctx
    world.trade_day("2025-07-21")
    assert friday_audit.reconcile(ctx, {}) == []
    ctx.broker.con.execute("UPDATE cash_ledger SET amount = amount + 1000000 WHERE kind='BUY' AND id=(SELECT min(id) FROM cash_ledger WHERE kind='BUY')")
    problems = friday_audit.reconcile(ctx, {})
    assert any("cash from fills" in p for p in problems)
    with pytest.raises(RuntimeError, match="reconciliation failed"):
        friday_audit.run(ctx, world.at("2025-07-25", "15:30"))


def test_jobs_defer_instead_of_inventing_prices(world):
    ctx = world.ctx
    for job, hhmm in ((wp.premarket, "08:15"), (wp.execute, "09:00"), (wp.eod, "15:15"), (wp.market_data, "15:05")):
        with pytest.raises(Deferred, match="no market data|no bars"):
            job(ctx, world.at("2025-08-05", hhmm))                                                 # the database ends on 2025-08-01
    assert wp.premarket(ctx, world.at("2025-08-09", "08:15"))["skipped"]                           # Saturday
    with pytest.raises(Deferred, match="before 09:00"):
        wp.premarket(ctx, world.at("2025-07-21", "09:05") and dt.datetime(2025, 7, 21, 8, 15))     # the slot was 08:15 but the clock says 09:05
    assert ctx.broker.get_trade_history() == [] and fc.metrics(ctx.broker.con)["pending"] == 0


def test_tier1_can_veto_a_triggered_candidate(world):
    class Veto:
        name, calls = "fake", 0

        def complete(self, prompt, timeout=None):
            Veto.calls += 1
            return '{"decisions": [{"symbol": "UPA", "confirm": false, "reason": "tin xấu"}, {"symbol": "UPB", "confirm": true}]}' if "decisions" in prompt else "Nhận định ngắn."
    ctx = Context(world.cfg, world.ctx.store, world.clock, transport=world.drive, llm_client=Veto())
    wp.premarket(ctx, world.at("2025-07-21", "08:15"))
    out = wp.execute(ctx, world.at("2025-07-21", "09:00"))
    assert [o["symbol"] for o in out["placed"]] == ["UPB"] and "Tier 1 phủ quyết" in out["rejected"][0]["reason"]
    calls = Veto.calls
    wp.execute(ctx, world.at("2025-07-22", "10:30"))
    assert ctx.tokens_used > 0 and Veto.calls >= calls                                             # model use is recorded in the token ledger
    ctx._broker.close()


# ---------- leakage ----------
def test_walk_forward_flags_look_ahead_and_keeps_windows_apart(world):
    db, paper = world.cfg["resolved"]["research_db"], world.cfg["paper"]
    honest = wf.walk_forward(db, strategy.default_playbook(), "2025-07-18", paper, folds=2, fold_sessions=20, purge=5)
    assert honest["leakage_violations"] == 0 and honest["rule_violations"] == 0 and all(honest["leakage_checks"].values())
    (a1, b1), (a2, b2) = honest["windows"]
    assert b2 == "2025-07-18" and DAYS.index(a2) - DAYS.index(b1) == 6 and DAYS.index(b1) - DAYS.index(a1) == 19      # 5 purged sessions between folds
    assert honest["aggregate"]["trades"] >= 0 and honest["folds"][0]["buys"] > 0
    leaky = strategy.default_playbook()
    leaky["signal"]["lag"] = 0                                                                     # reads the bar of the session being traded
    res = wf.walk_forward(db, leaky, "2025-07-18", paper, folds=2, fold_sessions=20, purge=5)
    assert res["leakage_violations"] == 40 and res["leakage_checks"]["no_look_ahead_reads"] is False and res["aggregate"]["trades"] == 0
    assert "signal.lag=0 outside [1, 5]" in strategy.validate(leaky)


def test_backtest_applies_full_friction(world):
    res = wf.simulate(world.cfg["resolved"]["research_db"], strategy.default_playbook(), "2025-06-02", "2025-07-18", world.cfg["paper"])
    assert res["buys"] > 0 and res["fees"] > 0 and res["rule_violations"] == 0 and res["leakage_violations"] == 0
    free = wf.simulate(world.cfg["resolved"]["research_db"], strategy.default_playbook(), "2025-06-02", "2025-07-18", world.cfg["paper"] | {"buy_fee": 0.0, "sell_fee": 0.0, "sell_tax": 0.0})
    assert free["final_nav"] > res["final_nav"]                                                    # costs really reduce the result


# ---------- promotion gate ----------
def audit_file(world, errors, resolved=20, hits=8, brier=0.26, week="2025-W30", day=dt.date(2025, 7, 25)):
    a = {"week": week, "forecast": {"resolved": resolved, "hits": hits, "brier": brier, "errors": {k: errors.get(k, 0) for k in fc.ERROR_CLASSES}}}
    world.ctx.vault.write_text(world.ctx.vault.weekly_path(day, f"audit_{week}.json"), json.dumps(a))
    return a


def test_candidate_is_derived_only_from_audit_evidence(world):
    champ = strategy.default_playbook()
    none, why = weekend_evolution.propose({"week": "W", "forecast": {"resolved": 4, "hits": 1, "errors": {"technical_false_signal": 3}}}, champ)
    assert none is None and "chưa đủ bằng chứng" in why
    cand, why = weekend_evolution.propose(audit_file(world, {"technical_false_signal": 9, "macro_miss": 3}), champ)
    assert cand["version"] == "v1.1.0" and cand["signal"]["min_momentum"] == 0.05 and champ["signal"]["min_momentum"] == 0.03 and "tín hiệu kỹ thuật giả" in why
    cand, _ = weekend_evolution.propose(audit_file(world, {"regime_mismatch": 7}), champ)
    assert cand["signal"]["regime_filter"] is True
    cand, _ = weekend_evolution.propose(audit_file(world, {"sizing_error": 7}), champ)
    assert cand["exit"]["stop_loss"] == 0.08 and cand["sizing"]["target_weight"] == 0.135
    assert strategy.validate(cand) == [] and strategy.bump("v1.9.3") == "v1.10.0"


def test_failed_gate_rolls_back_and_leaves_the_live_playbook_untouched(world):
    ctx = world.ctx
    audit_file(world, {"technical_false_signal": 9})
    champion = wp.ensure_playbook(ctx)
    before = ctx.vault.hash(ctx.vault.PLAYBOOK)
    world.at("2025-07-26", "09:00")
    tests_ran = []
    leaky = strategy.default_playbook() | {"version": "v1.1.0"}
    leaky["signal"] = leaky["signal"] | {"lag": 0}
    out = weekend_evolution.run(ctx, world.clock(), candidate=leaky, reason="leaky", allow_lag_zero=True, test_runner=lambda: tests_ran.append(1) or (True, "ok"), git_root=world.tmp)
    assert out["promoted"] is False and "Rò rỉ dữ liệu" in out["failed_gates"][0] and tests_ran == []          # cheap gates first: tests never ran
    assert ctx.vault.hash(ctx.vault.PLAYBOOK) == before and ctx.vault.playbook()["version"] == "v1.0.0"
    same = strategy.default_playbook() | {"version": "v1.1.0"}
    out = weekend_evolution.run(ctx, world.clock(), candidate=same, reason="tests red", test_runner=lambda: (False, "1 failed"), git_root=world.tmp)
    assert out["promoted"] is False and "Bộ kiểm thử không đạt 100%" in out["failed_gates"][0] and ctx.vault.hash(ctx.vault.PLAYBOOK) == before
    worse = strategy.default_playbook() | {"version": "v1.1.0"}
    worse["signal"] = worse["signal"] | {"min_momentum": 0.30}                                      # never trades
    out = weekend_evolution.run(ctx, world.clock(), candidate=worse, reason="no trades", test_runner=lambda: (True, "ok"), git_root=world.tmp)
    assert out["promoted"] is False and any("Quá ít giao dịch" in g for g in out["failed_gates"]) and ctx.vault.hash(ctx.vault.PLAYBOOK) == before
    bad = strategy.default_playbook() | {"version": "v1.1.0", "sizing": {"target_weight": 0.9, "max_positions": 5}}
    out = weekend_evolution.run(ctx, world.clock(), candidate=bad, reason="out of bounds", test_runner=lambda: (True, "ok"), git_root=world.tmp)
    assert "không hợp lệ" in out["failed_gates"][0] and ctx.vault.playbook() == champion
    lessons = ctx.vault.read_text(ctx.vault.LESSONS)
    assert lessons.count("bị loại") == 4
    assert (world.tmp / "experiments" / "exp_week-2025-W30" / "v1_1_0" / "strategy_playbook_candidate.yaml").exists()
    assert '"severity": "WARN"' in (world.tmp / "logs" / "notifications.log").read_text(encoding="utf-8")


def test_passing_candidate_is_promoted_with_version_bump_and_archive(world):
    ctx = world.ctx
    audit_file(world, {"technical_false_signal": 9})
    wp.ensure_playbook(ctx)
    world.at("2025-07-26", "09:00")
    matching = strategy.default_playbook() | {"version": "v1.1.0"}                                  # same rules: out-of-sample result matches the champion exactly
    out = weekend_evolution.run(ctx, world.clock(), candidate=matching, reason="matches champion", test_runner=lambda: (True, "all passed"), git_root=world.tmp)
    assert out["promoted"] is True and out["failed_gates"] == [] and ctx.vault.playbook()["version"] == "v1.1.0"
    archived = [f for f in ctx.vault.list("_archive", "strategy_playbook.yaml", include_archive=True)]
    assert len(archived) == 1 and "version: v1.0.0" in ctx.vault.read_text(archived[0])            # the previous playbook is kept
    assert "v1.0.0 -> v1.1.0" in ctx.vault.read_text(ctx.vault.LESSONS)
    late = weekend_evolution.run(ctx, world.at("2025-07-27", "21:30"), candidate=matching)
    assert late["skipped"] and "deadline" in late["summary"]
    assert weekend_evolution.run(ctx, world.at("2025-08-02", "09:00"))["skipped"]                  # no audit for that week: nothing happens


def test_weekend_job_records_candidate_on_a_git_branch_without_touching_main(world):
    repo = world.tmp / "repo"
    repo.mkdir()
    git = lambda *a: subprocess.run(["git", *a] if __import__("shutil").which("git") else [r"C:\Program Files\Git\cmd\git.exe", *a], cwd=repo, capture_output=True, text=True)
    git("init", "-q", "-b", "main")
    (repo / "README.md").write_text("scratch")
    git("add", "-A")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "init")
    head = git("rev-parse", "HEAD").stdout.strip()
    ctx = world.ctx
    audit_file(world, {"technical_false_signal": 9})
    world.at("2025-07-26", "09:00")
    out = weekend_evolution.run(ctx, world.clock(), test_runner=lambda: (True, "ok"), git_root=repo)       # candidate derived from the audit
    assert out["candidate"] == "v1.1.0" and out["branch"] == "exp/week-2025-W30"
    assert "min_momentum: 0.05" in git("show", "exp/week-2025-W30:strategy_playbook_candidate.yaml").stdout
    assert git("rev-parse", "main").stdout.strip() == head and git("status", "--porcelain").stdout.strip() == "" and git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "main"


def test_repeated_bad_weeks_escalate_instead_of_tuning(world):
    for i, (week, day) in enumerate((("2025-W28", dt.date(2025, 7, 11)), ("2025-W29", dt.date(2025, 7, 18)), ("2025-W30", dt.date(2025, 7, 25)))):
        audit_file(world, {"technical_false_signal": 12}, resolved=20, hits=5, brier=0.34, week=week, day=day)
    world.at("2025-07-26", "09:00")
    with pytest.raises(Escalated, match="3 tuần kiểm toán liên tiếp"):
        weekend_evolution.run(world.ctx, world.clock(), git_root=world.tmp)
    assert "## 6. Prompt sẵn dùng cho Anthropic" in (world.tmp / "HANDOFF.md").read_text(encoding="utf-8")
    assert world.ctx.vault.playbook()["version"] == "v1.0.0"


# ---------- readiness ----------
def test_readiness_scorecard_criteria(world):
    ctx, store = world.ctx, world.ctx.store
    world.at("2025-07-25", "16:00")
    card = live_readiness.update(ctx)
    assert card["READY_FOR_SSI_INTEGRATION"] is False and len(card["missing"]) == 5 and card["criteria"][0]["value"] == 0
    days = [d for d in DAYS if "2025-06-23" <= d <= "2025-07-25"]                                   # 25 sessions
    for d in days:
        for job, hhmm in (("premarket", "08:15"), ("eod", "15:15")):
            store.create_run(store.job(job)["job_id"], dt.datetime.fromisoformat(f"{d}T{hhmm}:00"), world.clock(), "DONE")
    con = ctx.broker.con
    fc.ensure(con)
    for i in range(40):                                                                             # 28 of 40 right at 0.65 confidence: Brier 0.2125
        con.execute("INSERT INTO predictions (created_at, trade_date, symbol, horizon_sessions, direction, target_low, target_high, confidence, invalidation_level, ref_price, due_date, resolved_at, outcome_price, hit, in_band, invalidated) "
                    "VALUES ('2025-07-01T08:15:00', ?, 'UPA', 1, 'UP', 1, 2, 0.65, 0.5, 1, '2025-07-02', '2025-07-02T15:15:00', 1.5, ?, 1, 0)", (f"2025-06-{i % 28 + 1:02d}-{i}", int(i % 10 < 7)))
    for i in range(12):
        con.execute("INSERT INTO fills (order_id, ts, trade_date, symbol, side, quantity, price, gross, fee, tax, slippage_cost, realized_pnl, cost_basis) VALUES (?, 'x', '2025-07-10', 'UPA', 'SELL', 100, 20, 2000000, 3000, 2000, 0, ?, 1)",
                    (f"o{i}", 50_000 if i % 3 else -40_000))
    card = live_readiness.update(ctx)
    assert card["READY_FOR_SSI_INTEGRATION"] is True and card["missing"] == [] and card["criteria"][0]["value"] == 25 and card["criteria"][4]["value"] == 0.2125
    assert card["live_trading_enabled"] is False                                                    # ready is necessary, not sufficient: the code lock still holds
    store.con.execute("INSERT INTO circuit_events (module_name, at, event) VALUES ('trading', '2025-07-20T10:00:00', 'OPEN')")
    card = live_readiness.update(ctx)
    assert card["READY_FOR_SSI_INTEGRATION"] is False and "bộ ngắt mạch" in card["missing"][0]
    store.con.execute("DELETE FROM circuit_events")
    rid = store.create_run(store.job("execute")["job_id"], dt.datetime(2025, 7, 24, 9, 0), world.clock(), "TIMED_OUT")      # a hang nobody recovered
    card = live_readiness.update(ctx)
    assert [c["key"] for c in card["criteria"] if not c["passed"]] == ["stable_trading_days", "no_unrecovered_hangs"] and card["criteria"][0]["value"] == 1
    store.update_run(rid, status="DONE")
    store.con.execute("DELETE FROM job_runs WHERE slot LIKE '2025-07-10%' AND job_id=?", (store.job("eod")["job_id"],))    # one missed end-of-day report
    assert live_readiness.update(ctx)["criteria"][0]["value"] == 11
    assert "READY_FOR_SSI_INTEGRATION: false" in "\n".join(live_readiness.markdown(live_readiness.update(ctx)))


# ---------- self-check with bounded auto-debug ----------
@pytest.fixture
def broken_repo(tmp_path):
    repo = tmp_path / "proj"
    (repo / "tests").mkdir(parents=True)
    (repo / "calc.py").write_text("def add(a, b):\n    return a - b\n", newline="\n")
    (repo / "tests" / "test_calc.py").write_text("import sys, pathlib\nsys.path.insert(0, str(pathlib.Path(__file__).parent.parent))\nfrom calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n", newline="\n")
    (repo / ".gitignore").write_text("__pycache__/\n", newline="\n")
    exe = __import__("shutil").which("git") or r"C:\Program Files\Git\cmd\git.exe"
    run = lambda *a: subprocess.run([exe, *a], cwd=repo, capture_output=True, text=True)
    run("init", "-q", "-b", "main")
    run("add", "-A")
    run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "init")
    return repo, run


GOOD = "```diff\n--- a/calc.py\n+++ b/calc.py\n@@ -1,2 +1,2 @@\n def add(a, b):\n-    return a - b\n+    return a + b\n```"
WRONG = "```diff\n--- a/calc.py\n+++ b/calc.py\n@@ -1,2 +1,2 @@\n def add(a, b):\n-    return a - b\n+    return a * b\n```"
CHEAT = "```diff\n--- a/tests/test_calc.py\n+++ b/tests/test_calc.py\n@@ -6,2 +6,2 @@\n def test_add():\n-    assert add(2, 3) == 5\n+    assert True\n```"


class Scripted:
    name = "fake"

    def __init__(self, *replies):
        self.replies, self.calls = list(replies), 0

    def complete(self, prompt, timeout=None):
        self.calls += 1
        return self.replies[min(self.calls, len(self.replies)) - 1]


def test_self_check_fixes_on_a_branch_within_three_attempts(world, broken_repo):
    repo, git = broken_repo
    llm = Scripted(CHEAT, WRONG, GOOD)
    ctx = Context(world.cfg, world.ctx.store, world.clock, transport=world.drive, llm_client=llm)
    out = self_check.run(ctx, world.at("2025-07-21", "15:45"), root=repo, command=["-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"])
    assert out["tests"] == "fixed_on_branch" and llm.calls == 3 and len(out["attempts"]) == 3
    assert "file kiểm thử" in out["attempts"][0] and "kiểm thử vẫn lỗi" in out["attempts"][1] and "làm kiểm thử đạt" in out["attempts"][2]
    assert (repo / "calc.py").read_text() == "def add(a, b):\n    return a - b\n" and git("status", "--porcelain").stdout.strip() == ""      # main tree untouched, nothing merged
    assert "return a + b" in git("show", "fix/auto-20250721:calc.py").stdout and git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "main"


def test_self_check_escalates_after_three_failed_attempts(world, broken_repo):
    repo, git = broken_repo
    llm = Scripted(WRONG)
    ctx = Context(world.cfg, world.ctx.store, world.clock, transport=world.drive, llm_client=llm)
    with pytest.raises(Escalated, match="3 lần sửa tự động"):
        self_check.run(ctx, world.at("2025-07-21", "15:45"), root=repo, command=["-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"])
    assert llm.calls == 3                                                                           # bounded: never a fourth try
    handoff = (world.tmp / "HANDOFF.md").read_text(encoding="utf-8")
    assert handoff.count("\n1. Lần 1") == 1 and "3. Lần 3" in handoff and "assert add(2, 3) == 5" in handoff and "test_calc.py" in handoff
    assert (repo / "calc.py").read_text() == "def add(a, b):\n    return a - b\n"
    offline = Context(world.cfg, world.ctx.store, world.clock, transport=world.drive, llm_client=OfflineClient())
    with pytest.raises(Escalated):
        self_check.run(offline, world.at("2025-07-22", "15:45"), root=repo, command=["-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"])
    ok = self_check.run(offline, world.clock(), root=repo, command=["-c", "print('1 passed')"])
    assert ok["tests"] == "pass"
