"""Friday 15:30 weekly audit. Tier 0 computes every figure from the paper ledger and the predictions table; Tier 1 only adds a narrative.

Outputs (vault, 03_Weekly_Reviews/YYYY-Wxx/): WEEKLY_AUDIT_YYYY-Wxx.md (Vietnamese) and audit_YYYY-Wxx.json (the evidence weekend evolution uses).
The live-readiness scorecard is recomputed and embedded in every report.
"""
import datetime as dt
import json

from . import forecasts as fc
from . import live_readiness
from .weekly_pipeline import ERROR_VI, ensure_playbook, narrative, pct, vnd


def week_bounds(day):
    monday = day - dt.timedelta(days=day.weekday())
    return monday, monday + dt.timedelta(days=4)


def compute(ctx, day):
    """Exact weekly numbers. Returns a JSON-serialisable dict."""
    broker, md = ctx.broker, ctx.market
    monday, friday = week_bounds(day)
    end = min(day, friday)
    start_nav = int(ctx.cfg["paper"]["starting_nav"])
    history = broker.nav_history()
    before = [h for h in history if h["date"] < monday.isoformat()]
    week = [h for h in history if monday.isoformat() <= h["date"] <= end.isoformat()]
    base = before[-1]["nav"] if before else start_nav
    fills = [f for f in broker.get_trade_history(monday) if f.trade_date <= end.isoformat()]
    closed = [f.realized_pnl for f in fills if f.side == "SELL" and f.realized_pnl is not None]
    wins, losses = [x for x in closed if x > 0], [x for x in closed if x <= 0]
    positions = broker.get_positions()
    series = [base] + [h["nav"] for h in week]
    peak, weekly_dd = series[0], 0.0
    for v in series:
        peak = max(peak, v)
        weekly_dd = max(weekly_dd, 1 - v / peak)
    intraday, every_fill = [], broker.get_trade_history()       # worst case inside each session: end-of-day holdings valued at the session low (daily bars only)
    for h in week:
        held = {}
        for f in every_fill:
            if f.trade_date <= h["date"]:
                held[f.symbol] = held.get(f.symbol, 0) + (f.quantity if f.side == "BUY" else -f.quantity)
        gap = 0.0
        for sym, qty in held.items():
            bar = md.bar(sym, h["date"]) if qty > 0 else None
            if bar:
                gap += qty * (bar["close"] - bar["low"]) * 1000
        intraday.append(gap / h["nav"] if h["nav"] else 0.0)
    idx_start, idx_end = md.index_close((monday - dt.timedelta(days=1)).isoformat()), md.index_close(end.isoformat())
    idx_ret = idx_end[1] / idx_start[1] - 1 if idx_start[1] and idx_end[1] and idx_end[0] >= monday.isoformat() else None
    nav_ret = series[-1] / base - 1 if week else None
    gross = sum(f.gross for f in fills)
    costs = {"fees": sum(f.fee for f in fills), "tax": sum(f.tax for f in fills), "slippage": sum(f.slippage_cost for f in fills)}
    return {"week": ctx.vault.week_of(day), "from": monday.isoformat(), "to": end.isoformat(), "sessions": len(week), "nav_start": base, "nav_end": series[-1], "nav_return": nav_ret,
            "index_return": idx_ret, "alpha": nav_ret - idx_ret if nav_ret is not None and idx_ret is not None else None,
            "realized_pnl": sum(closed), "unrealized_pnl": sum(p.unrealized_pnl for p in positions), "closed_trades": len(closed), "win_rate": len(wins) / len(closed) if closed else None,
            "profit_factor": sum(wins) / -sum(losses) if losses and sum(losses) < 0 else None, "avg_win": sum(wins) / len(wins) if wins else None, "avg_loss": sum(losses) / len(losses) if losses else None,
            "max_weekly_drawdown": weekly_dd, "max_intraday_drawdown_est": max(intraday) if intraday else None, "costs": costs | {"total": sum(costs.values()), "drag_on_nav": sum(costs.values()) / base if base else None},
            "turnover": gross, "orders": len({f.order_id for f in fills}), "forecast": fc.metrics(broker.con, monday, end), "forecast_all_time": fc.metrics(broker.con),
            "positions": [{"symbol": p.symbol, "qty": p.total_qty, "avg_price": round(p.avg_price, 3), "unrealized_pnl": p.unrealized_pnl} for p in positions], "rule_violations": len(broker.violations())}


