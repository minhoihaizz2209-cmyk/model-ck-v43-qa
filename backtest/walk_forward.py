"""Walk-forward evaluation of a playbook on historical daily bars.

Point-in-time by construction: decisions for session D are taken with the market-data cut-off set to the session before D, so any rule that
tries to read D's own bar raises LeakageError (counted, and the day's decisions are discarded). Orders go through VietnamPaperBroker, so
price bands, board lots, T+2.5, fees, tax, slippage, volume caps and risk limits all apply exactly as in paper trading.
Folds are separate out-of-sample windows, each started with a fresh account, with `purge` sessions dropped between consecutive folds so that no
position or indicator window of one fold overlaps the next.

  python -m backtest.walk_forward [--end YYYY-MM-DD] [--folds 3] [--fold-sessions 60]
"""
import datetime as dt
import math
import statistics

from trading.broker_base import OrderRequest
from trading.market_data import LeakageError, MarketData
from trading.paper_broker import VietnamPaperBroker
from trading.strategy import Signals, plan_buys, plan_sells


class _Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def stats(navs, start_nav, fills):
    """Performance numbers from a daily NAV series and the list of fills."""
    series = [start_nav] + navs
    rets = [series[i] / series[i - 1] - 1 for i in range(1, len(series))]
    peak, mdd = series[0], 0.0
    for v in series:
        peak = max(peak, v)
        mdd = max(mdd, 1 - v / peak)
    sd = statistics.pstdev(rets) if len(rets) > 1 else 0.0
    closed = [f.realized_pnl for f in fills if f.side == "SELL" and f.realized_pnl is not None]
    wins, losses = [x for x in closed if x > 0], [x for x in closed if x <= 0]
    return {"sessions": len(navs), "total_return": series[-1] / series[0] - 1, "sharpe": (statistics.fmean(rets) / sd * math.sqrt(252)) if sd > 0 else 0.0, "max_drawdown": mdd,
            "trades": len(closed), "win_rate": len(wins) / len(closed) if closed else None, "expectancy": statistics.fmean(closed) if closed else None,
            "profit_factor": (sum(wins) / -sum(losses)) if losses and sum(losses) < 0 else None, "fees": sum(f.fee for f in fills), "tax": sum(f.tax for f in fills),
            "slippage": sum(f.slippage_cost for f in fills), "buys": sum(1 for f in fills if f.side == "BUY"), "daily_returns": rets}


def simulate(research_db, playbook, start, end, paper_cfg, holidays=(), market_db=None):
    """Replay [start, end] session by session. Returns statistics plus the leakage and market-rule violation counts."""
    md = MarketData(research_db, market_db)
    cal = sorted(md.calendar())
    days = [d for d in cal if str(start) <= d <= str(end)]
    if not days or cal.index(days[0]) == 0:
        raise ValueError("no sessions in the requested window, or no history before it")
    clock = _Clock(dt.datetime.fromisoformat(days[0] + "T08:00:00"))
    broker = VietnamPaperBroker(":memory:", md, paper_cfg, holidays, clock, set(cal))
    sig, leaks, rejected = Signals(md, playbook), 0, 0
    try:
        for d in days:
            md.set_asof(cal[cal.index(d) - 1])                       # all decisions see yesterday's close at the latest
            clock.t = dt.datetime.fromisoformat(d + "T09:00:00")
            try:
                for ind, qty, limit in plan_buys(sig, broker, d, paper_cfg):
                    rejected += broker.place_order(OrderRequest(ind["symbol"], "BUY", qty, "LO", limit, "backtest")).status == "REJECTED"
                clock.t = dt.datetime.fromisoformat(d + "T14:35:00")
                for p, reason in plan_sells(sig, broker, d):
                    rejected += broker.place_order(OrderRequest(p.symbol, "SELL", p.sellable_qty, "ATC", None, reason)).status == "REJECTED"
            except LeakageError:
                leaks += 1
            md.set_asof(d)                                           # the session is over: its bar may now be used for matching and valuation
            broker.match_session(d)
            broker.mark_to_market(d)
        fills = broker.get_trade_history()
        out = stats([r["nav"] for r in broker.nav_history()], int(paper_cfg["starting_nav"]), fills)
        return out | {"start": days[0], "end": days[-1], "leakage_violations": leaks, "rule_violations": len(broker.violations()), "rejected_orders": rejected, "final_nav": broker.nav_history()[-1]["nav"]}
    finally:
        broker.close()


def fold_windows(sessions, end, folds, fold_sessions, purge):
    """Out-of-sample windows ending at or before `end`, newest last: [(start, end), ...] with `purge` sessions between neighbours."""
    cal = [d for d in sessions if d <= str(end)]
    out, last = [], len(cal) - 1
    for _ in range(folds):
        first = last - fold_sessions + 1
        if first < 1:
            break
        out.append((cal[first], cal[last]))
        last = first - 1 - purge
    return out[::-1]


def walk_forward(research_db, playbook, end, paper_cfg, folds=3, fold_sessions=60, purge=5, holidays=(), market_db=None):
    md = MarketData(research_db, market_db)
    cal = sorted(md.calendar())
    windows = fold_windows(cal, end, folds, fold_sessions, purge)
    if not windows:
        raise ValueError("not enough history for a single fold")
    results = [simulate(research_db, playbook, a, b, paper_cfg, holidays, market_db) for a, b in windows]
    rets = [r for res in results for r in res["daily_returns"]]
    sd = statistics.pstdev(rets) if len(rets) > 1 else 0.0
    total = math.prod(1 + res["total_return"] for res in results) - 1
    pnl = [res["expectancy"] * res["trades"] for res in results if res["trades"]]
    trades = sum(res["trades"] for res in results)
    checks = {"windows_end_before_cutoff": all(b <= str(end) for _, b in windows),
              "windows_do_not_overlap": all(cal.index(windows[i + 1][0]) - cal.index(windows[i][1]) > purge for i in range(len(windows) - 1)),
              "no_look_ahead_reads": sum(res["leakage_violations"] for res in results) == 0}
    return {"playbook_version": playbook.get("version"), "cutoff": str(end), "windows": windows, "folds": [{k: v for k, v in res.items() if k != "daily_returns"} for res in results],
            "aggregate": {"sessions": len(rets), "total_return": total, "sharpe": (statistics.fmean(rets) / sd * math.sqrt(252)) if sd > 0 else 0.0, "max_drawdown": max(res["max_drawdown"] for res in results),
                          "trades": trades, "expectancy": sum(pnl) / trades if trades else None, "fees": sum(res["fees"] for res in results), "tax": sum(res["tax"] for res in results),
                          "slippage": sum(res["slippage"] for res in results)},
            "leakage_violations": sum(res["leakage_violations"] for res in results), "rule_violations": sum(res["rule_violations"] for res in results), "leakage_checks": checks}


def main(argv=None):
    import argparse
    import json
    import sys

    from orchestrator import settings
    from trading.strategy import default_playbook
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--end")
    ap.add_argument("--folds", type=int)
    ap.add_argument("--fold-sessions", type=int)
    a = ap.parse_args(argv)
    cfg = settings.load()
    ev = cfg["evolution"]
    end = a.end or max(MarketData(cfg["resolved"]["research_db"]).calendar())
    res = walk_forward(cfg["resolved"]["research_db"], default_playbook(), end, cfg["paper"], a.folds or ev["folds"], a.fold_sessions or ev["fold_sessions"], ev["purge_sessions"], settings.holidays())
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
