"""Monday-to-Friday trading-day jobs: pre-market brief and forecasts (08:15), paper execution windows (09:00 to 14:30), end-of-day review (15:15).

Tier 0 does every number. Tier 1 is called only for a short narrative and for thesis confirmation when a buy candidate actually triggers;
without a model the jobs still complete and say so in the report. With no fresh market data the jobs DEFER: a quote is never invented.
"""
import datetime as dt
import json

from knowledge import llm as llm_mod
from orchestrator.outcomes import Deferred
from trading import vn_market_rules as vn
from trading.broker_base import OrderRequest
from trading.strategy import Signals, default_playbook, plan_buys, plan_sells

from . import forecasts as fc

DIRECTION = {"UP": "TĂNG", "DOWN": "GIẢM"}
ERROR_VI = {"macro_miss": "trượt vĩ mô", "news_lag": "tin đến sau", "technical_false_signal": "tín hiệu kỹ thuật giả", "sizing_error": "sai khối lượng/điểm dừng", "regime_mismatch": "lệch pha thị trường"}


def vnd(x):
    return f"{x:,.0f}".replace(",", ".") + " đ"


def pct(x, signed=True):
    return "chưa có" if x is None else (f"{x:+.2%}" if signed else f"{x:.2%}").replace(".", ",")


def is_session(ctx, day):
    return vn.is_trading_day(day, ctx.holidays, ctx.market.calendar())


def prev_session(ctx, day):
    return vn.prev_trading_day(day, ctx.holidays, ctx.market.calendar()).isoformat()


def require_bars(ctx, date, purpose):
    """Fresh data or DEFER. The paper system never trades or reports on prices it does not have."""
    cal = ctx.market.calendar()
    if str(date) not in cal:
        raise Deferred(f"no market data for {date} ({purpose}); latest bar in the database is {max(cal) if cal else 'none'}. Configure a daily price source (see .env.example) or import prices")


def ensure_playbook(ctx):
    pb = ctx.vault.playbook()
    if pb is None:
        pb = default_playbook()
        ctx.vault.save_playbook(pb)
    return pb


def narrative(ctx, instruction, facts):
    """Optional Tier-1 paragraph over pre-computed facts. Returns None when no model is available or the budget is spent."""
    if not ctx.llm.available:
        return None
    try:
        return ctx.llm.complete(f"{instruction}\nChỉ dùng các số liệu dưới đây, không thêm số liệu khác, không khuyến nghị mua bán. Viết tiếng Việt, tối đa 6 câu.\n\n{json.dumps(facts, ensure_ascii=False)}").strip()
    except (llm_mod.LLMUnavailable, llm_mod.TokenBudgetExceeded):
        return None


def regime(ctx, upto):
    h = ctx.market.index_history(upto, 50)
    if len(h) < 50:
        return None
    ma = sum(x[1] for x in h) / 50
    return {"index": h[-1][1], "ma50": ma, "above": h[-1][1] > ma, "date": h[-1][0], "change_5d": h[-1][1] / h[-6][1] - 1}


