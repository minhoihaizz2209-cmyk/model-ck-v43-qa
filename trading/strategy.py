"""Tier 0 trading rules driven entirely by the playbook (02_Playbook_Memory/strategy_playbook.yaml). Pure arithmetic, no LLM.

Every indicator is computed from bars up to the session `signal.lag` sessions BEFORE the trade date. lag >= 1 is the only honest setting:
lag 0 reads the bar of the very session being traded, and the market-data guard reports that as look-ahead.
The same functions serve the live paper pipeline and the walk-forward backtest, so a backtest cannot use different rules from production.
"""
import bisect
import copy
import math
import statistics

from . import vn_market_rules as vn

DEFAULT_PLAYBOOK = {
    "version": "v1.0.0",
    "description": "Trend-following momentum on VN30 with volatility-aware forecasts. Baseline written before any paper trading; not an optimised model.",
    "signal": {"lag": 1, "ma_fast": 20, "ma_slow": 50, "momentum_window": 20, "min_momentum": 0.03, "rsi_window": 14, "rsi_max": 75, "regime_filter": False, "regime_ma": 50},
    "entry": {"max_new_positions_per_day": 2, "limit_offset": 0.0},
    "sizing": {"target_weight": 0.15, "max_positions": 5},
    "exit": {"stop_loss": 0.07, "take_profit": 0.15, "max_holding_sessions": 15, "exit_on_trend_break": True},
    "forecast": {"horizon_sessions": 3, "band_k": 1.0, "confidence_cap": 0.65, "min_edge": 0.03, "max_per_day": 10},
}
BOUNDS = {  # hard limits for any candidate playbook; weekend evolution cannot leave this box
    ("signal", "lag"): (1, 5), ("signal", "ma_fast"): (5, 60), ("signal", "ma_slow"): (20, 200), ("signal", "momentum_window"): (5, 120), ("signal", "min_momentum"): (0.0, 0.30),
    ("signal", "rsi_window"): (5, 30), ("signal", "rsi_max"): (50, 95), ("signal", "regime_ma"): (20, 200), ("entry", "max_new_positions_per_day"): (1, 5), ("entry", "limit_offset"): (-0.03, 0.03),
    ("sizing", "target_weight"): (0.02, 0.20), ("sizing", "max_positions"): (1, 10), ("exit", "stop_loss"): (0.02, 0.20), ("exit", "take_profit"): (0.03, 0.60),
    ("exit", "max_holding_sessions"): (3, 60), ("forecast", "horizon_sessions"): (1, 10), ("forecast", "band_k"): (0.25, 3.0), ("forecast", "confidence_cap"): (0.5, 0.9),
    ("forecast", "min_edge"): (0.0, 0.2), ("forecast", "max_per_day"): (1, 30),
}


def default_playbook():
    return copy.deepcopy(DEFAULT_PLAYBOOK)


def validate(playbook, allow_lag_zero=False):
    """Return a list of problems (empty = valid). Structure must match the default playbook and every number must sit inside BOUNDS."""
    problems = []
    if not isinstance(playbook, dict) or not str(playbook.get("version", "")).startswith("v"):
        return ["playbook needs a semantic version like v1.2.0"]
    for section, defaults in DEFAULT_PLAYBOOK.items():
        if not isinstance(defaults, dict):
            continue
        got = playbook.get(section)
        if not isinstance(got, dict) or set(got) != set(defaults):
            problems.append(f"section {section} must have exactly the keys {sorted(defaults)}")
            continue
        for key, value in got.items():
            if isinstance(defaults[key], bool):
                if not isinstance(value, bool):
                    problems.append(f"{section}.{key} must be true or false")
            elif not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
                problems.append(f"{section}.{key} must be a number")
            else:
                lo, hi = BOUNDS[(section, key)]
                if key == "lag" and allow_lag_zero:
                    lo = 0
                if not lo <= value <= hi:
                    problems.append(f"{section}.{key}={value} outside [{lo}, {hi}]")
    if not problems and playbook["signal"]["ma_fast"] >= playbook["signal"]["ma_slow"]:
        problems.append("signal.ma_fast must be shorter than signal.ma_slow")
    return problems


