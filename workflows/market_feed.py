"""Daily bars from SSI FastConnect DATA (read-only market data, its own credentials; nothing here can place an order).

STATUS: UNVERIFIED_OR_OFFLINE. The client (v43.ssi.market_data) was written from SSI's documentation and has never run with real keys on this
machine. Bars are appended to data/market_live.db and only ever extend history. SSI returns unadjusted prices in VND while the research
database holds adjusted closes in thousand VND, so a corporate action between the two sources shows up as a price jump: check before trusting.
"""
import sqlite3

from orchestrator.outcomes import Deferred

DDL = "CREATE TABLE IF NOT EXISTS live_bars (symbol TEXT, date TEXT, open REAL, high REAL, low REAL, close REAL, volume REAL, source TEXT, fetched_at TEXT, PRIMARY KEY (symbol, date))"


def store_bars(path, rows, source, now):
    con = sqlite3.connect(str(path), timeout=30)
    try:
        con.execute(DDL)
        n = 0
        for r in rows:
            n += con.execute("INSERT OR IGNORE INTO live_bars VALUES (?,?,?,?,?,?,?,?,?)", (r["symbol"], r["date"], r.get("open"), r["high"], r["low"], r["close"], r.get("volume") or 0, source, now.isoformat())).rowcount
        con.commit()
        return n
    finally:
        con.close()


def pull_ssi(ctx, day, client=None):
    from v43.ssi.http import SSIError
    try:
        if client is None:
            from v43.ssi.market_data import MarketData
            client = MarketData()
        rows, missing = [], []
        for sym in ctx.market.symbols():
            got = [x for x in client.daily_ohlc(sym, day, day, size=10)["data"] if x["date"] == day.isoformat() and x["close"]]
            if got:
                x = got[0]
                rows.append({"symbol": sym, "date": x["date"], **{k: (x[k] / 1000 if x[k] is not None else None) for k in ("open", "high", "low", "close")}, "volume": x["volume"]})
            else:
                missing.append(sym)
    except SSIError as e:
        raise Deferred(f"SSI market data unavailable: {e}") from None
    if not rows:
        raise Deferred(f"SSI returned no bars for {day} yet")
    n = store_bars(ctx.cfg["resolved"]["market_db"], rows, "SSI_FC_DATA", ctx.now())
    return {"bars": n, "missing": missing, "summary": f"{n} bars stored for {day}, {len(missing)} symbols missing; VN-Index benchmark not fetched (field mapping not verified)"}
