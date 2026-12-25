"""30-day live-readiness scorecard -> data/live_readiness_scorecard.json.

Every criterion is computed from recorded state (job runs, breaker events, paper ledger, resolved forecasts). READY_FOR_SSI_INTEGRATION becomes
true only when ALL pass; even then live trading stays locked in code (trading/safety.py) until a human changes it and supplies both unlock keys.

  python -m workflows.live_readiness          # recompute and print
"""
import datetime as dt
import json
from pathlib import Path

from trading import safety
from trading import vn_market_rules as vn

from . import forecasts as fc

DAILY_JOBS = ("premarket", "eod")


def trading_days(ctx, first, last):
    cal, d, out = ctx.market.calendar(), first, []
    while d <= last:
        if vn.is_trading_day(d, ctx.holidays, cal):
            out.append(d)
        d += dt.timedelta(days=1)
    return out


def session_health(ctx, today):
    """Per trading day since the first pre-market run: were both daily jobs DONE, and did anything hang without recovering?"""
    con = ctx.store.con
    rows = con.execute("SELECT j.name, substr(r.slot, 1, 10) AS day, r.status FROM job_runs r JOIN jobs j USING (job_id) WHERE j.name IN ('premarket', 'eod', 'execute') ORDER BY r.run_id").fetchall()
    by_day = {}
    for name, day, status in rows:
        by_day.setdefault(day, {}).setdefault(name, []).append(status)
    if not by_day:
        return []
    out = []
    for d in trading_days(ctx, dt.date.fromisoformat(min(by_day)), today):
        runs = by_day.get(d.isoformat(), {})
        done = all("DONE" in runs.get(j, []) for j in DAILY_JOBS)
        hung = [j for j, statuses in runs.items() if "TIMED_OUT" in statuses and "DONE" not in statuses]
        out.append({"date": d.isoformat(), "stable": done and not hung, "missing": [j for j in DAILY_JOBS if "DONE" not in runs.get(j, [])], "unrecovered_hangs": hung})
    return out


def compute(ctx, today=None):
    now = ctx.now()
    today = today or now.date()
    r, broker = ctx.cfg["readiness"], ctx.broker
    health = session_health(ctx, today)
    if health and not health[-1]["stable"] and health[-1]["date"] == today.isoformat() and now.time() < dt.time(15, 30):
        health = health[:-1]                                   # today's session is still in progress: judge completed days only
    streak = 0
    for h in reversed(health):
        if not h["stable"]:
            break
        streak += 1
    window = health[-r["min_stable_days"]:]
    hangs = sum(len(h["unrecovered_hangs"]) for h in window)
    since = now - dt.timedelta(days=r["breaker_lookback_days"])
    trips = [dict(x) for x in ctx.store.con.execute("SELECT module_name, at FROM circuit_events WHERE event='OPEN' AND at>=? ORDER BY at", (since.isoformat(),))]
    closed = [f.realized_pnl for f in broker.get_trade_history() if f.side == "SELL" and f.realized_pnl is not None]
    expectancy = sum(closed) / len(closed) if closed else None
    m = fc.metrics(broker.con)
    criteria = [
        {"key": "stable_trading_days", "label": f"Ít nhất {r['min_stable_days']} ngày giao dịch liên tiếp chạy đủ bản tin sáng và báo cáo cuối ngày", "value": streak, "required": f">= {r['min_stable_days']}", "passed": streak >= r["min_stable_days"]},
        {"key": "no_unrecovered_hangs", "label": "Không có tác vụ treo không tự phục hồi trong cửa sổ đánh giá", "value": hangs, "required": "0", "passed": bool(window) and hangs == 0},
        {"key": "no_breaker_trips", "label": f"Không có bộ ngắt mạch nào mở trong {r['breaker_lookback_days']} ngày", "value": len(trips), "required": "0", "passed": bool(health) and not trips},
        {"key": "positive_expectancy", "label": f"Kỳ vọng lãi mỗi giao dịch giấy đã đóng (sau phí, thuế, trượt giá) dương, tối thiểu {r['min_closed_trades']} giao dịch",
         "value": None if expectancy is None else round(expectancy), "required": f"> 0 với >= {r['min_closed_trades']} giao dịch (hiện có {len(closed)})", "passed": expectancy is not None and expectancy > 0 and len(closed) >= r["min_closed_trades"]},
        {"key": "brier_score", "label": f"Brier của dự báo dưới {r['max_brier']}, tối thiểu {r['min_resolved_forecasts']} dự báo đã đến hạn",
         "value": None if m["brier"] is None else round(m["brier"], 4), "required": f"< {r['max_brier']} với >= {r['min_resolved_forecasts']} dự báo (hiện có {m['resolved']})",
         "passed": m["brier"] is not None and m["brier"] < r["max_brier"] and m["resolved"] >= r["min_resolved_forecasts"]},
    ]
    ready = all(c["passed"] for c in criteria)
    return {"generated_at": now.isoformat(), "READY_FOR_SSI_INTEGRATION": ready, "missing": [f"{c['label']}: hiện {c['value'] if c['value'] is not None else 'chưa có dữ liệu'}, cần {c['required']}" for c in criteria if not c["passed"]],
            "criteria": criteria, "trading_mode": safety.TRADING_MODE, "live_trading_enabled": safety.LIVE_TRADING_ENABLED, "sessions_observed": len(health),
            "first_session": health[0]["date"] if health else None, "breaker_trips": trips, "forecasts": {k: m[k] for k in ("resolved", "hits", "hit_rate", "brier")}, "closed_trades": len(closed),
            "note": "READY chỉ là điều kiện cần. Giao dịch thật vẫn bị khóa trong mã (trading/safety.py) cho tới khi có người sửa mã, cấp hai khóa mở và hiện thực phần truyền lệnh SSI."}


def update(ctx, today=None):
    card = compute(ctx, today)
    path = Path(ctx.cfg["resolved"]["scorecard"])
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(card, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)
    return card


def markdown(card):
    L = ["## Mức sẵn sàng tích hợp SSI (bảng điểm 30 ngày)", "", f"**READY_FOR_SSI_INTEGRATION: {'true' if card['READY_FOR_SSI_INTEGRATION'] else 'false'}**", "", "| Tiêu chí | Hiện tại | Yêu cầu | Đạt |", "|---|---|---|---|"]
    L += [f"| {c['label']} | {c['value'] if c['value'] is not None else 'chưa có'} | {c['required']} | {'Đạt' if c['passed'] else 'Chưa'} |" for c in card["criteria"]]
    if card["missing"]:
        L += ["", "Còn thiếu:"] + [f"- {m}" for m in card["missing"]]
    return L + ["", card["note"]]


def main():
    import sys

    from .context import Context
    sys.stdout.reconfigure(encoding="utf-8")
    ctx = Context()
    try:
        print(json.dumps(update(ctx), ensure_ascii=False, indent=1))
    finally:
        ctx.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