def reconcile(ctx, audit):
    """Independent cross-check of the ledger: cash movements and positions must add up to the recorded NAV. Returns a list of discrepancies."""
    broker, problems = ctx.broker, []
    fills = broker.get_trade_history()
    start = int(ctx.cfg["paper"]["starting_nav"])
    cash = start - sum(f.gross + f.fee for f in fills if f.side == "BUY") + sum(f.gross - f.fee - f.tax for f in fills if f.side == "SELL")
    acct = broker.get_account_summary()
    if cash != acct.cash_total:
        problems.append(f"cash from fills {cash} != ledger cash {acct.cash_total}")
    history = broker.nav_history()
    if history:
        last = history[-1]
        mv = 0
        for sym, qty in broker.con.execute("SELECT symbol, sum(remaining) FROM lots GROUP BY symbol HAVING sum(remaining) > 0"):
            mv += round(qty * (ctx.market.last_close(sym, last["date"])[1] or 0) * 1000)
        if last["nav"] != cash + mv:
            problems.append(f"NAV {last['nav']} != cash {cash} + holdings {mv}")
        realized = sum(f.realized_pnl or 0 for f in fills if f.side == "SELL")
        cost_open = round(sum(r[0] for r in broker.con.execute("SELECT remaining * price * 1000 + buy_fee * 1.0 * remaining / quantity FROM lots WHERE remaining > 0")))
        if abs((last["nav"] - start) - (realized + mv - cost_open)) > max(2, len(fills)):      # rounding of per-lot fee shares only
            problems.append(f"NAV change {last['nav'] - start} != realized {realized} + unrealized {mv - cost_open}")
    for sym, bought, sold, left in broker.con.execute("SELECT symbol, sum(CASE WHEN side='BUY' THEN quantity ELSE 0 END), sum(CASE WHEN side='SELL' THEN quantity ELSE 0 END), "
                                                      "(SELECT coalesce(sum(remaining), 0) FROM lots l WHERE l.symbol = f.symbol) FROM fills f GROUP BY symbol"):
        if bought - sold != left:
            problems.append(f"{sym}: bought {bought} - sold {sold} != held {left}")
    return problems


def render(ctx, a, card, problems, pb, note):
    f, c = a["forecast"], a["costs"]
    num = lambda v, fmt="{:.2f}": "chưa có" if v is None else fmt.format(v).replace(".", ",")
    L = [f"# Kiểm toán tuần {a['week']} ({a['from']} đến {a['to']})", "", f"Chế độ: PAPER_DEMO (giao dịch giấy). Playbook {pb['version']}. Lập lúc {ctx.now():%d/%m/%Y %H:%M}. Mọi con số do Tier 0 tính từ sổ lệnh giấy.", "",
         "## 1. Lãi lỗ", "", "| Chỉ tiêu | Giá trị |", "|---|---|",
         f"| NAV đầu tuần | {vnd(a['nav_start'])} |", f"| NAV cuối tuần | {vnd(a['nav_end'])} |", f"| Lợi nhuận tuần | {pct(a['nav_return'])} |", f"| VN-Index cùng kỳ | {pct(a['index_return'])} |",
         f"| Alpha so với VN-Index | {pct(a['alpha'])} |", f"| Lãi/lỗ đã chốt | {vnd(a['realized_pnl'])} |", f"| Lãi/lỗ tạm tính (vị thế mở) | {vnd(a['unrealized_pnl'])} |",
         f"| Số giao dịch đã đóng | {a['closed_trades']} |", f"| Tỷ lệ thắng | {pct(a['win_rate'], False)} |", f"| Profit factor | {num(a['profit_factor'])} |",
         f"| Lãi trung bình / lỗ trung bình | {vnd(a['avg_win']) if a['avg_win'] is not None else 'chưa có'} / {vnd(a['avg_loss']) if a['avg_loss'] is not None else 'chưa có'} |",
         f"| Sụt giảm lớn nhất trong tuần (theo NAV cuối ngày) | {pct(a['max_weekly_drawdown'], False)} |",
         f"| Sụt giảm trong phiên lớn nhất (ước tính từ giá thấp nhất ngày) | {pct(a['max_intraday_drawdown_est'], False)} |",
         f"| Phí / thuế / trượt giá | {vnd(c['fees'])} / {vnd(c['tax'])} / {vnd(c['slippage'])} |", f"| Tổng chi phí so với NAV | {pct(c['drag_on_nav'], False)} |", "",
         "## 2. Chất lượng dự báo", "", f"- Dự báo đến hạn trong tuần: {f['resolved']}, đúng {f['hits']} (tỷ lệ {pct(f['hit_rate'], False)}), Brier {num(f['brier'], '{:.3f}')} (0,25 tương đương tung đồng xu).",
         f"- Độ tin cậy trung bình đã nêu: {num(f['avg_confidence'])}; tỷ lệ giá kết thúc trong vùng mục tiêu: {pct(f['in_band_rate'], False)}.",
         f"- Lũy kế từ đầu: {a['forecast_all_time']['hits']}/{a['forecast_all_time']['resolved']} đúng, Brier {num(a['forecast_all_time']['brier'], '{:.3f}')}; còn {f['pending']} dự báo chưa đến hạn.", "",
         "Phân loại lỗi (quy tắc cố định, xem workflows/forecasts.py):", ""]
    L += [f"- {ERROR_VI[k]} (`{k}`): {n}" for k, n in f["errors"].items()]
    if f["resolved"] < 30:
        L += ["", f"Lưu ý: mới có {f['resolved']} dự báo đến hạn trong tuần. Mẫu này quá nhỏ để kết luận hệ thống dự báo tốt hay kém."]
    L += ["", "## 3. Đối soát sổ sách", "", "Tiền mặt, vị thế và NAV khớp với toàn bộ lệnh đã khớp." if not problems else "PHÁT HIỆN LỆCH SỔ:"] + [f"- {p}" for p in problems]
    L += [f"- Vi phạm luật thị trường ghi nhận: {a['rule_violations']}.", "", "## 4. Nhận định", "", note or "Không dùng mô hình ngôn ngữ ở lượt này (0 token); các mục trên là số liệu kiểm toán thuần túy.", ""]
    L += [f"## 5. {x[3:]}" if x.startswith("## ") else x for x in live_readiness.markdown(card)]
    return "\n".join(L) + "\n"