# ---------- 08:15 ----------
def premarket(ctx, slot):
    day = slot.date()
    if not is_session(ctx, day):
        return {"summary": f"{day} is not a trading day", "skipped": True}
    prev = prev_session(ctx, day)
    require_bars(ctx, prev, "pre-market brief")
    md = ctx.market
    md.set_asof(prev)
    pb = ensure_playbook(ctx)
    sig = Signals(md, pb)
    scan = sig.scan(day)
    forecasts = sig.forecasts(day, scan)
    try:
        registered = fc.register(ctx.broker.con, ctx.now(), day, forecasts, pb["version"])
    except fc.LateForecast as e:
        raise Deferred(str(e)) from None
    positions, acct = ctx.broker.get_positions(), ctx.broker.get_account_summary()
    candidates = sig.candidates(day, {p.symbol for p in positions}, scan)[:5]
    reg = regime(ctx, prev)
    focus = [f["symbol"] for f in forecasts[:5]] + [p.symbol for p in positions]
    context = ctx.rag.context_for("thị trường chứng khoán vĩ mô lãi suất tỷ giá " + " ".join(focus), focus or None, 4, day.isoformat())
    L = [f"# Bản tin trước giờ giao dịch {day:%d/%m/%Y}", "", f"Lập lúc {ctx.now():%H:%M} (trước 09:00). Dữ liệu giá đến hết phiên {prev}. Playbook {pb['version']}. Chế độ: PAPER_DEMO (giao dịch giấy).", "",
         "## Bối cảnh thị trường", ""]
    L += [f"- VN-Index {reg['index']:,.2f} ({'trên' if reg['above'] else 'dưới'} MA50 {reg['ma50']:,.2f}); 5 phiên gần nhất {pct(reg['change_5d'])}." if reg else "- Chưa đủ dữ liệu VN-Index để xác định xu hướng."]
    L += [f"- Tài khoản giấy: NAV {vnd(acct.nav)}, tiền mặt {vnd(acct.cash_total)}, {len(positions)} vị thế.", "", "## Dự báo đã đăng ký (không sửa được sau 09:00)", ""]
    if forecasts:
        L += ["| Mã | Hướng | Vùng mục tiêu | Độ tin cậy | Mức vô hiệu | Kỳ hạn |", "|---|---|---|---|---|---|"]
        L += [f"| {f['symbol']} | {DIRECTION[f['direction']]} | {f['target_low']:g} - {f['target_high']:g} | {f['confidence']:.2f} | {f['invalidation_level']:g} | {f['horizon_sessions']} phiên |" for f in forecasts]
    else:
        L += ["Không có mã nào đủ độ lệch để đưa ra dự báo có hướng hôm nay."]
    L += ["", "## Ứng viên mua theo luật Tier 0", ""]
    L += [f"- {c['symbol']}: đóng cửa {c['close']:g}, động lượng {pct(c['momentum'])}, RSI {c['rsi']:.0f}" for c in candidates] or ["Không có ứng viên đạt điều kiện."]
    if positions:
        L += ["", "## Vị thế đang giữ", ""] + [f"- {p.symbol}: {p.total_qty:,} cp (bán được {p.sellable_qty:,}), giá vốn {p.avg_price:.2f}, lãi/lỗ tạm tính {vnd(p.unrealized_pnl)}" for p in positions]
    note = narrative(ctx, "Viết nhận định ngắn trước giờ giao dịch cho nhà đầu tư cá nhân.", {"regime": reg, "forecasts": forecasts[:6], "candidates": [c["symbol"] for c in candidates], "knowledge": context[:1500]})
    L += ["", "## Nhận định", "", note or "Không dùng mô hình ngôn ngữ ở lượt này (0 token); phần trên là số liệu tính bằng luật."]
    if context:
        L += ["", "## Tri thức liên quan (từ kho thẻ)", "", context]
    rel = ctx.vault.weekly_path(day, f"premarket_{day}.md")
    ctx.vault.write_text(rel, "\n".join(L) + "\n")
    ctx.notify("INFO", f"Bản tin trước giờ {day:%d/%m}", f"{registered} dự báo đã đăng ký, {len(candidates)} ứng viên mua. " + (f"VN-Index {'trên' if reg['above'] else 'dưới'} MA50." if reg else ""))
    return {"forecasts": registered, "candidates": [c["symbol"] for c in candidates], "artifact": rel, "summary": f"{registered} forecasts registered, {len(candidates)} candidates"}


