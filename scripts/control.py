"""Operator CLI for the V5 orchestrator.

  python scripts/control.py start                 run the daemon in this terminal (Ctrl+C stops it)
  python scripts/control.py status                jobs, last runs, breakers, tokens, sync queue, paper account, readiness
  python scripts/control.py health                exit 0 only when the daemon heartbeat is fresh and no breaker is open
  python scripts/control.py pause | resume        stop / restart scheduling (running jobs finish)
  python scripts/control.py resume <module>       close that module's circuit breaker after a human fixed the cause
  python scripts/control.py run-once <job>        run one job now through the same gates (preflight, breaker, isolated process)
"""
import argparse
import datetime as dt
import json
import logging
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from orchestrator import scheduler, settings  # noqa: E402
from orchestrator.circuit_breaker import CircuitBreaker  # noqa: E402
from orchestrator.state_store import StateStore  # noqa: E402
from trading import safety  # noqa: E402


def pid_alive(pid):
    if not pid:
        return False
    if os.name == "nt":
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
        if not h:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(h)
        return code.value == 259
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def daemon_state(store, cfg, now):
    hb = store.heartbeat("daemon")
    if not hb:
        return "OFFLINE", "never started"
    age = (now - dt.datetime.fromisoformat(hb["last_seen_at"])).total_seconds()
    if hb["status"] == "STOPPED" or not pid_alive(hb["pid"]):
        return "OFFLINE", f"last seen {hb['last_seen_at']}"
    if age > cfg["orchestrator"]["heartbeat_stale_sec"]:
        return "STALE", f"pid {hb['pid']} alive but heartbeat is {int(age)} s old"
    return ("PAUSED" if hb["status"] == "PAUSED" else "RUNNING"), f"pid {hb['pid']}, heartbeat {int(age)} s ago"


