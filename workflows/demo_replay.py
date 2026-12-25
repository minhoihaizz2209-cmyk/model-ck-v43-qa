"""Demo replay: run ONE more simulated trading week on historical prices, in an isolated data directory (data/demo/).

  python -m workflows.demo_replay            # run the next week
  python -m workflows.demo_replay --status   # print progress and results so far

What is real: the daemon, preflight gates, worker processes, paper broker, VN market rules, forecast register, end-of-day reports and the
Friday audit, on historical prices replayed point-in-time (nothing after the simulated day is readable).
What is simulated, and labelled so everywhere: the clock, and the news (fixture stories whose titles start with "[Tin mô phỏng]").
No language model is called (0 tokens), no alert leaves the machine, no Drive is touched, and no order is routed anywhere.
Each run continues the same paper account into the following week, so the 30-day readiness scorecard fills up week by week.
"""
import datetime as dt
import importlib.util
import json
import os
import shutil
import sqlite3
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEEKS = 9                                   # the last nine full weeks of the price history are available to replay
SKIPPED_JOBS = ("weekend_evolution", "self_check", "drive_sync")      # slow or irrelevant for a preview; covered by scripts/e2e_week_simulation.py
BAD = ("FAILED", "TIMED_OUT", "ESCALATED")


def demo_dir():
    return Path(os.environ.get("AIQ_DEMO_DIR") or ROOT / "data" / "demo")


def research_db():
    return Path(os.environ.get("AIQ_DEMO_RESEARCH_DB") or ROOT / "data" / "research.db")


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    for _ in range(20):                      # on Windows a reader may hold the file for an instant
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.05)


def load_state():
    return read_json(demo_dir() / "state.json") or {"clock": None, "weeks": []}


def available_weeks():
    """Mondays of the last WEEKS weeks whose five weekdays are all in the price history."""
    db = research_db()
    if not db.exists():
        return []
    con = sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True)
    try:
        days = {r[0] for r in con.execute("SELECT DISTINCT date FROM prices WHERE date >= (SELECT date(max(date), '-120 day') FROM prices)")}
    finally:
        con.close()
    if not days:
        return []
    last = dt.date.fromisoformat(max(days))
    monday, out = last - dt.timedelta(days=last.weekday()), []
    while len(out) < WEEKS and monday > last - dt.timedelta(days=110):
        if all((monday + dt.timedelta(days=i)).isoformat() in days for i in range(5)):
            out.append(monday)
        monday -= dt.timedelta(days=7)
    return sorted(out)


def overview():
    """Everything the preview page shows about the demo account. Reads files only."""
    state, weeks = load_state(), available_weeks()
    done = {w["monday"] for w in state["weeks"]}
    todo = [m for m in weeks if m.isoformat() not in done]
    return {"weeks": state["weeks"], "progress": read_json(demo_dir() / "progress.json"), "next_week": todo[0].isoformat() if todo else None, "weeks_total": len(weeks), "weeks_done": len(weeks) - len(todo),
            "exhausted": bool(weeks) and not todo, "has_prices": bool(weeks), "simulated": ["clock", "news"], "llm_tokens": 0}


def reset():
    """Start over: the finished demo account is moved aside (never deleted) to data/demo_history/<timestamp>/."""
    d = demo_dir()
    if not d.exists():
        return None
    target = d.parent / "demo_history" / dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(d), str(target))
    return str(target)


def _fixtures():
    spec = importlib.util.spec_from_file_location("e2e_week_simulation", ROOT / "scripts" / "e2e_week_simulation.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _prepare(d, first_news_day, friday):
    import yaml
    for k in list(os.environ):
        if k.startswith(("AIQ_SCHEDULE_", "AIQ_NOW", "AIQ_MARKET", "TELEGRAM_", "DISCORD_", "DRIVE_", "LIVE_UNLOCK_", "SSI_")) or k in ("MAX_TIER1_TOKENS_PER_RUN", "TIER1_DAILY_TOKEN_BUDGET", "PAPER_STARTING_NAV"):
            del os.environ[k]
    cfg = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text(encoding="utf-8-sig"))
    cfg["jobs"] = [j for j in cfg["jobs"] if j["name"] not in SKIPPED_JOBS]
    cfg["market"]["mode"] = "replay"
    (d / "settings.yaml").write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")
    os.environ.update({"AIQ_DATA_DIR": str(d), "AIQ_SETTINGS": str(d / "settings.yaml"), "AIQ_RESEARCH_DB": str(research_db()), "AIQ_NO_DOTENV": "1", "AIQ_LLM_PROVIDER": "offline",
                       "AIQ_NEWS_OFFLINE_DIR": str(d / "news_fixture"), "PYTHONUTF8": "1"})
    _fixtures().write_news(d / "news_fixture", first_news_day, friday)


