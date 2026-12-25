"""Vietnam equity market rules used by the paper broker and the backtester. One source of truth shared with the V4.3 terminal (v43.rules).

Sources and verification dates for each number: DESIGN_RESEARCH_V43.md, section "Cơ chế thị trường".
"""
import datetime as dt

from v43.rules import BAND, LOT, limits, tick  # noqa: F401  (re-exported: HOSE 7%, HNX 10%, UPCOM 15%; lot 100)

BUY_FEE = SELL_FEE = 0.0015        # brokerage, each side (configurable per account)
SELL_TAX = 0.0010                  # securities transfer tax on gross sell value
SETTLE_DAYS = 2                    # T+2
SHARES_AVAILABLE_AT = dt.time(13, 0)   # "T+2.5": bought shares can be sold from the afternoon session of T+2
ATO = (dt.time(9, 0), dt.time(9, 15))
CONTINUOUS = ((dt.time(9, 15), dt.time(11, 30)), (dt.time(13, 0), dt.time(14, 30)))
ATC = (dt.time(14, 30), dt.time(14, 45))


def is_trading_day(day, holidays=(), sessions=None):
    """Weekday and not a holiday. `sessions` (known historical session dates) overrides the calendar inside its own range."""
    if sessions and min(sessions) <= day.isoformat() <= max(sessions):
        return day.isoformat() in sessions
    return day.weekday() < 5 and day.isoformat() not in holidays


def add_trading_days(day, n, holidays=(), sessions=None):
    while n > 0:
        day += dt.timedelta(days=1)
        if is_trading_day(day, holidays, sessions):
            n -= 1
    return day


def prev_trading_day(day, holidays=(), sessions=None):
    day -= dt.timedelta(days=1)
    while not is_trading_day(day, holidays, sessions):
        day -= dt.timedelta(days=1)
    return day


def shares_settle_at(trade_date, holidays=(), sessions=None):
    """Shares bought on T become sellable at 13:00 on the T+2 trading day."""
    return dt.datetime.combine(add_trading_days(trade_date, SETTLE_DAYS, holidays, sessions), SHARES_AVAILABLE_AT)


def cash_settle_at(trade_date, holidays=(), sessions=None):
    """Sale proceeds settle on the T+2 trading day."""
    return dt.datetime.combine(add_trading_days(trade_date, SETTLE_DAYS, holidays, sessions), dt.time(0, 0))


def phase(t):
    """Session phase of a wall-clock time on a trading day (HOSE timetable)."""
    if t < ATO[0]:
        return "PRE_OPEN"
    if t < ATO[1]:
        return "ATO"
    if any(a <= t < b for a, b in CONTINUOUS):
        return "CONTINUOUS"
    if CONTINUOUS[0][1] <= t < CONTINUOUS[1][0]:
        return "LUNCH"
    if ATC[0] <= t < ATC[1]:
        return "ATC"
    return "CLOSED"


def on_tick(price, exchange="HOSE"):
    step = tick(price, exchange)
    return abs(round(price / step) * step - price) < 1e-6


def snap(price, exchange="HOSE", down=True):
    """Move a price onto the tick grid: down for buys (never pay more than intended), up for sells."""
    import math
    step = tick(price, exchange)
    units = price / step
    return round((math.floor(units + 1e-9) if down else math.ceil(units - 1e-9)) * step, 2)


def round_lot(quantity):
    return int(quantity // LOT) * LOT


def buy_cost(gross, fee_rate=BUY_FEE):
    """(fee, total cash out) for a buy of `gross` VND."""
    fee = round(gross * fee_rate)
    return fee, gross + fee


def sell_proceeds(gross, fee_rate=SELL_FEE, tax_rate=SELL_TAX):
    """(fee, tax, net cash in) for a sell of `gross` VND."""
    fee, tax = round(gross * fee_rate), round(gross * tax_rate)
    return fee, tax, gross - fee - tax


def slippage_bps(quantity, avg_volume, base_bps=5, impact_bps=100, cap_bps=100):
    """Adverse slippage for auction/market fills: a base spread cost plus impact that grows with the order's share of average daily volume."""
    share = quantity / avg_volume if avg_volume else 1.0
    return min(cap_bps, base_bps + impact_bps * share)