def bump(version, part="minor"):
    major, minor, patch = (int(x) for x in version.lstrip("v").split("."))
    return f"v{major + 1}.0.0" if part == "major" else f"v{major}.{minor + 1}.0" if part == "minor" else f"v{major}.{minor}.{patch + 1}"


class Signals:
    """Indicator and decision functions bound to one market-data view and one playbook."""

    def __init__(self, md, playbook):
        self.md, self.pb = md, playbook
        self.sessions = sorted(md.calendar())

    def cut_date(self, trade_date):
        """Last session whose bar the rules may read for `trade_date` under the playbook's lag."""
        lag, day = int(self.pb["signal"]["lag"]), str(trade_date)
        if lag <= 0:
            return day
        i = bisect.bisect_left(self.sessions, day)
        return self.sessions[i - lag] if i - lag >= 0 else None

    def indicators(self, symbol, trade_date):
        s, cut = self.pb["signal"], self.cut_date(trade_date)
        need = max(s["ma_slow"], s["momentum_window"] + 1, s["rsi_window"] + 1, 21)
        h = self.md.history(symbol, cut, need) if cut else []
        if len(h) < need or h[-1][0] != cut:
            return None
        c = [x[1] for x in h]
        rets = [c[i] / c[i - 1] - 1 for i in range(len(c) - 20, len(c))]
        deltas = [c[i] - c[i - 1] for i in range(len(c) - s["rsi_window"], len(c))]
        gain, loss = sum(d for d in deltas if d > 0), -sum(d for d in deltas if d < 0)
        return {"symbol": symbol, "date": cut, "close": c[-1], "ma_fast": sum(c[-s["ma_fast"]:]) / s["ma_fast"], "ma_slow": sum(c[-s["ma_slow"]:]) / s["ma_slow"],
                "momentum": c[-1] / c[-1 - s["momentum_window"]] - 1, "rsi": 100.0 if not loss else 100 - 100 / (1 + gain / loss), "vol": statistics.pstdev(rets),
                "avg_volume": sum(x[4] for x in h[-20:]) / 20}

    def regime_ok(self, trade_date):
        """Market filter: VN-Index above its moving average on the cut date. Always true when the filter is off."""
        s = self.pb["signal"]
        if not s["regime_filter"]:
            return True
        h = self.md.index_history(self.cut_date(trade_date), s["regime_ma"])
        return len(h) == s["regime_ma"] and h[-1][1] > sum(x[1] for x in h) / len(h)

    def scan(self, trade_date):
        return [ind for ind in (self.indicators(sym, trade_date) for sym in self.md.symbols()) if ind]

    def candidates(self, trade_date, held=(), scan=None):
        """Buy candidates, strongest first: price above both averages in the right order, momentum above the floor, not overbought."""
        s = self.pb["signal"]
        if not self.regime_ok(trade_date):
            return []
        out = [i for i in (scan if scan is not None else self.scan(trade_date)) if i["symbol"] not in held and i["close"] > i["ma_fast"] > i["ma_slow"]
               and i["momentum"] >= s["min_momentum"] and i["rsi"] <= s["rsi_max"] and i["vol"] > 0]
        return sorted(out, key=lambda i: i["momentum"] / i["vol"], reverse=True)

    def exit_reason(self, position, first_buy_date, trade_date):
        """Why a held position should be sold today, or None."""
        e, ind = self.pb["exit"], self.indicators(position.symbol, trade_date)
        if ind is None:
            return None
        change = ind["close"] / position.avg_price - 1
        held = len([d for d in self.sessions if first_buy_date <= d < str(trade_date)])
        if change <= -e["stop_loss"]:
            return f"stop_loss ({change:+.1%})"
        if change >= e["take_profit"]:
            return f"take_profit ({change:+.1%})"
        if held >= e["max_holding_sessions"]:
            return f"time_stop ({held} sessions)"
        if e["exit_on_trend_break"] and ind["close"] < ind["ma_slow"]:
            return "trend_break (close below slow average)"
        return None

    def forecast(self, ind):
        """Directional forecast for the next `horizon_sessions` closes, or None when the edge is too small to call."""
        f, s = self.pb["forecast"], self.pb["signal"]
        if ind["vol"] <= 0:
            return None
        strength = ind["momentum"] / (ind["vol"] * math.sqrt(s["momentum_window"]))
        p_up = 0.5 + (f["confidence_cap"] - 0.5) * math.tanh(strength / 2)
        if abs(p_up - 0.5) < f["min_edge"]:
            return None
        up, move = p_up > 0.5, f["band_k"] * ind["vol"] * math.sqrt(f["horizon_sessions"])
        ref, stop = ind["close"], self.pb["exit"]["stop_loss"]
        return {"symbol": ind["symbol"], "direction": "UP" if up else "DOWN", "confidence": round(p_up if up else 1 - p_up, 4), "ref_price": ref, "horizon_sessions": f["horizon_sessions"],
                "target_low": round(ref if up else ref * (1 - move), 2), "target_high": round(ref * (1 + move) if up else ref, 2),
                "invalidation_level": round(ref * (1 - stop) if up else ref * (1 + stop), 2),
                "rationale": f"momentum {ind['momentum']:+.1%} / {s['momentum_window']} sessions, close {ind['close']:g} vs MA{s['ma_fast']} {ind['ma_fast']:.2f} and MA{s['ma_slow']} {ind['ma_slow']:.2f}, RSI {ind['rsi']:.0f}"}

    def forecasts(self, trade_date, scan=None):
        out = [f for f in (self.forecast(i) for i in (scan if scan is not None else self.scan(trade_date))) if f]
        return sorted(out, key=lambda f: f["confidence"], reverse=True)[:self.pb["forecast"]["max_per_day"]]

    def buy_quantity(self, ind, nav, buying_power, paper_cfg):
        """Board-lot quantity for a new position: target weight of NAV at the limit price, never more than the account can pay for."""
        limit = self.limit_price(ind)
        budget = min(self.pb["sizing"]["target_weight"], paper_cfg["max_position_weight"] * 0.98) * nav
        budget = min(budget, buying_power - paper_cfg["cash_reserve_floor"] * nav)
        return max(0, vn.round_lot(budget / (limit * 1000 * (1 + paper_cfg["buy_fee"])))), limit

    def limit_price(self, ind):
        ex = self.md.exchange(ind["symbol"])
        lo, hi = vn.limits(ind["close"], ex)
        return min(hi, max(lo, vn.snap(ind["close"] * (1 + self.pb["entry"]["limit_offset"]), ex, down=True)))


def plan_buys(signals, broker, trade_date, paper_cfg, scan=None, skip=()):
    """New positions for today as [(indicators, quantity, limit_price)], respecting position count, daily entry cap and available cash."""
    pb, acct = signals.pb, broker.get_account_summary()
    held = {p.symbol for p in broker.get_positions()} | set(skip)
    room = min(pb["sizing"]["max_positions"] - len(held), pb["entry"]["max_new_positions_per_day"])
    out, power = [], acct.buying_power
    for ind in signals.candidates(trade_date, held, scan):
        if len(out) >= room:
            break
        qty, limit = signals.buy_quantity(ind, acct.nav, power, paper_cfg)
        if qty > 0:
            out.append((ind, qty, limit))
            power -= round(qty * limit * 1000 * (1 + paper_cfg["buy_fee"]))
    return out


def plan_sells(signals, broker, trade_date, skip=()):
    """Exits for today as [(position, reason)]; only shares that are settled and free can be sold (T+2.5)."""
    out = []
    for p in broker.get_positions():
        if p.symbol in skip or p.sellable_qty <= 0:
            continue
        reason = signals.exit_reason(p, broker.first_buy_date(p.symbol), trade_date)
        if reason:
            out.append((p, reason))
    return out