def _summary(cfg, store, monday, friday, since, state, seconds):
    from knowledge.drive_vault import Vault
    iso = monday.isocalendar()
    label = f"{iso[0]}-W{iso[1]:02d}"
    vault = Vault(cfg["resolved"]["vault_mirror"])
    files = vault.list(f"03_Weekly_Reviews/{label}")
    audit = next((json.loads(vault.read_text(f)) for f in files if f.endswith(f"audit_{label}.json")), {})
    card = read_json(cfg["resolved"]["scorecard"]) or {}
    con = sqlite3.connect(cfg["resolved"]["paper_db"])
    con.row_factory = sqlite3.Row
    try:
        days = [dict(r) for r in con.execute("SELECT date, nav, cash, market_value, benchmark, daily_return FROM nav_history WHERE date BETWEEN ? AND ? ORDER BY date", (monday.isoformat(), friday.isoformat()))]
        fills = con.execute("SELECT count(*) FROM fills WHERE substr(ts, 1, 10) BETWEEN ? AND ?", (monday.isoformat(), friday.isoformat())).fetchone()[0]
        predictions = con.execute("SELECT count(*) FROM predictions WHERE trade_date BETWEEN ? AND ?", (monday.isoformat(), friday.isoformat())).fetchone()[0]
    finally:
        con.close()
    runs = {}
    for r in store.runs(limit=5000, since=since):
        runs[r["status"]] = runs.get(r["status"], 0) + 1
    problems = [f"{r['name']} {r['slot']}: {r['status']} - {(r['error_summary'] or '').splitlines()[0][:160] if r['error_summary'] else ''}" for r in store.runs(limit=5000, since=since) if r["status"] in BAD]
    first_nav = state["weeks"][0]["nav_start"] if state["weeks"] else audit.get("nav_start")
    fc, fa = audit.get("forecast") or {}, audit.get("forecast_all_time") or {}
    return {"week": label, "monday": monday.isoformat(), "friday": friday.isoformat(), "nav_start": audit.get("nav_start"), "nav_end": audit.get("nav_end"), "nav_return": audit.get("nav_return"),
            "index_return": audit.get("index_return"), "alpha": audit.get("alpha"), "nav_since_start": (audit["nav_end"] / first_nav - 1) if audit.get("nav_end") and first_nav else None,
            "orders": audit.get("orders"), "fills": fills, "closed_trades": audit.get("closed_trades"), "realized_pnl": audit.get("realized_pnl"), "costs_total": (audit.get("costs") or {}).get("total"),
            "rule_violations": audit.get("rule_violations"), "forecasts_registered": predictions, "forecast": {k: fc.get(k) for k in ("resolved", "hits", "brier", "pending")},
            "forecast_all_time": {k: fa.get(k) for k in ("resolved", "hits", "brier")}, "playbook_version": audit.get("playbook_version"),
            "ready_for_ssi": bool(card.get("READY_FOR_SSI_INTEGRATION")), "readiness_missing": card.get("missing") or [], "sessions_observed": card.get("sessions_observed"),
            "days": days, "reports": sorted(Path(f).name for f in files if f.endswith(".md")), "runs": runs, "problems": problems, "audit_found": bool(audit),
            "seconds": round(seconds, 1), "finished_at": dt.datetime.now().isoformat(timespec="seconds")}


