"""Quản lý ngân sách: so sánh ba kịch bản phân bổ vốn. Công thức đầy đủ: CAPITAL_ALLOCATION_REPORT.md.

Chỉ tính toán để người dùng so sánh. Không ghi CSDL, không đặt lệnh.
Mọi con số lợi nhuận đều gắn nhãn loại: HISTORICAL (tính từ giá quá khứ), MODEL_FORECAST (mô hình) hoặc HYPOTHETICAL_ASSUMPTION (người dùng tự giả định).
"""
import math
import statistics

from v41 import store as s41

from . import book, rules

K = 1000
SCENARIOS = {  # dự trữ tiền tối thiểu, trần một mã, trần một ngành (tỷ lệ trên tổng vốn)
    "conservative": {"label": "Thận trọng", "reserve": 0.40, "single": 0.10, "sector": 0.25},
    "balanced": {"label": "Cân bằng", "reserve": 0.20, "single": 0.15, "sector": 0.35},
    "growth": {"label": "Tăng trưởng", "reserve": 0.05, "single": 0.25, "sector": 0.50},
}
TOLERANCE = {"low": "conservative", "medium": "balanced", "high": "growth"}
HISTORY, STRESS_WINDOW, ADV_WINDOW, ADV_LIMIT = 750, 20, 20, 0.10


def _num(v, name, lo, hi, default=None):
    if v in (None, ""):
        if default is None:
            raise ValueError(f"thiếu {name}")
        return default
    x = float(v)
    if not math.isfinite(x) or not lo <= x <= hi:
        raise ValueError(f"{name} phải từ {lo:g} đến {hi:g}")
    return x


def inputs(raw):
    """Chuẩn hóa và kiểm tra đầu vào của người dùng. Tỷ lệ nhập theo phần trăm."""
    raw = raw or {}
    tol = raw.get("risk_tolerance") or "medium"
    if tol not in TOLERANCE:
        raise ValueError("mức chịu rủi ro phải là low, medium hoặc high")
    return {"extra_budget": int(_num(raw.get("extra_budget"), "ngân sách thêm", 0, 1e13, 0)), "short_share": _num(raw.get("short_share"), "tỷ lệ ngắn hạn", 0, 100, 30) / 100,
            "max_drawdown": _num(raw.get("max_drawdown"), "mức sụt giảm chấp nhận", 1, 100, 20) / 100, "risk_tolerance": tol,
            "horizon_months": int(_num(raw.get("horizon_months"), "thời hạn đầu tư", 1, 600, 36)), "max_single": _num(raw.get("max_single"), "trần một mã", 1, 100, 20) / 100,
            "min_cash": _num(raw.get("min_cash"), "dự trữ tiền tối thiểu", 0, 100, 10) / 100,
            "assumed_return": None if raw.get("assumed_return") in (None, "") else _num(raw.get("assumed_return"), "lợi nhuận giả định", -100, 200) / 100}


def history(con, symbols):
    """Giá đóng cửa của các mã trên những phiên mà mọi mã đều có giá (tối đa 750 phiên gần nhất) và giá trị giao dịch bình quân 20 phiên."""
    px = {s: dict(con.execute("SELECT date, close FROM prices WHERE symbol=? ORDER BY date DESC LIMIT ?", (s, HISTORY))) for s in symbols}
    days = sorted(set.intersection(*(set(v) for v in px.values()))) if px else []
    adv = {}
    for s in symbols:
        rows = con.execute("SELECT p.close * b.volume FROM prices p JOIN bars b ON b.symbol=p.symbol AND b.date=p.date WHERE p.symbol=? ORDER BY p.date DESC LIMIT ?", (s, ADV_WINDOW)).fetchall()
        adv[s] = statistics.fmean(r[0] for r in rows) * K if rows else None
    return days, {s: [px[s][d] for d in days] for s in symbols}, adv


def cap(weights, limit, groups=None, group_limit=None):
    """Chặn tỷ trọng từng mã (và từng ngành), phần dư chia lại cho các mã chưa chạm trần theo tỷ lệ. Tổng có thể nhỏ hơn mục tiêu nếu mọi mã đã chạm trần."""
    w, target = dict(weights), sum(weights.values())
    for _ in range(50):
        over = {s for s in w if w[s] > limit + 1e-12}
        for s in over:
            w[s] = limit
        if groups and group_limit:
            for g in set(groups.values()):
                tot = sum(w[s] for s in w if groups[s] == g)
                if tot > group_limit + 1e-12:
                    for s in w:
                        if groups[s] == g:
                            w[s] *= group_limit / tot
                    over |= {s for s in w if groups[s] == g}
        free = [s for s in w if s not in over and w[s] < limit - 1e-12 and (not groups or sum(w[x] for x in w if groups[x] == groups[s]) < group_limit - 1e-12)]
        gap = target - sum(w.values())
        if gap <= 1e-9 or not free:
            break
        base = sum(w[s] for s in free) or len(free)
        for s in free:
            w[s] += gap * ((w[s] / base) if sum(w[x] for x in free) else 1 / len(free))
    return w


