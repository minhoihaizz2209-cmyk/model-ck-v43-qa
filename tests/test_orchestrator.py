"""Phase 1: schedule coalescing, timeout isolation, preflight deferral, three-strike circuit breaker. Jobs are real subprocesses."""
import datetime as dt
import sys
import time

import pytest

from orchestrator import scheduler
from orchestrator.circuit_breaker import CircuitBreaker
from orchestrator.daemon import Daemon
from orchestrator.preflight import Preflight
from orchestrator.state_store import StateStore

PY = sys.executable
MON = dt.datetime(2025, 7, 21, 7, 0)


def job(name, code, schedule="daily 08:00", **kw):
    return {"name": name, "module": kw.pop("module", name), "schedule": schedule, "tier": "tier0_python", "coalesce": True, "timeout_sec": 30, "max_retries": 0,
            "needs_network": False, "valid_for_min": 0, "command": [PY, "-c", code], **kw}


def make(cfg, jobs, clock, **kw):
    cfg["jobs"] = jobs
    cfg["orchestrator"] |= {"backoff_base_sec": 2, "backoff_cap_sec": 60}
    store = StateStore(cfg["resolved"]["state_db"])
    pf = Preflight(store, cfg, {"network": lambda: True, "disk_free_mb": lambda: 10_000, "core_server": lambda: True} | kw.pop("checks", {}))
    d = Daemon(cfg, store, clock, pf, rng=lambda: 1.0, **kw)
    d.tick()                                             # first sight: registers the starting instant, runs nothing
    return d


def statuses(d, name):
    return [r["status"] for r in d.store.runs(job=name)][::-1]


# ---------- scheduler ----------
def test_spec_parsing_and_slots():
    assert scheduler.parse("mon-fri 08:15")[0] == {0, 1, 2, 3, 4}
    assert scheduler.parse("sat-sun 09:00")[0] == {5, 6}
    assert scheduler.parse("fri 15:30,16:00")[1] == [dt.time(15, 30), dt.time(16, 0)]
    with pytest.raises(ValueError):
        scheduler.parse("someday 25:00")
    got = scheduler.slots_between("mon-fri 09:00,14:30", MON, MON + dt.timedelta(days=1, hours=3))
    assert got == [dt.datetime(2025, 7, 21, 9, 0), dt.datetime(2025, 7, 21, 14, 30), dt.datetime(2025, 7, 22, 9, 0)]
    assert scheduler.next_slot("mon-fri 08:15", dt.datetime(2025, 7, 25, 9, 0)) == dt.datetime(2025, 7, 28, 8, 15)      # Friday after the slot -> Monday


def test_sleep_wake_coalesces_to_one_latest_slot():
    woke = MON + dt.timedelta(days=2, hours=5)           # asleep from Monday 07:00 to Wednesday 12:00: three 08:00 slots missed
    run, skipped = scheduler.due("daily 08:00", MON, woke, coalesce=True)
    assert run == [dt.datetime(2025, 7, 23, 8, 0)] and skipped == 2
    run, skipped = scheduler.due("daily 08:00", MON, woke, coalesce=False)
    assert len(run) == 3 and skipped == 0
    # a pre-market brief that is still valid for only 44 minutes is skipped entirely when the laptop wakes at 10:00
    assert scheduler.due("mon-fri 08:15", MON, MON.replace(hour=10), True, valid_for_min=44) == ([], 1)


# ---------- daemon ----------
def test_daemon_runs_one_catchup_after_three_missed_windows(cfg, clock, tmp_path):
    marker = tmp_path / "ran.txt"
    d = make(cfg, [job("learn", f"open(r'{marker}', 'a').write('x\\n')")], clock)
    clock.advance(days=2, hours=5)                       # laptop slept across three scheduled windows (Mon, Tue, Wed 08:00)
    d.tick()
    assert d.drain()
    runs = d.store.runs(job="learn")
    assert len(runs) == 1 and runs[0]["status"] == "DONE" and runs[0]["coalesced_slots"] == 2
    assert runs[0]["slot"] == "2025-07-23T08:00:00"
    assert marker.read_text().count("x") == 1            # the job body really ran exactly once
    d.tick()
    assert len(d.store.runs(job="learn")) == 1           # and nothing is replayed on the following tick


def test_stalled_job_is_killed_and_never_blocks_others(cfg, clock):
    d = make(cfg, [job("stuck", "import time; time.sleep(120)", timeout_sec=1), job("quick", "print('ok')")], clock)
    clock.advance(hours=2)
    t0 = time.monotonic()
    d.tick()
    assert time.monotonic() - t0 < 5                     # launching is non-blocking
    pid = d.running[next(i for i, r in d.running.items() if r["job"]["name"] == "stuck")]["proc"]
    deadline = time.monotonic() + 20
    while d.running and time.monotonic() < deadline:
        t = time.monotonic()
        d.tick()
        assert time.monotonic() - t < 5
        time.sleep(0.2)
    assert statuses(d, "quick") == ["DONE"]
    assert statuses(d, "stuck") == ["TIMED_OUT"]
    assert pid.poll() is not None                        # the stalled worker process is really gone
    assert "timeout" in d.store.runs(job="stuck")[0]["error_summary"]