# ---------- 09:00 to 14:30 ----------
def confirm_thesis(ctx, buys, day):
    """Tier-1 veto on triggered candidates only. Returns ({symbol: reason} vetoes, note). No model or a failed call means no veto."""
    if not buys or not ctx.llm.available:
        return {}, "Tier 1 không được gọi" + (" (không có ứng viên)" if not buys else " (chế độ không dùng mô hình)")
    symbols = [b[0]["symbol"] for b in buys]
    context = ctx.rag.context_for(" ".join(symbols) + " rủi ro tin xấu", symbols, 5, day.isoformat())
    prompt = ("Bạn kiểm tra luận điểm mua cho giao dịch GIẤY. Với mỗi mã, chỉ phủ quyết khi tri thức dưới đây nêu rủi ro cụ thể và gần đây. Trả về DUY NHẤT JSON dạng "
              '{"decisions": [{"symbol": "XXX", "confirm": true, "reason": "..."}]}.\n' + f"Mã: {json.dumps([{k: b[0][k] for k in ('symbol', 'close', 'momentum', 'rsi')} for b in buys])}\nTri thức:\n{context or '(không có thẻ liên quan)'}")
    try:
        reply = ctx.llm.json(prompt)
        vetoes = {d["symbol"]: str(d.get("reason", ""))[:200] for d in reply.get("decisions", []) if d.get("symbol") in symbols and d.get("confirm") is False}
        return vetoes, f"Tier 1 đã xác nhận {len(symbols) - len(vetoes)}/{len(symbols)} mã"
    except (llm_mod.LLMUnavailable, llm_mod.TokenBudgetExceeded, AttributeError, TypeError) as e:
        return {}, f"Tier 1 không trả lời được ({type(e).__name__}); giữ quyết định của luật Tier 0"


def execute(ctx, slot):
    day, now = slot.date(), ctx.now()
    if not is_session(ctx, day):
        return {"summary": f"{day} is not a trading day", "skipped": True}
    prev = prev_session(ctx, day)
    require_bars(ctx, prev, "order placement")
    ctx.market.set_asof(prev)
    pb, broker, phase = ensure_playbook(ctx), ctx.broker, vn.phase(now.time())
    sig = Signals(ctx.market, pb)
    today = [o for o in broker.orders_on(day) if o["status"] != "REJECTED"]
    placed, rejected, note = [], [], None
    if phase in ("ATO", "CONTINUOUS"):
        bought = {o["symbol"] for o in today if o["side"] == "BUY"}
        room = pb["entry"]["max_new_positions_per_day"] - len(bought)
        buys = plan_buys(sig, broker, day, ctx.cfg["paper"], skip=bought)[:max(0, room)]
        vetoes, note = confirm_thesis(ctx, buys, day)
        for ind, qty, limit in buys:
            if ind["symbol"] in vetoes:
                rejected.append({"symbol": ind["symbol"], "side": "BUY", "reason": "Tier 1 phủ quyết: " + vetoes[ind["symbol"]]})
                continue
            r = broker.place_order(OrderRequest(ind["symbol"], "BUY", qty, "LO", limit, f"signal:{day}"))
            (placed if r.status == "NEW" else rejected).append({"symbol": ind["symbol"], "side": "BUY", "qty": r.quantity, "price": r.price, "order_id": r.order_id, "reason": r.reason})
    elif phase == "ATC":
        sold = {o["symbol"] for o in today if o["side"] == "SELL"}
        for p, reason in plan_sells(sig, broker, day, skip=sold):
            r = broker.place_order(OrderRequest(p.symbol, "SELL", p.sellable_qty, "ATC", None, reason))
            (placed if r.status == "NEW" else rejected).append({"symbol": p.symbol, "side": "SELL", "qty": r.quantity, "price": None, "order_id": r.order_id, "reason": reason if r.status == "NEW" else r.reason})
    if placed or rejected:
        side = {"BUY": "MUA", "SELL": "BÁN"}
        body = [f"{side[o['side']]} {o['symbol']} {o['qty']:,} cp" + (f" giá {o['price']:g}" if o["price"] else " (ATC)") for o in placed] + [f"Không đặt {o['symbol']}: {o['reason']}" for o in rejected]
        ctx.notify("INFO", f"Lệnh giấy phiên {day:%d/%m} lúc {now:%H:%M}", "\n".join(body + ([note] if note else [])))
    return {"phase": phase, "placed": placed, "rejected": rejected, "thesis": note, "summary": f"{phase}: {len(placed)} paper orders placed, {len(rejected)} not placed"}