def basket(days, closes, weights):
    """Chuỗi lợi suất ngày của rổ với tỷ trọng cố định (cân lại mỗi ngày)."""
    return [sum(w * (closes[s][i] / closes[s][i - 1] - 1) for s, w in weights.items()) for i in range(1, len(days))]


def risk(days, rets):
    """Các thước đo rủi ro lịch sử của một chuỗi lợi suất ngày."""
    if len(rets) < 60:
        return None
    level, peak, mdd, worst, at = 1.0, 1.0, 0.0, 0.0, None
    path = [1.0]
    for r in rets:
        level *= 1 + r
        path.append(level)
        peak = max(peak, level)
        mdd = min(mdd, level / peak - 1)
    for i in range(STRESS_WINDOW, len(path)):
        chg = path[i] / path[i - STRESS_WINDOW] - 1
        if chg < worst:
            worst, at = chg, (days[i - STRESS_WINDOW], days[i])
    win = sorted(path[i] / path[i - STRESS_WINDOW] - 1 for i in range(STRESS_WINDOW, len(path)))
    years = len(rets) / 250
    return {"vol_annual": statistics.pstdev(rets) * math.sqrt(250), "max_drawdown": mdd, "worst_20d": worst, "worst_20d_period": at, "var95_20d": win[int(0.05 * len(win))],
            "annual_return": path[-1] ** (1 / years) - 1, "sessions": len(rets), "from": days[0], "to": days[-1]}