def run_week():
    """Advance the demo account by one week. Returns the progress record (state DONE, DONE_WITH_ERRORS, EXHAUSTED or FAILED)."""
    d = demo_dir()
    d.mkdir(parents=True, exist_ok=True)
    progress_file, t0 = d / "progress.json", time.monotonic()
    state, weeks = load_state(), available_weeks()
    done = {w["monday"] for w in state["weeks"]}
    todo = [m for m in weeks if m.isoformat() not in done]
    base = {"pid": os.getpid(), "started_at": dt.datetime.now().isoformat(timespec="seconds")}
    if not todo:
        rec = base | {"state": "EXHAUSTED" if weeks else "FAILED", "message": "Đã chạy hết các tuần có trong dữ liệu cũ." if weeks else f"Không có dữ liệu giá tại {research_db()}."}
        write_json(progress_file, rec)
        return rec
    monday = todo[0]
    friday = monday + dt.timedelta(days=4)
    base |= {"monday": monday.isoformat(), "friday": friday.isoformat()}

    def report(**kw):
        rec = base | {"updated_at": dt.datetime.now().isoformat(timespec="seconds"), "elapsed": round(time.monotonic() - t0, 1)} | kw
        write_json(progress_file, rec)
        return rec

    report(state="RUNNING", step=0, steps=0, message="Đang chuẩn bị môi trường demo")
    try:
        start = dt.datetime.fromisoformat(state["clock"]) if state.get("clock") else dt.datetime.combine(monday - dt.timedelta(days=1), dt.time(18, 0))
        until = dt.datetime.combine(friday, dt.time(21, 0))
        _prepare(d, start.date(), friday)
        from orchestrator import scheduler, settings
        from orchestrator.preflight import Preflight
        from orchestrator.state_store import StateStore
        from workflows.context import build_daemon
        cfg = settings.load()
        store = StateStore(cfg["resolved"]["state_db"])
        now = [start]
        daemon = build_daemon(cfg, clock=lambda: now[0], store=store, preflight=Preflight(store, cfg, {"network": lambda: True}), pin_clock=True)      # fixture news needs no network; every other gate is real
        daemon.tick()
        ticks = set()
        for j in store.jobs(enabled_only=True):
            ticks |= set(scheduler.slots_between(j["schedule_spec"], start, until))
        ticks = sorted(ticks)
        for i, t in enumerate(ticks, 1):
            now[0] = t
            report(state="RUNNING", step=i, steps=len(ticks), sim_time=t.isoformat(), message=f"Đồng hồ mô phỏng: {t:%d/%m/%Y %H:%M}")
            daemon.tick()
            if not daemon.drain(timeout=600):
                raise RuntimeError(f"workers still running 600 s after the {t} tick")
            for _ in range(4):               # deferred runs (for example a full worker pool) retry after their backoff
                due = [r["next_attempt_at"] for r in store.runs(status="DEFERRED", limit=200) if r["next_attempt_at"]]
                if not due:
                    break
                now[0] = max(now[0], dt.datetime.fromisoformat(min(due))) + dt.timedelta(seconds=1)
                daemon.tick()
                daemon.drain(timeout=600)
        now[0] = max(now[0], until)
        summary = _summary(cfg, store, monday, friday, start.isoformat(), state, time.monotonic() - t0)
        store.close()
        state["weeks"].append(summary)
        state["clock"] = until.isoformat()
        write_json(d / "state.json", state)
        ok = summary["audit_found"] and not summary["problems"]
        return report(state="DONE" if ok else "DONE_WITH_ERRORS", step=len(ticks), steps=len(ticks), sim_time=until.isoformat(), week=summary["week"],
                      message=f"Xong tuần {monday:%d/%m} - {friday:%d/%m/%Y}" + ("" if ok else f"; có {len(summary['problems'])} tác vụ lỗi, xem chi tiết bên dưới"))
    except Exception as e:
        return report(state="FAILED", message=f"Lượt demo dừng vì lỗi: {type(e).__name__}: {e}", trace=traceback.format_exc()[-1500:])


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    args = sys.argv[1:] if argv is None else argv
    if "--status" in args:
        print(json.dumps(overview(), ensure_ascii=False, indent=1))
        return 0
    rec = run_week()
    print(json.dumps({k: v for k, v in rec.items() if k != "trace"}, ensure_ascii=False))
    if rec.get("trace"):
        print(rec["trace"], file=sys.stderr)
    return 0 if rec["state"] in ("DONE", "EXHAUSTED") else 1


if __name__ == "__main__":
    sys.exit(main())