def run(ctx, slot):
    day = slot.date()
    ctx.market.set_asof(max(d for d in ctx.market.calendar() if d <= day.isoformat()))
    pb = ensure_playbook(ctx)
    audit = compute(ctx, day)
    problems = reconcile(ctx, audit)
    card = live_readiness.update(ctx, day)
    note = narrative(ctx, "Viết nhận định kiểm toán tuần: điều gì hiệu quả, điều gì chưa, cần theo dõi gì tuần tới.", {k: audit[k] for k in ("nav_return", "index_return", "alpha", "win_rate", "profit_factor", "max_weekly_drawdown", "forecast")})
    week = audit["week"]
    audit |= {"reconciliation": problems, "playbook_version": pb["version"], "ready_for_ssi": card["READY_FOR_SSI_INTEGRATION"]}
    ctx.vault.write_text(ctx.vault.weekly_path(day, f"audit_{week}.json"), json.dumps(audit, ensure_ascii=False, indent=1))
    rel = ctx.vault.weekly_path(day, f"WEEKLY_AUDIT_{week}.md")
    ctx.vault.write_text(rel, render(ctx, audit, card, problems, pb, note))
    ctx.sync.sync()
    f = audit["forecast"]
    ctx.notify("WARN" if problems else "INFO", f"Kiểm toán tuần {week}", f"NAV {pct(audit['nav_return'])}, VN-Index {pct(audit['index_return'])}, alpha {pct(audit['alpha'])}.\nDự báo: {f['hits']}/{f['resolved']} đúng"
               + (f", Brier {f['brier']:.3f}" if f["brier"] is not None else "") + f".\nSẵn sàng tích hợp SSI: {'CÓ' if card['READY_FOR_SSI_INTEGRATION'] else 'CHƯA'} (còn thiếu {len(card['missing'])} tiêu chí)."
               + ("\nCẢNH BÁO: sổ sách lệch, xem báo cáo." if problems else ""))
    if problems:
        raise RuntimeError("ledger reconciliation failed: " + "; ".join(problems))
    return {"week": week, "artifact": rel, "nav_return": audit["nav_return"], "alpha": audit["alpha"], "forecast": {k: f[k] for k in ("resolved", "hits", "brier")}, "ready": card["READY_FOR_SSI_INTEGRATION"],
            "summary": f"{week}: NAV {audit['nav_return'] if audit['nav_return'] is None else round(audit['nav_return'], 4)}, {f['hits']}/{f['resolved']} forecasts, ready={card['READY_FOR_SSI_INTEGRATION']}"}