def test_preflight_defers_then_recovers(cfg, clock):
    net = {"up": False}
    d = make(cfg, [job("crawl", "print('ok')", needs_network=True)], clock, checks={"network": lambda: net["up"]})
    clock.advance(hours=2)
    d.tick()
    run = d.store.runs(job="crawl")[0]
    assert (run["status"], run["error_summary"]) == ("DEFERRED", "no network") and run["next_attempt_at"] > clock().isoformat()
    assert not d.running
    d.tick()                                             # before the backoff elapses nothing is retried
    assert statuses(d, "crawl") == ["DEFERRED"]
    net["up"] = True
    clock.advance(seconds=5)
    d.tick()
    assert d.drain()
    assert statuses(d, "crawl") == ["DONE"]              # same run row, now completed


def test_preflight_gates(cfg, clock):
    store = StateStore(cfg["resolved"]["state_db"])
    cfg["jobs"] = [job("up", "pass"), job("down", "pass", depends_on=["up"]), job("llm", "pass", tier="tier1_antigravity")]
    store.register_jobs(cfg["jobs"])
    free = {"mb": 10_000}
    pf = Preflight(store, cfg, {"network": lambda: True, "disk_free_mb": lambda: free["mb"], "core_server": lambda: True})
    now, down, llm = clock(), store.job("down"), store.job("llm")
    assert pf.check(down, now, now) == (False, "upstream up is not run for 2025-07-21")
    rid = store.create_run(store.job("up")["job_id"], now, now, "FAILED")
    assert "upstream up is FAILED" in pf.check(down, now, now)[1]             # never run downstream on a failed upstream
    store.update_run(rid, status="DONE")
    assert pf.check(down, now, now) == (True, None)
    free["mb"] = 10
    assert "free disk" in pf.check(down, now, now)[1]
    free["mb"] = 10_000
    assert pf.check(llm, now, now) == (True, None)
    store.add_tokens(now, "agy", "tier1_antigravity", cfg["llm"]["tier1_daily_token_budget"], 0)
    assert "token budget" in pf.check(llm, now, now)[1]
    assert pf.check(down, now, now) == (True, None)                           # the budget gate only applies to Tier-1 jobs
    store.beat("daemon", 1, now - dt.timedelta(hours=1))
    assert "heartbeat" in pf.check(down, now, now)[1]


def test_three_strikes_open_only_the_failing_module(cfg, clock):
    calls = []
    d = make(cfg, [job("bad", "raise SystemExit(1)", schedule="daily 08:00,09:00,10:00,11:00,12:00", module="scraper"), job("good", "print('ok')", schedule="daily 08:00,09:00,10:00,11:00,12:00", module="core")],
             clock, on_escalate=lambda **k: calls.append(k))
    for hour in (8, 9, 10, 11):
        clock.set(MON.replace(hour=hour, minute=1))
        d.tick()
        assert d.drain()
    assert statuses(d, "bad") == ["FAILED", "FAILED", "ESCALATED", "DEFERRED"]             # third strike escalates; the fourth slot is not even started
    assert "circuit breaker OPEN" in d.store.runs(job="bad")[0]["error_summary"]
    assert statuses(d, "good") == ["DONE"] * 4                                             # the healthy module never stopped
    assert len(calls) == 1 and calls[0]["module"] == "scraper"                             # exactly one escalation
    br = {b["module_name"]: b for b in d.breaker.all()}
    assert (br["scraper"]["state"], br["scraper"]["consecutive_failures"]) == ("OPEN", 3)
    assert br["core"]["state"] == "CLOSED"


def test_breaker_half_open_trial_and_reset(cfg, clock):
    store = StateStore(cfg["resolved"]["state_db"])
    b = CircuitBreaker(store, threshold=3, cooldown_min=60)
    now = clock()
    assert [b.failure("m", now, "e") for _ in range(3)] == [False, False, True]
    assert not b.allows("m", now + dt.timedelta(minutes=59))
    later = now + dt.timedelta(minutes=61)
    assert b.state("m", later) == "HALF_OPEN" and b.allows("m", later)
    assert b.failure("m", later, "again") is True                                         # a failed trial re-opens at once
    assert b.state("m", later) == "OPEN"
    b.reset("m", later)
    assert b.state("m", later) == "CLOSED"
    b.failure("m", later, "e")
    b.success("m", later)
    assert b.all()[0]["consecutive_failures"] == 0
    assert len(b.opened_since(now)) == 2


def test_self_deferral_is_not_a_failure(cfg, clock):
    d = make(cfg, [job("data", "raise SystemExit(75)", schedule="daily 08:00,09:00,10:00,11:00", module="md")], clock)
    for hour in (8, 9, 10, 11):
        clock.set(MON.replace(hour=hour, minute=1))
        d.tick()
        assert d.drain()
    assert set(statuses(d, "data")) == {"DEFERRED"}
    assert d.breaker.state("md", clock()) == "CLOSED"


def test_pause_resume_and_orphan_recovery(cfg, clock):
    d = make(cfg, [job("a", "print('ok')")], clock)
    d.store.put("paused", True)
    clock.advance(hours=2)
    d.tick()
    assert d.store.runs(job="a") == [] and d.store.heartbeat("daemon")["status"] == "PAUSED"
    d.store.put("paused", False)
    clock.advance(days=1)
    d.tick()
    assert d.drain() and statuses(d, "a") == ["DONE"]
    rid = d.store.create_run(d.store.job("a")["job_id"], clock(), clock(), "RUNNING")        # a run left behind by a crashed daemon
    d2 = Daemon(cfg, d.store, clock, d.preflight)
    assert d2.store.runs(job="a")[0]["run_id"] == rid and d2.store.runs(job="a")[0]["status"] == "FAILED"
