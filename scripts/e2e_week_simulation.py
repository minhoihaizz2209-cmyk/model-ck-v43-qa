"""End-to-end simulation: one compressed trading week plus sleep/wake, audit, evolution and fault injection. Exit code 0 only if all 5 pass.

What is real: the daemon, preflight gates, breakers, worker subprocesses, the paper broker, the audit, the walk-forward gate and the test suite
all run exactly as in production, on REAL historical prices (data/research.db, week of 21-25 July 2025) replayed point-in-time.
What is simulated and labelled as such: the clock, the news (fixture RSS files, source OFFLINE_FIXTURE), the language model (offline, 0 tokens;
a mock provider only in the overload scenario) and the Drive folder (a local directory standing in for AI_Quant_Brain/).
Nothing touches the live data directory, no alert leaves the machine, and no order is ever routed anywhere.

  python scripts/e2e_week_simulation.py            # full run (promotion gate runs the whole pytest suite)
  python scripts/e2e_week_simulation.py --fast     # promotion gate runs only the trading/orchestrator safety tests
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

WEEK = ["2025-07-21", "2025-07-22", "2025-07-23", "2025-07-24", "2025-07-25"]
VI_MARKERS = ("Báo cáo cuối ngày", "Bản tin trước giờ giao dịch", "Kiểm toán tuần")
HEADINGS = ("## 1. Lý do kích hoạt & Mức độ khẩn cấp", "## 2. Trạng thái hệ thống hiện tại", "## 3. Phạm vi lỗi / Khối lượng dữ liệu cần xử lý", "## 4. Những gì Antigravity Pro đã thử & thất bại",
            "## 5. Lệnh tái hiện lỗi tối thiểu (Minimal Repro Command) & Tiêu chí nghiệm thu (Verification Command)", "## 6. Prompt sẵn dùng cho Anthropic")
NEWS = [  # fixture stories; every title says so
    ("vi mo", "[Tin mô phỏng] Ngân hàng trung ương giữ nguyên lãi suất điều hành", "Tin mô phỏng phục vụ kiểm thử hệ thống. Lãi suất điều hành được giữ nguyên, thanh khoản hệ thống ngân hàng ổn định, tỷ giá ít biến động."),
    ("thi truong", "[Tin mô phỏng] Cổ phiếu ngân hàng VCB và BID hút dòng tiền", "Tin mô phỏng phục vụ kiểm thử hệ thống. Nhóm ngân hàng dẫn dắt thị trường, VCB và BID tăng trong phiên sáng với thanh khoản cải thiện."),
    ("thi truong", "[Tin mô phỏng] HPG công bố kế hoạch mở rộng công suất thép", "Tin mô phỏng phục vụ kiểm thử hệ thống. Doanh nghiệp thép HPG dự kiến nâng công suất, nhu cầu xây dựng phục hồi hỗ trợ giá bán."),
    ("the gioi", "[Tin mô phỏng] Giá dầu thế giới giảm sau báo cáo tồn kho", "Tin mô phỏng phục vụ kiểm thử hệ thống. Giá dầu giảm do tồn kho tăng, rủi ro lạm phát toàn cầu hạ nhiệt."),
    ("thi truong", "[Tin mô phỏng] FPT ký hợp đồng chuyển đổi số mới", "Tin mô phỏng phục vụ kiểm thử hệ thống. FPT ghi nhận hợp đồng dịch vụ công nghệ mới, doanh thu nước ngoài tăng trưởng."),
    ("tin chung", "[Tin mô phỏng] Khai mạc hội chợ thương mại quốc tế", "Tin mô phỏng phục vụ kiểm thử hệ thống. Hội chợ quy tụ doanh nghiệp trong và ngoài nước, kéo dài một tuần."),
    ("vi mo", "[Tin mô phỏng] Xuất khẩu tháng tăng so với cùng kỳ", "Tin mô phỏng phục vụ kiểm thử hệ thống. Kim ngạch xuất khẩu tăng, cán cân thương mại thặng dư, hỗ trợ tỷ giá."),
    ("thi truong", "[Tin mô phỏng] Khối ngoại bán ròng cổ phiếu VNM", "Tin mô phỏng phục vụ kiểm thử hệ thống. Nhà đầu tư nước ngoài bán ròng VNM, áp lực giảm giá trong ngắn hạn, rủi ro tăng."),
]


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


class Failed(Exception):
    pass


def check(cond, message):
    if not cond:
        raise Failed(message)


def rss(items, when):
    stamp = when.strftime("%a, %d %b %Y %H:%M:%S +0700")
    body = "".join(f"<item><title>{t}</title><pubDate>{stamp}</pubDate><description>{s}</description></item>" for _, t, s in items)
    return f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>fixture</title>{body}</channel></rss>'


def write_news(folder, first, last):
    """Two fixture batches per day. Evening batches repeat one morning story (exact duplicate) so de-duplication has something to do."""
    folder.mkdir(parents=True, exist_ok=True)
    day, n = first, 0
    while day <= last:
        for hhmm, k in (("0645", 3), ("1930", 3)):
            when = dt.datetime.combine(day, dt.time(int(hhmm[:2]), int(hhmm[2:]))) - dt.timedelta(hours=1)
            picked = [NEWS[(n + i) % len(NEWS)] for i in range(k)]
            items = [(c, f"{t} (đợt {day:%d/%m} {hhmm[:2]}h)", f"{s} Bản tin đợt {day:%d/%m} lúc {hhmm[:2]} giờ, số {n + i}.") for i, (c, t, s) in enumerate(picked)]
            if hhmm == "1930":
                items.append(repeat)
            repeat = items[0]
            (folder / f"{day:%Y-%m-%d}_{hhmm}.xml").write_text(rss(items, when), encoding="utf-8")
            n += k
        day += dt.timedelta(days=1)


def git_exe():
    import shutil
    return shutil.which("git") or r"C:\Program Files\Git\cmd\git.exe"


def setup(work, fast):
    """Isolated environment: its own data dir, settings file, fixture news, stand-in Drive folder and scratch git repository."""
    import yaml
    for k in list(os.environ):
        if k.startswith(("AIQ_", "TELEGRAM_", "DISCORD_", "DRIVE_", "LIVE_UNLOCK_")) or k in ("MAX_TIER1_TOKENS_PER_RUN", "TIER1_DAILY_TOKEN_BUDGET", "PAPER_STARTING_NAV"):
            del os.environ[k]
    cfg = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text(encoding="utf-8-sig"))
    cfg["jobs"] = [j for j in cfg["jobs"] if j["name"] != "weekend_evolution"]          # driven directly in scenario 4 so two specific candidates can be submitted
    cfg["evolution"]["test_command"] = ["-m", "pytest", "-q", "-p", "no:cacheprovider", "tests/test_trading.py"]      # the daily self-check uses the fast safety subset here
    cfg["market"]["mode"] = "replay"
    (work / "settings.yaml").write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")
    (work / "drive_remote").mkdir()
    os.environ |= {"AIQ_DATA_DIR": str(work), "AIQ_SETTINGS": str(work / "settings.yaml"), "AIQ_RESEARCH_DB": str(ROOT / "data" / "research.db"), "AIQ_NO_DOTENV": "1", "AIQ_LLM_PROVIDER": "offline",
                   "AIQ_NEWS_OFFLINE_DIR": str(work / "news_fixture"), "DRIVE_SYNC_MODE": "local_folder", "DRIVE_LOCAL_FOLDER": str(work / "drive_remote"), "PYTHONUTF8": "1"}
    write_news(work / "news_fixture", dt.date(2025, 7, 20), dt.date(2025, 7, 29))
    repo = work / "scratch_repo"
    repo.mkdir()
    for args in (("init", "-q", "-b", "main"), ("-c", "user.name=sim", "-c", "user.email=sim@localhost", "commit", "-q", "--allow-empty", "-m", "scratch repository for the simulation")):
        subprocess.run([git_exe(), *args], cwd=repo, check=True, capture_output=True)
    return repo


def instants(store, after, until):
    from orchestrator import scheduler
    out = set()
    for j in store.jobs(enabled_only=True):
        out |= set(scheduler.slots_between(j["schedule_spec"], after, until))
    return sorted(out)


def advance(d, clock, until, hang):
    """Tick the daemon at every scheduled instant up to `until`, waiting for the isolated workers after each tick."""
    for t in instants(d.store, clock(), until):
        clock.t = t
        t0 = time.monotonic()
        d.tick()
        check(d.drain(timeout=900), f"workers still running 900 s after the {t} tick")
        hang["max_tick_s"] = max(hang["max_tick_s"], time.monotonic() - t0)
        for _ in range(4):                                                     # deferred runs (for example a full worker pool) retry after their backoff
            due = [r["next_attempt_at"] for r in d.store.runs(status="DEFERRED", limit=200) if r["next_attempt_at"]]
            if not due:
                break
            clock.t = max(clock(), dt.datetime.fromisoformat(min(due))) + dt.timedelta(seconds=1)
            d.tick()
            d.drain(timeout=900)
    clock.t = max(clock(), until)


def statuses(store, since=None):
    out = {}
    for r in store.runs(limit=5000, since=since):
        out.setdefault(r["name"], []).append(r["status"])
    return out


# ---------------------------------------------------------------- scenarios
def scenario_1(S):
    """Full compressed Monday-to-Friday trading and news-learning cycle."""
    d, clock, store, cfg, work = S["daemon"], S["clock"], S["store"], S["cfg"], S["work"]
    advance(d, clock, dt.datetime(2025, 7, 25, 21, 0), S["hang"])
    st = statuses(store)
    bad = {k: [s for s in v if s in ("FAILED", "TIMED_OUT", "ESCALATED", "RUNNING", "PENDING")] for k, v in st.items()}
    check(not any(bad.values()), f"runs that did not complete cleanly: { {k: v for k, v in bad.items() if v} }")
    expect = {"premarket": 5, "execute": 20, "market_data": 5, "eod": 5, "self_check": 5, "friday_audit": 1, "news_learn": 11, "drive_sync": 21}          # 5 days of slots plus the Sunday-evening news and sync before the week
    done = {k: v.count("DONE") for k, v in st.items()}
    check(done == expect, f"DONE runs {done} != expected {expect}")
    from knowledge.drive_vault import Vault
    vault = Vault(cfg["resolved"]["vault_mirror"])
    reports = vault.list("03_Weekly_Reviews/2025-W30")
    for day in WEEK:
        for name, marker in ((f"daily_{day}.md", VI_MARKERS[0]), (f"premarket_{day}.md", VI_MARKERS[1])):
            rel = f"03_Weekly_Reviews/2025-W30/{name}"
            check(rel in reports and marker in vault.read_text(rel) and "PAPER_DEMO" in vault.read_text(rel), f"missing or non-Vietnamese report {rel}")
    cards = vault.cards()
    check(len(cards) >= 10 and all(c["front"]["method"] == "extractive_offline" for c in cards), "knowledge cards missing or not labelled as offline extraction")
    check(all(set(c["front"]) >= {"id", "date", "source", "entities", "tickers", "sentiment", "confidence", "horizon", "expiry_date", "content_hash"} for c in cards), "card frontmatter incomplete")
    check(len(vault.list("00_Inbox_Raw_News/2025/07/21")) == 2, "raw news inbox is not organised by date")
    con = sqlite3.connect(cfg["resolved"]["paper_db"])
    late = con.execute("SELECT count(*) FROM predictions WHERE substr(created_at, 12, 5) >= '09:00' OR substr(created_at, 1, 10) != trade_date").fetchone()[0]
    n_pred, n_fill, n_viol = (con.execute(q).fetchone()[0] for q in ("SELECT count(*) FROM predictions", "SELECT count(*) FROM fills", "SELECT count(*) FROM rule_violations"))
    early_sell = con.execute("SELECT count(*) FROM fills f WHERE side='SELL' AND NOT EXISTS (SELECT 1 FROM lots l WHERE l.symbol=f.symbol AND l.settle_at <= f.ts)").fetchone()[0]
    con.close()
    check(n_pred > 0 and late == 0, f"{late} of {n_pred} forecasts were not registered before 09:00 of their trade date")
    check(n_fill > 0 and n_viol == 0 and early_sell == 0, f"fills {n_fill}, rule violations {n_viol}, sells before settlement {early_sell}")
    remote = [p for p in (work / "drive_remote").rglob("*") if p.is_file()]
    pending = store.con.execute("SELECT count(*) FROM pending_sync_queue WHERE status='PENDING'").fetchone()[0]
    check(len(remote) > 20 and pending == 0, f"Drive stand-in has {len(remote)} files, {pending} still pending")
    tokens = store.con.execute("SELECT coalesce(sum(prompt_tokens + completion_tokens), 0) FROM token_ledger").fetchone()[0]
    return {"runs_done": sum(done.values()), "by_job": done, "hangs": 0, "slowest_tick_seconds": round(S["hang"]["max_tick_s"], 1), "forecasts_registered": n_pred, "paper_fills": n_fill,
            "knowledge_cards": len(cards), "vietnamese_reports": len([r for r in reports if r.endswith(".md")]), "files_on_drive_standin": len(remote), "llm_tokens": tokens}


def scenario_3(S):
    """Friday audit: independent recomputation of P&L and forecast accuracy, and the readiness scorecard."""
    cfg = S["cfg"]
    from knowledge.drive_vault import Vault
    vault = Vault(cfg["resolved"]["vault_mirror"])
    audit = json.loads(vault.read_text("03_Weekly_Reviews/2025-W30/audit_2025-W30.json"))
    report = vault.read_text("03_Weekly_Reviews/2025-W30/WEEKLY_AUDIT_2025-W30.md")
    con, px = sqlite3.connect(cfg["resolved"]["paper_db"]), sqlite3.connect(f"{Path(cfg['resolved']['research_db']).as_uri()}?mode=ro", uri=True)
    close = lambda sym, day: px.execute("SELECT close FROM prices WHERE symbol=? AND date<=? ORDER BY date DESC LIMIT 1", (sym, day)).fetchone()[0]
    fills = con.execute("SELECT symbol, side, quantity, gross, fee, tax, realized_pnl FROM fills").fetchall()
    cash = 100_000_000 - sum(g + f for _, s, _, g, f, _, _ in fills if s == "BUY") + sum(g - f - t for _, s, _, g, f, t, _ in fills if s == "SELL")
    held = {}
    for sym, side, qty, *_ in fills:
        held[sym] = held.get(sym, 0) + (qty if side == "BUY" else -qty)
    nav = cash + sum(round(q * close(sym, "2025-07-25") * 1000) for sym, q in held.items() if q)
    check(nav == audit["nav_end"], f"independent NAV {nav} != audited NAV {audit['nav_end']}")
    check(audit["reconciliation"] == [] and audit["rule_violations"] == 0, f"ledger discrepancies: {audit['reconciliation']}")
    check(abs(audit["nav_return"] - (nav / 100_000_000 - 1)) < 1e-12, "weekly return does not match")
    check(audit["realized_pnl"] == sum(r or 0 for _, s, *_, r in fills if s == "SELL"), "realized P&L does not match the fills")
    idx = [r[0] for r in px.execute("SELECT close FROM market WHERE series='VNINDEX' AND date IN ('2025-07-18', '2025-07-25') ORDER BY date")]
    check(abs(audit["index_return"] - (idx[1] / idx[0] - 1)) < 1e-12 and abs(audit["alpha"] - (audit["nav_return"] - audit["index_return"])) < 1e-12, "benchmark return or alpha does not match")
    hits = n = 0
    sq = 0.0
    for sym, direction, conf, ref, due in con.execute("SELECT symbol, direction, confidence, ref_price, due_date FROM predictions WHERE resolved_at IS NOT NULL AND due_date BETWEEN '2025-07-21' AND '2025-07-25'"):
        out = close(sym, due)
        hit = int(out > ref if direction == "UP" else out < ref)
        hits, n, sq = hits + hit, n + 1, sq + (conf - hit) ** 2
    f = audit["forecast"]
    check(n > 0 and (f["resolved"], f["hits"]) == (n, hits) and abs(f["brier"] - sq / n) < 1e-12, f"forecast accuracy mismatch: audit {f['hits']}/{f['resolved']} Brier {f['brier']}, independent {hits}/{n} Brier {sq / n if n else None}")
    check(sum(f["errors"].values()) >= n - hits, "error breakdown does not cover every missed forecast")
    card = json.loads(Path(cfg["resolved"]["scorecard"]).read_text(encoding="utf-8"))
    check(card["generated_at"].startswith("2025-07-25") and card["READY_FOR_SSI_INTEGRATION"] is False and card["criteria"][0]["value"] == 5 and len(card["missing"]) >= 1, "scorecard was not updated by the audit")
    check("READY_FOR_SSI_INTEGRATION: false" in report and "Còn thiếu:" in report and VI_MARKERS[2] in report, "weekly report lacks the readiness verdict")
    con.close()
    px.close()
    S["audit"] = audit
    return {"nav_end": nav, "week_return": round(audit["nav_return"], 6), "vnindex_return": round(audit["index_return"], 6), "alpha": round(audit["alpha"], 6), "realized_pnl": audit["realized_pnl"],
            "closed_trades": audit["closed_trades"], "costs_total": audit["costs"]["total"], "forecasts_resolved": n, "forecast_hits": hits, "brier": round(sq / n, 4), "error_breakdown": f["errors"],
            "READY_FOR_SSI_INTEGRATION": card["READY_FOR_SSI_INTEGRATION"], "stable_days": card["criteria"][0]["value"], "missing_criteria": len(card["missing"])}


def scenario_2(S):
    """The laptop sleeps from Friday 21:00 to Sunday 08:00: three news windows are missed and exactly one catch-up run happens."""
    d, clock, store = S["daemon"], S["clock"], S["store"]
    from orchestrator import scheduler
    spec = store.job("news_learn")["schedule_spec"]
    asleep, wake = clock(), dt.datetime(2025, 7, 27, 8, 0)
    missed = scheduler.slots_between(spec, asleep, wake)
    check(len(missed) == 3, f"expected 3 missed news windows, the schedule gives {len(missed)}")
    before = len(store.runs(job="news_learn", limit=1000))
    clock.t = wake                                                             # no ticks while asleep
    d.tick()
    check(d.drain(timeout=900), "catch-up workers did not finish")
    d.tick()                                                                   # a second tick must not replay anything
    d.drain(timeout=900)
    runs = store.runs(job="news_learn", limit=1000)
    new = runs[:len(runs) - before]
    check(len(new) == 1, f"{len(new)} catch-up runs instead of exactly 1")
    check(new[0]["status"] == "DONE" and new[0]["slot"] == missed[-1].isoformat() and new[0]["coalesced_slots"] == 2, f"catch-up run is {new[0]['status']} for slot {new[0]['slot']} with {new[0]['coalesced_slots']} coalesced")
    sync = store.runs(job="drive_sync", limit=1)[0]
    check(sync["slot"] == "2025-07-27T07:30:00" and sync["coalesced_slots"] == 4 and sync["status"] == "DONE", "drive_sync did not coalesce its 5 missed windows into one run")
    return {"asleep_from": asleep.isoformat(), "woke_at": wake.isoformat(), "missed_news_windows": [m.isoformat() for m in missed], "catch_up_runs": 1, "ran_slot": new[0]["slot"], "skipped_slots": new[0]["coalesced_slots"],
            "drive_sync_missed": 5, "drive_sync_runs": 1}


def scenario_4(S, fast):
    """Weekend evolution: a leaky candidate is rejected with the live playbook untouched; a valid improved candidate is promoted."""
    cfg, clock, store, repo = S["cfg"], S["clock"], S["store"], S["repo"]
    from trading import strategy
    from workflows import weekend_evolution
    from workflows.context import Context
    clock.t = dt.datetime(2025, 7, 27, 10, 0)
    ctx = Context(cfg, store, clock)
    vault = ctx.vault
    champion, before = vault.playbook(), vault.hash(vault.PLAYBOOK)
    check(champion["version"] == "v1.0.0", f"unexpected starting playbook {champion['version']}")
    ran = []

    def tests():
        ran.append(1)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("AIQ_", "DRIVE_"))} | {"PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"}
        cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"] + (["tests/test_trading.py", "tests/test_orchestrator.py"] if fast else [])
        p = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, stdin=subprocess.DEVNULL)
        S["gate_tests"] = (p.stdout.strip().splitlines() or ["no output"])[-1]
        return p.returncode == 0, p.stdout[-3000:]

    leaky = json.loads(json.dumps(champion)) | {"version": "v1.1.0", "description": "Deliberately leaky candidate for the simulation: reads the bar of the session being traded"}
    leaky["signal"]["lag"] = 0
    a = weekend_evolution.run(ctx, clock(), candidate=leaky, reason="Ứng viên cố ý rò rỉ dữ liệu (mô phỏng)", test_runner=tests, git_root=repo, allow_lag_zero=True)
    check(a["promoted"] is False and any("Rò rỉ dữ liệu" in g for g in a["failed_gates"]), f"leaky candidate was not rejected for leakage: {a}")
    check(vault.hash(vault.PLAYBOOK) == before and vault.playbook()["version"] == "v1.0.0" and not ran, "rollback failed: the live playbook changed, or tests ran for a leaky candidate")
    derived, why = weekend_evolution.propose(S["audit"], champion)
    explicit = json.loads(json.dumps(champion)) | {"version": "v1.1.0", "description": "Stricter momentum floor"}
    explicit["signal"]["min_momentum"] = round(champion["signal"]["min_momentum"] + 0.02, 4)
    attempts = ([("derived from the Friday audit", derived, why)] if derived else []) + [("operator-supplied", explicit, "Ứng viên do người vận hành cung cấp: nâng ngưỡng động lượng tối thiểu")]
    b = source = None
    for source, cand, reason in attempts:
        clock.t += dt.timedelta(minutes=5)
        b = weekend_evolution.run(ctx, clock(), candidate=cand, reason=reason, test_runner=tests, git_root=repo)
        if b["promoted"]:
            break
        cand["version"] = "v1.1.0"
    check(b and b["promoted"], f"no valid candidate was promoted: {b}")
    now = vault.playbook()
    verdict = json.loads((Path(b["artifact"]) / "result.json").read_text(encoding="utf-8"))
    check(now["version"] == "v1.1.0" and vault.hash(vault.PLAYBOOK) != before, "promotion did not change the active playbook")
    check(verdict["tests"] == "pass" and verdict["leakage_violations"] == 0 and verdict["rule_violations"] == 0, "promoted candidate did not pass every gate")
    check(verdict["candidate"]["sharpe"] >= verdict["champion"]["sharpe"] and verdict["candidate"]["max_drawdown"] <= verdict["champion"]["max_drawdown"] + cfg["evolution"]["max_drawdown_slack"], "performance gate was not met")
    archived = [f for f in vault.list("_archive", "strategy_playbook.yaml", include_archive=True) if "version: v1.0.0" in vault.read_text(f)]
    check(archived, "the previous playbook was not archived")
    shown = subprocess.run([git_exe(), "show", "exp/week-2025-W30:strategy_playbook_candidate.yaml"], cwd=repo, capture_output=True, text=True, encoding="utf-8")
    head = subprocess.run([git_exe(), "rev-parse", "--abbrev-ref", "HEAD"], cwd=repo, capture_output=True, text=True).stdout.strip()
    check(shown.returncode == 0 and "version: v1.1.0" in shown.stdout and head == "main", "candidate was not recorded on the exp/ branch, or main was switched")
    lessons = vault.read_text(vault.LESSONS)
    check("bị loại" in lessons and "v1.0.0 -> v1.1.0" in lessons, "lessons_learned.md was not updated")
    ctx._rag and ctx._rag.close()
    c, k = verdict["champion"], verdict["candidate"]
    return {"leaky_candidate": {"rejected": True, "failed_gate": a["failed_gates"][0], "playbook_unchanged": True, "tests_run": False},
            "promoted_candidate": {"source": source, "change": now["description"], "version": "v1.0.0 -> v1.1.0", "oos_windows": verdict["windows"], "champion_sharpe": round(c["sharpe"], 3), "candidate_sharpe": round(k["sharpe"], 3),
                                   "champion_max_drawdown": round(c["max_drawdown"], 4), "candidate_max_drawdown": round(k["max_drawdown"], 4), "candidate_trades": k["trades"], "tests": S.get("gate_tests"),
                                   "branch": "exp/week-2025-W30", "previous_archived_at": archived[0]},
            "note": "Backtest on 3 historical windows only; the Sharpe difference is small and not statistically significant. This proves the gate works, not that the strategy is profitable."}


def scenario_5(S):
    """Fault injection: three consecutive errors, then a data overload. Only the affected module is isolated and the daemon keeps running."""
    d, clock, store, cfg, work = S["daemon"], S["clock"], S["store"], S["cfg"], S["work"]
    log = Path(cfg["resolved"]["notifications_log"])
    criticals = lambda: [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines() if '"CRITICAL_ESCALATE"' in x]
    n0 = len(criticals())
    store.register_jobs([{"name": "fault_probe", "module": "fault_injection", "schedule": "mon 09:10,09:20,09:30,09:40", "tier": "tier0_python", "timeout_sec": 60, "max_retries": 0,
                          "command": [sys.executable, "-c", "raise RuntimeError('injected fault for the e2e simulation')"]}])
    clock.t = dt.datetime(2025, 7, 27, 11, 0)
    d.tick()
    d.drain(timeout=900)
    since = clock().isoformat()
    advance(d, clock, dt.datetime(2025, 7, 28, 12, 30), S["hang"])
    probe = [r["status"] for r in store.runs(job="fault_probe", limit=10)][::-1]
    check(probe == ["FAILED", "FAILED", "ESCALATED", "DEFERRED"], f"fault_probe runs were {probe}")
    breakers = {b["module_name"]: b["state"] for b in d.breaker.all()}
    check(breakers.pop("fault_injection") == "OPEN" and set(breakers.values()) == {"CLOSED"}, f"breaker states: fault_injection plus {breakers}")
    handoff_a = (work / "HANDOFF.md").read_text(encoding="utf-8")
    check(all(h in handoff_a for h in HEADINGS) and "injected fault for the e2e simulation" in handoff_a and "fault_injection" in handoff_a, "HANDOFF.md for the 3-strike trip is incomplete")
    check(len(criticals()) == n0 + 1, "exactly one CRITICAL_ESCALATE alert was expected for the 3-strike trip")
    after_trip = statuses(store, since)
    check(after_trip.get("execute", []).count("DONE") == 2 and after_trip.get("premarket") == ["DONE"] and "DONE" in after_trip.get("drive_sync", []), f"healthy modules stopped after the trip: {after_trip}")
    # data overload: 150 fixture stories in one evening batch, with a model configured and a small per-run token cap
    flood = [("thi truong", f"[Tin mô phỏng] Sự kiện bất thường số {i} mã thử {hashlib.md5(str(i).encode()).hexdigest()[:6]}",
              "Tin mô phỏng phục vụ kiểm thử quá tải: biến động lãi suất và tỷ giá. " + " ".join(hashlib.md5(f"{i}-{j}".encode()).hexdigest()[:7] for j in range(45))) for i in range(150)]
    (work / "news_fixture" / "2025-07-28_1930.xml").write_text(rss(flood, dt.datetime(2025, 7, 28, 18, 30)), encoding="utf-8")
    advance(d, clock, dt.datetime(2025, 7, 28, 19, 0), S["hang"])                # the rest of Monday runs normally
    d.env |= {"AIQ_LLM_PROVIDER": "mock", "MAX_TIER1_TOKENS_PER_RUN": "4000"}      # a model is configured only for the overloaded evening batch
    advance(d, clock, dt.datetime(2025, 7, 28, 19, 45), S["hang"])
    d.env |= {"AIQ_LLM_PROVIDER": "offline", "MAX_TIER1_TOKENS_PER_RUN": "12000"}
    advance(d, clock, dt.datetime(2025, 7, 28, 21, 0), S["hang"])
    news = store.runs(job="news_learn", limit=1)[0]
    check(news["status"] == "ESCALATED" and "vượt trần Tier 1" in (news["error_summary"] or ""), f"overloaded news run was {news['status']}: {news['error_summary']}")
    breakers = {b["module_name"]: b["state"] for b in d.breaker.all()}
    check(breakers["knowledge"] == "OPEN" and breakers["trading"] == "CLOSED" and breakers["drive_sync"] == "CLOSED", f"breaker states after the overload: {breakers}")
    handoff_b = (work / "HANDOFF.md").read_text(encoding="utf-8")
    check(all(h in handoff_b for h in HEADINGS) and "150 bài mới" in handoff_b and "digest.md" in handoff_b, "HANDOFF.md for the overload is incomplete")
    from knowledge.drive_vault import Vault
    vault = Vault(cfg["resolved"]["vault_mirror"])
    esc = vault.list("04_Escalation_Handoffs")
    check(sum(1 for f in esc if "/HANDOFF_" in "/" + f) == 2 and any(f.endswith("digest.md") for f in esc) and any(f.endswith("clusters.json") for f in esc), f"escalation folder content: {esc}")
    check(len(criticals()) == n0 + 2, "a CRITICAL_ESCALATE alert was expected for the overload")
    tokens = store.con.execute("SELECT coalesce(sum(prompt_tokens + completion_tokens), 0) FROM token_ledger WHERE provider='mock'").fetchone()[0]
    check(tokens == 0, f"{tokens} tokens were spent on a batch that could not fit")
    late = statuses(store, dt.datetime(2025, 7, 28, 19, 30).isoformat())
    check("DONE" in late.get("drive_sync", []), "drive_sync did not run after the overload")
    d.breaker.reset("knowledge", clock(), by="operator (simulation)")          # the human resolves it; the next news run works again
    advance(d, clock, dt.datetime(2025, 7, 29, 7, 0), S["hang"])
    recovered = store.runs(job="news_learn", limit=1)[0]
    check(recovered["status"] == "DONE" and recovered["slot"] == "2025-07-29T06:45:00", f"news_learn did not recover after the breaker was reset: {recovered['status']}")
    check(store.heartbeat("daemon")["status"] == "OK", "daemon heartbeat is not OK")
    return {"three_strikes": {"runs": probe, "breaker": "fault_injection OPEN, all others CLOSED", "handoff_sections": 6, "critical_alerts": 1, "healthy_jobs_done_after_trip": sum(v.count("DONE") for v in after_trip.values())},
            "data_overload": {"articles": 150, "status": news["status"], "breaker": "knowledge OPEN, trading and drive_sync CLOSED", "tokens_spent": tokens, "context_pack": [f for f in esc if "pack_" in f][-2:], "critical_alerts": 1},
            "recovery": "knowledge breaker reset by operator; next news run DONE", "daemon_crashed": False}


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--fast", action="store_true", help="promotion gate runs only the trading and orchestrator tests")
    a = ap.parse_args(argv)
    work = Path(tempfile.mkdtemp(prefix="aiq_e2e_"))
    repo = setup(work, a.fast)
    from orchestrator import settings
    from orchestrator.preflight import Preflight
    from orchestrator.state_store import StateStore
    from workflows.context import build_daemon
    cfg = settings.load()
    store = StateStore(cfg["resolved"]["state_db"])
    clock = Clock(dt.datetime(2025, 7, 20, 18, 0))                             # Sunday evening before the simulated week
    pre = Preflight(store, cfg, {"network": lambda: True})                     # fixture news needs no network; every other gate is the real one
    daemon = build_daemon(cfg, clock=clock, store=store, preflight=pre, pin_clock=True)
    daemon.tick()
    S = {"cfg": cfg, "store": store, "clock": clock, "daemon": daemon, "work": work, "repo": repo, "hang": {"max_tick_s": 0.0}}
    plan = [("1", "Full Mon-Fri trading + news learning cycle, 0 hangs, Vietnamese reports", lambda: scenario_1(S)), ("3", "Friday audit reconciles P&L and forecast accuracy, updates the readiness scorecard", lambda: scenario_3(S)),
            ("2", "Sleep across 3 missed windows coalesces into 1 catch-up run", lambda: scenario_2(S)), ("4", "Weekend evolution rejects a leaky candidate and promotes a valid improved one", lambda: scenario_4(S, a.fast)),
            ("5", "Fault injection trips only the affected breaker, writes HANDOFF.md, sends CRITICAL_ESCALATE, daemon survives", lambda: scenario_5(S))]
    results, t_all = {}, time.monotonic()
    print(f"E2E simulation | data dir {work} | real prices {WEEK[0]}..{WEEK[-1]} replayed point-in-time | news, clock, LLM and Drive are simulated\n")
    for key, title, fn in plan:
        t0 = time.monotonic()
        try:
            results[key] = {"title": title, "passed": True, "details": fn()}
        except Exception as e:
            results[key] = {"title": title, "passed": False, "error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc() if not isinstance(e, Failed) else None}
        results[key]["seconds"] = round(time.monotonic() - t0, 1)
    for key in sorted(results):
        r = results[key]
        print(f"SCENARIO {key}: {'PASS' if r['passed'] else 'FAIL'} ({r['seconds']} s) - {r['title']}")
        print("   " + (json.dumps(r["details"], ensure_ascii=False) if r["passed"] else r["error"]))
        if r.get("trace"):
            print(r["trace"])
    passed = sum(r["passed"] for r in results.values())
    store.close()
    out = {"ran_at": dt.datetime.now().isoformat(timespec="seconds"), "data_dir": str(work), "gate_tests": "trading+orchestrator subset" if a.fast else "full pytest suite", "passed": passed, "total": len(plan), "scenarios": results}
    (ROOT / "logs").mkdir(exist_ok=True)
    (ROOT / "logs" / "e2e_last_run.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n{passed}/{len(plan)} scenarios passed in {time.monotonic() - t_all:.0f} s. Evidence: logs/e2e_last_run.json and {work}")
    return 0 if passed == len(plan) else 1


if __name__ == "__main__":
    sys.exit(main())