def plan(con, raw, strategies=None):
    """Ba kịch bản đặt cạnh nhau. strategies: {mã: 'SHORT'|'LONG'} do người dùng đã phân loại."""
    inp, b = inputs(raw), book.summary(con)
    held = {h["symbol"]: h for h in b["holdings"]}
    universe = sorted(set(held) | set(book.watchlist(con)))
    capital = b["summary"]["nav"] + inp["extra_budget"]
    out = {"inputs": inp, "capital": capital, "current": {"nav": b["summary"]["nav"], "cash": b["summary"]["cash"], "market_value": b["summary"]["market_value"]},
           "universe": universe, "suggested": TOLERANCE[inp["risk_tolerance"]], "scenarios": [], "price_date": b["summary"]["price_date"],
           "notes": ["Đề xuất để so sánh. Hệ thống không đặt lệnh.", "Phạm vi: các mã đang nắm giữ và trong watchlist. Thêm mã vào watchlist để mở rộng.",
                     "Tỷ trọng mục tiêu tỷ lệ nghịch với biến động lịch sử của từng mã; mô hình dự báo KHÔNG được dùng để chọn mã vì chưa chứng minh được lợi thế."]}
    if not universe or capital <= 0:
        out["blocked"] = "Chưa có mã nào trong danh mục hoặc watchlist, hoặc tổng vốn bằng 0."
        return out
    days, closes, adv = history(con, universe)
    if len(days) < 120:
        out["blocked"] = f"Chỉ có {len(days)} phiên giá chung cho các mã đã chọn; cần ít nhất 120 phiên."
        return out
    last = {s: closes[s][-1] for s in universe}
    vol = {s: statistics.pstdev([closes[s][i] / closes[s][i - 1] - 1 for i in range(1, len(days))]) or 1e-9 for s in universe}
    sector, rate = {s: s41.SECTOR.get(s, "Khác") for s in universe}, b["summary"]["fee_rate"]
    for key, sc in SCENARIOS.items():
        reserve, single = max(sc["reserve"], inp["min_cash"]), min(sc["single"], inp["max_single"])
        inv = {s: 1 / vol[s] for s in universe}
        raw_w = {s: (1 - reserve) * inv[s] / sum(inv.values()) for s in universe}
        w = cap(raw_w, single, sector, sc["sector"])
        unit = {s: x / sum(w.values()) for s, x in w.items()} if sum(w.values()) else {}
        r = risk(days, basket(days, closes, unit)) if unit else None
        scale, guard = 1.0, None
        if r and sum(w.values()) * -r["max_drawdown"] > inp["max_drawdown"]:        # sụt giảm lịch sử của rổ vượt mức người dùng chấp nhận -> giảm phần cổ phiếu
            scale = inp["max_drawdown"] / (sum(w.values()) * -r["max_drawdown"])
            guard = f"Giảm phần cổ phiếu còn {scale:.0%} mức ban đầu để mức sụt giảm lịch sử của cả danh mục không vượt {inp['max_drawdown']:.0%}."
        w = {s: x * scale for s, x in w.items()}
        rows, spent, costs = [], 0, 0
        for s in universe:
            shares = rules.round_lot(w[s] * capital / (last[s] * K))
            value, now = shares * last[s] * K, held.get(s, {}).get("quantity", 0)
            delta = shares - now
            order = abs(delta) * last[s] * K
            fee = round(order * rate) + (round(order * rules.SELL_TAX) if delta < 0 else 0)
            spent, costs = spent + value, costs + fee
            rows.append({"symbol": s, "sector": sector[s], "strategy": (strategies or {}).get(s), "price": last[s], "target_weight": w[s], "shares": shares, "value": round(value),
                         "weight": value / capital, "current_shares": now, "delta_shares": delta, "order_value": round(order), "est_costs": fee,
                         "adv_value": round(adv[s]) if adv[s] else None, "adv_share": order / adv[s] if adv[s] else None,
                         "liquidity_flag": bool(adv[s] and order / adv[s] > ADV_LIMIT)})
        eq = spent / capital
        sectors = sorted(({"name": g, "weight": sum(x["weight"] for x in rows if x["sector"] == g)} for g in set(sector.values())), key=lambda x: -x["weight"])
        buckets = {k: sum(x["value"] for x in rows if x["strategy"] == k) for k in ("SHORT", "LONG", None)}
        hyp = None
        if inp["assumed_return"] is not None:
            hyp = {"annual_return_on_equity": inp["assumed_return"], "horizon_months": inp["horizon_months"],
                   "projected_value": round(capital * (1 - eq) + capital * eq * (1 + inp["assumed_return"]) ** (inp["horizon_months"] / 12))}
        out["scenarios"].append({
            "key": key, "label": sc["label"], "params": {"reserve": reserve, "single": single, "sector": sc["sector"]}, "guard": guard,
            "cash_reserve": round(capital - spent - costs), "cash_weight": 1 - eq - costs / capital, "equity_weight": eq, "allocations": [x for x in rows if x["shares"] or x["current_shares"]],
            "concentration": {"max_stock": max((x["weight"] for x in rows), default=0), "top3": sum(sorted((x["weight"] for x in rows), reverse=True)[:3]),
                              "hhi": sum(x["weight"] ** 2 for x in rows), "sectors": [x for x in sectors if x["weight"] > 0]},
            "risk": r and {"basis": "HISTORICAL", "equity_vol_annual": r["vol_annual"], "portfolio_vol_annual": r["vol_annual"] * eq, "equity_max_drawdown": r["max_drawdown"],
                           "portfolio_max_drawdown": r["max_drawdown"] * eq, "worst_20d": r["worst_20d"] * eq, "worst_20d_period": r["worst_20d_period"], "var95_20d": r["var95_20d"] * eq,
                           "worst_20d_loss_vnd": round(r["worst_20d"] * eq * capital), "sessions": r["sessions"], "from": r["from"], "to": r["to"]},
            "returns": {"HISTORICAL": r and {"annual_return_on_equity": r["annual_return"], "portfolio_annual_return": r["annual_return"] * eq, "from": r["from"], "to": r["to"],
                                             "caveat": "Lợi nhuận quá khứ của chính các mã đã chọn; có thiên lệch sống sót (rổ VN30 của 2025) và không dự báo tương lai."},
                        "MODEL_FORECAST": None, "MODEL_FORECAST_reason": "Không dùng: mô hình v42_baseline chưa hơn mốc so sánh ngoài mẫu.", "HYPOTHETICAL_ASSUMPTION": hyp},
            "buckets": {"target_short": round(spent * inp["short_share"]), "target_long": round(spent * (1 - inp["short_share"])), "classified_short": round(buckets["SHORT"]),
                        "classified_long": round(buckets["LONG"]), "unclassified": round(buckets[None])},
            "rebalance": {"buys": sum(x["order_value"] for x in rows if x["delta_shares"] > 0), "sells": sum(x["order_value"] for x in rows if x["delta_shares"] < 0), "est_costs": costs,
                          "feasible": sum(x["order_value"] for x in rows if x["delta_shares"] > 0) + costs <= b["summary"]["cash"] + inp["extra_budget"] + sum(x["order_value"] for x in rows if x["delta_shares"] < 0) + 1},
            "warnings": [x for x in [
                guard, f"Thời hạn {inp['horizon_months']} tháng là ngắn so với tỷ trọng cổ phiếu {eq:.0%}." if inp["horizon_months"] < 12 and eq > 0.5 else None,
                "Có lệnh vượt 10% giá trị giao dịch bình quân 20 phiên: " + ", ".join(x["symbol"] for x in rows if x["liquidity_flag"]) if any(x["liquidity_flag"] for x in rows) else None,
                f"Trần một mã {single:.0%} và trần ngành {sc['sector']:.0%} khiến không dùng hết phần vốn dành cho cổ phiếu; phần dư để tiền mặt." if eq < (1 - reserve) * scale - 0.03 else None] if x]})
    return out