# ---------- 15:05 ----------
def market_data(ctx, slot):
    """Make today's daily bars available. With no live source configured this job only confirms whether the database already has them."""
    day = slot.date()
    if not is_session(ctx, day):
        return {"summary": f"{day} is not a trading day", "skipped": True}
    if day.isoformat() in ctx.market.calendar():
        return {"summary": f"bars for {day} already present"}
    source = ctx.cfg["market"]["live_source"]
    if source != "ssi":
        raise Deferred(f"no bars for {day} and no live market data source configured (market.live_source={source})")
    from . import market_feed
    return market_feed.pull_ssi(ctx, day)


# ---------- 15:15 ----------
def eod(ctx, slot):
    day, now = slot.date(), ctx.now()
    if not is_session(ctx, day):
        return {"summary": f"{day} is not a trading day", "skipped": True}
    require_bars(ctx, day, "end-of-day valuation")
    md, broker = ctx.market, ctx.broker
    md.set_asof(day.isoformat())
    pb = ensure_playbook(ctx)
    fills = broker.match_session(day)
    mtm = broker.mark_to_market(day)
    history = broker.nav_history()
    start_nav = int(ctx.cfg["paper"]["starting_nav"])
    losing = {f.symbol for f in fills if f.side == "SELL" and (f.realized_pnl or 0) < 0}
    resolved = fc.resolve(broker.con, md, day.isoformat(), now, ctx.vault.cards("tickers"), losing)
    week_start = day - dt.timedelta(days=day.weekday())
    week, total = fc.metrics(broker.con, week_start, day), fc.metrics(broker.con)
    idx_now, idx_prev = md.index_close(day.isoformat()), md.index_close(prev_session(ctx, day))
    idx_ret = idx_now[1] / idx_prev[1] - 1 if idx_now[0] == day.isoformat() and idx_prev[1] else None
    orders = broker.orders_on(day)
    positions, acct = broker.get_positions(), broker.get_account_summary()
    L = [f"# Báo cáo cuối ngày {day:%d/%m/%Y}", "", f"Chế độ: PAPER_DEMO (giao dịch giấy, không có lệnh thật). Playbook {pb['version']}. Lập lúc {now:%H:%M}.", "", "## Kết quả trong ngày", "",
         f"- NAV: {vnd(mtm['nav'])} ({pct(mtm['daily_return'])} so với phiên trước); từ đầu: {pct(mtm['nav'] / start_nav - 1)}.",
         f"- VN-Index: {pct(idx_ret)}" + (f"; chênh lệch so với chỉ số: {pct(mtm['daily_return'] - idx_ret)}." if idx_ret is not None and mtm["daily_return"] is not None else "."),
         f"- Tiền mặt {vnd(acct.cash_total)} (chờ về T+2: {vnd(acct.cash_pending)}); giá trị cổ phiếu {vnd(acct.market_value)}.", "", "## Lệnh và khớp lệnh", ""]
    if orders:
        L += ["| Lệnh | Mã | Chiều | Loại | KL đặt | KL khớp | Giá khớp | Trạng thái | Ghi chú |", "|---|---|---|---|---|---|---|---|---|"]
        L += [f"| {o['order_id']} | {o['symbol']} | {'Mua' if o['side'] == 'BUY' else 'Bán'} | {o['order_type']} | {o['quantity']:,} | {o['filled_qty']:,} | {o['avg_price'] or ''} | {o['status']} | {o['reason'] or o['tag'] or ''} |" for o in orders]
        L += ["", f"Phí {vnd(sum(f.fee for f in fills))}, thuế bán {vnd(sum(f.tax for f in fills))}, trượt giá ước tính {vnd(sum(f.slippage_cost for f in fills))}; lãi/lỗ đã chốt trong ngày {vnd(sum(f.realized_pnl or 0 for f in fills))}."]
    else:
        L += ["Không có lệnh nào trong ngày."]
    L += ["", "## Danh mục", ""]
    if positions:
        L += ["| Mã | Tổng | Bán được | Chờ về (T+2,5) | Giá vốn | Giá đóng cửa | Lãi/lỗ tạm tính |", "|---|---|---|---|---|---|---|"]
        L += [f"| {p.symbol} | {p.total_qty:,} | {p.sellable_qty:,} | {p.pending_settlement:,} | {p.avg_price:.2f} | {p.market_price or ''} | {vnd(p.unrealized_pnl)} |" for p in positions]
    else:
        L += ["Không có vị thế."]
    L += ["", "## Độ chính xác dự báo", ""]
    if resolved:
        L += ["| Mã | Hướng | Độ tin cậy | Giá tham chiếu | Giá kết quả | Kết quả | Phân loại lỗi |", "|---|---|---|---|---|---|---|"]
        L += [f"| {r['symbol']} | {DIRECTION[r['direction']]} | {r['confidence']:.2f} | {r['ref_price']:g} | {r['outcome_price']:g} | {'Đúng' if r['hit'] else 'Sai'} | {ERROR_VI.get(r['error_class'], '')} |" for r in resolved]
        L += [""]
    L += [f"- Đến hạn hôm nay: {len(resolved)} dự báo, đúng {sum(r['hit'] for r in resolved)}.",
          f"- Tuần này: {week['hits']}/{week['resolved']} đúng" + (f", Brier {week['brier']:.3f}" if week["resolved"] else "") + f". Lũy kế: {total['hits']}/{total['resolved']}" + (f" ({pct(total['hit_rate'], False)}), Brier {total['brier']:.3f}" if total["resolved"] else "") + f"; còn {total['pending']} dự báo chưa đến hạn.",
          "- Mẫu còn nhỏ: các tỷ lệ trên chưa đủ để kết luận về năng lực dự báo." if total["resolved"] < 100 else ""]
    misses = [r for r in resolved if not r["hit"]]
    if misses:
        kinds = {k: sum(1 for r in misses if r["error_class"] == k) for k in fc.ERROR_CLASSES}
        ctx.vault.add_lesson(f"{day}: {len(misses)}/{len(resolved)} dự báo sai (" + ", ".join(f"{ERROR_VI[k]} {n}" for k, n in kinds.items() if n) + f"); mã: {', '.join(r['symbol'] for r in misses)}; playbook {pb['version']}", now)
    note = narrative(ctx, "Viết nhận xét cuối ngày về kết quả giao dịch giấy và dự báo.", {"nav_return": mtm["daily_return"], "index_return": idx_ret, "fills": len(fills), "resolved": len(resolved),
                                                                                           "hits": sum(r["hit"] for r in resolved), "errors": [r["error_class"] for r in misses]})
    L += ["", "## Nhận xét", "", note or "Không dùng mô hình ngôn ngữ ở lượt này (0 token)."]
    rel = ctx.vault.weekly_path(day, f"daily_{day}.md")
    ctx.vault.write_text(rel, "\n".join(x for x in L if x is not None) + "\n")
    ctx.rag.index_vault(ctx.vault)
    sync = ctx.sync.sync()
    ctx.notify("INFO", f"Báo cáo cuối ngày {day:%d/%m}", f"NAV {vnd(mtm['nav'])} ({pct(mtm['daily_return'])}), VN-Index {pct(idx_ret)}. Khớp {len(fills)} lệnh. Dự báo đến hạn: {sum(r['hit'] for r in resolved)}/{len(resolved)} đúng.")
    return {"nav": mtm["nav"], "daily_return": mtm["daily_return"], "index_return": idx_ret, "fills": len(fills), "resolved": len(resolved), "hits": sum(r["hit"] for r in resolved),
            "artifact": rel, "sync": sync, "summary": f"NAV {mtm['nav']:,}, {len(fills)} fills, {len(resolved)} forecasts resolved"}


def drive_sync(ctx, slot):
    r = ctx.sync.sync()
    if r["offline"]:
        raise Deferred("Drive is not reachable: " + r.get("offline_reason", ""))
    if r["conflicts"]:
        ctx.notify("WARN", "Xung đột đồng bộ Drive", "\n".join(f"{c['rel_path']}: giữ bản trên Drive, bản của máy lưu tại {c['conflict_copy']}" for c in r["conflicts"]))
    return r | {"summary": ("Drive not configured; " if not r["configured"] else "") + f"{r['synced']} synced, {r['sent']} handed to bridge, {r['pending']} pending"}
