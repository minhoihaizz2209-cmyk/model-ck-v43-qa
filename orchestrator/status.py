"""Read-only status snapshot of the V5 system, shared by `scripts/control.py status` and the web terminal API. Real state only."""
import datetime as dt
import json
import os
from pathlib import Path

from trading import safety

from . import scheduler
from .circuit_breaker import CircuitBreaker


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
    """(state, detail) with state in RUNNING | PAUSED | STALE | OFFLINE, from the heartbeat row AND a live-process check."""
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
    state, detail = daemon_state(store, cfg, now)
    jobs = []
    for j in store.jobs():
        last = store.last_run(j["name"])
        nxt = scheduler.next_slot(j["schedule_spec"], now)
        note = ((last or {}).get("error_summary") or "").splitlines()
        jobs.append({"name": j["name"], "module": j["module"], "tier": j["tier"], "schedule": j["schedule_spec"], "enabled": bool(j["enabled"]), "next_slot": nxt.isoformat() if nxt else None,
                     "last_status": last["status"] if last else None, "last_slot": last["slot"] if last else None, "last_note": note[0][:140] if note else None})
    card = None
    try:
        card = json.loads(Path(cfg["resolved"]["scorecard"]).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    queue = dict(store.con.execute("SELECT status, count(*) FROM pending_sync_queue GROUP BY status").fetchall())
    return {"as_of": now.isoformat(), "trading_mode": safety.TRADING_MODE, "live_trading_enabled": safety.LIVE_TRADING_ENABLED, "daemon": {"state": state, "detail": detail}, "paused": bool(store.get("paused")),
            "jobs": jobs, "breakers": CircuitBreaker(store).all(), "tokens_today": {"tier1_used_est": store.tokens_used(now.date()), "tier1_daily_cap": cfg["llm"]["tier1_daily_token_budget"]},
            "sync_queue": queue, "last_handoff": store.get("last_handoff"),
            "readiness": None if card is None else {"READY_FOR_SSI_INTEGRATION": card["READY_FOR_SSI_INTEGRATION"], "generated_at": card["generated_at"], "missing": card["missing"]}}