def snapshot(cfg, store, now):
    """Everything `status` prints, as plain data (also served by the web terminal). Read from real state only."""
    state, detail = daemon_state(store, cfg, now)
    jobs = []
    for j in store.jobs():
        last = store.last_run(j["name"])
        nxt = scheduler.next_slot(j["schedule_spec"], now)
        jobs.append({"name": j["name"], "module": j["module"], "tier": j["tier"], "schedule": j["schedule_spec"], "enabled": bool(j["enabled"]), "next_slot": nxt.isoformat() if nxt else None,
                     "last_status": last["status"] if last else None, "last_slot": last["slot"] if last else None, "last_note": ((last or {}).get("error_summary") or "").splitlines()[0][:140] if last and last.get("error_summary") else None})
    card = None
    try:
        card = json.loads(Path(cfg["resolved"]["scorecard"]).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    q = dict(store.con.execute("SELECT status, count(*) FROM pending_sync_queue GROUP BY status").fetchall())
    return {"as_of": now.isoformat(), "trading_mode": safety.TRADING_MODE, "live_trading_enabled": safety.LIVE_TRADING_ENABLED, "daemon": {"state": state, "detail": detail}, "paused": bool(store.get("paused")),
            "jobs": jobs, "breakers": CircuitBreaker(store).all(), "tokens_today": {"tier1_used_est": store.tokens_used(now.date()), "tier1_daily_cap": cfg["llm"]["tier1_daily_token_budget"]},
            "sync_queue": q, "last_handoff": store.get("last_handoff"),
            "readiness": None if card is None else {"READY_FOR_SSI_INTEGRATION": card["READY_FOR_SSI_INTEGRATION"], "generated_at": card["generated_at"], "missing": card["missing"]}}


def print_status(snap):
    print(f"MODEL-CK V5 | {snap['as_of']} | mode {snap['trading_mode']} | live trading enabled: {snap['live_trading_enabled']}")
    print(f"Daemon: {snap['daemon']['state']} ({snap['daemon']['detail']})" + (" | scheduling PAUSED" if snap["paused"] else ""))
    print(f"\n{'JOB':18} {'MODULE':12} {'SCHEDULE':34} {'LAST':10} {'LAST SLOT':17} NEXT SLOT")
    for j in snap["jobs"]:
        print(f"{j['name']:18} {j['module']:12} {j['schedule']:34} {j['last_status'] or '-':10} {(j['last_slot'] or '-')[:16]:17} {(j['next_slot'] or '-')[:16]}" + ("" if j["enabled"] else "  [disabled]"))
        if j["last_note"] and j["last_status"] != "DONE":
            print(f"{'':18} note: {j['last_note']}")
    bad = [b for b in snap["breakers"] if b["state"] != "CLOSED"]
    print("\nCircuit breakers: " + ("all closed" if not bad else "; ".join(f"{b['module_name']} {b['state']} until {b['cooldown_until']}" for b in bad)))
    t = snap["tokens_today"]
    print(f"Tier-1 tokens today (estimate): {t['tier1_used_est']:,} of {t['tier1_daily_cap']:,}")
    print("Drive sync queue: " + (", ".join(f"{k} {v}" for k, v in sorted(snap["sync_queue"].items())) or "empty"))
    if snap["last_handoff"]:
        print(f"Last HANDOFF: {snap['last_handoff']['at']} module {snap['last_handoff']['module']} -> {snap['last_handoff']['path']}")
    r = snap["readiness"]
    print("Live readiness: " + ("no scorecard yet (written by the Friday audit)" if r is None else f"READY_FOR_SSI_INTEGRATION={str(r['READY_FOR_SSI_INTEGRATION']).lower()} as of {r['generated_at']}"))
    for m in (r or {}).get("missing", []):
        print(f"  - {m}")


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["start", "status", "pause", "resume", "run-once", "health"])
    ap.add_argument("target", nargs="?")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    cfg = settings.load()
    now = settings.now()
    if a.command == "start":
        from workflows.context import build_daemon
        log_dir = Path(cfg["resolved"]["notifications_log"]).parent
        log_dir.mkdir(parents=True, exist_ok=True)
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", handlers=[logging.StreamHandler(), logging.FileHandler(log_dir / "daemon.log", encoding="utf-8")])
        store = StateStore(cfg["resolved"]["state_db"])
        state, detail = daemon_state(store, cfg, now)
        if state in ("RUNNING", "PAUSED"):
            print(f"A daemon is already running ({detail}); not starting a second one.")
            return 1
        print(f"Starting daemon: mode {safety.TRADING_MODE}, live trading enabled: {safety.LIVE_TRADING_ENABLED}. Ctrl+C to stop.")
        build_daemon(cfg, store=store).run_forever()
        return 0
    store = StateStore(cfg["resolved"]["state_db"])
    store.register_jobs(cfg["jobs"])
    try:
        if a.command == "status":
            snap = snapshot(cfg, store, now)
            print(json.dumps(snap, ensure_ascii=False, indent=1)) if a.json else print_status(snap)
            return 0
        if a.command == "health":
            snap = snapshot(cfg, store, now)
            problems = ([] if snap["daemon"]["state"] in ("RUNNING", "PAUSED") else [f"daemon {snap['daemon']['state']}: {snap['daemon']['detail']}"]) + [f"breaker {b['module_name']} is {b['state']}" for b in snap["breakers"] if b["state"] == "OPEN"]
            print("HEALTHY" if not problems else "UNHEALTHY: " + "; ".join(problems))
            return 0 if not problems else 1
        if a.command == "pause":
            store.put("paused", True, now)
            print("Scheduling paused. Jobs already running will finish; nothing new starts until `resume`.")
            return 0
        if a.command == "resume":
            if a.target:
                CircuitBreaker(store).reset(a.target, now, by="operator")
                print(f"Circuit breaker for module {a.target} closed by operator.")
            else:
                store.put("paused", False, now)
                print("Scheduling resumed.")
            return 0
        if a.command == "run-once":
            if not a.target or not store.job(a.target):
                print("Usage: run-once <job>. Jobs: " + ", ".join(j["name"] for j in store.jobs()))
                return 2
            from workflows.context import build_daemon
            d = build_daemon(cfg, store=store)
            run_id = d.run_now(a.target, now)
            d.drain(timeout=store.job(a.target)["timeout_sec"] + 60)
            run = next(r for r in store.runs(job=a.target, limit=20) if r["run_id"] == run_id)
            print(f"{a.target}: {run['status']}" + (f" | {run['error_summary']}" if run["error_summary"] else "") + (f" | artifact: {run['artifact_path']}" if run["artifact_path"] else ""))
            return 0 if run["status"] in ("DONE", "DEFERRED") else 1
    finally:
        store.close()


if __name__ == "__main__":
    sys.exit(main())
