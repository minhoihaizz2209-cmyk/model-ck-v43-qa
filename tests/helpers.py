"""Test helpers: a small SYNTHETIC research database (same schema as data/research.db). Never used outside tests."""
import datetime as dt
import sqlite3


def weekdays(start, end):
    d, out = dt.date.fromisoformat(start), []
    while d <= dt.date.fromisoformat(end):
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += dt.timedelta(days=1)
    return out


def flat(days, close=20.0, spread=0.5, volume=100_000, overrides=None):
    """Bars (date, close, high, low, volume): flat by default, with per-date overrides {date: (close, high, low, volume)}."""
    overrides = overrides or {}
    return [(d, *overrides[d]) if d in overrides else (d, close, close + spread, close - spread, volume) for d in days]


def trend(days, start=20.0, step=0.1, spread=0.3, volume=200_000):
    return [(d, round(start + i * step, 2), round(start + i * step + spread, 2), round(start + i * step - spread, 2), volume) for i, d in enumerate(days)]


def build_research_db(path, symbols, index=None):
    """symbols: {symbol: [(date, close, high, low, volume), ...]}; index: [(date, close)] for VNINDEX."""
    con = sqlite3.connect(str(path))
    con.executescript("""
        CREATE TABLE prices (symbol TEXT, date TEXT, close REAL, source TEXT, fetched_at TEXT, PRIMARY KEY (symbol, date));
        CREATE TABLE bars (symbol TEXT, date TEXT, high REAL, low REAL, volume REAL, PRIMARY KEY (symbol, date));
        CREATE TABLE market (series TEXT, date TEXT, close REAL, source TEXT, PRIMARY KEY (series, date));
    """)
    for sym, rows in symbols.items():
        con.executemany("INSERT INTO prices VALUES (?,?,?,'SYNTHETIC_TEST','test')", [(sym, d, c) for d, c, *_ in rows])
        con.executemany("INSERT INTO bars VALUES (?,?,?,?,?)", [(sym, d, h, lo, v) for d, _, h, lo, v in rows])
    days = sorted({r[0] for rows in symbols.values() for r in rows})
    con.executemany("INSERT INTO market VALUES ('VNINDEX',?,?,'SYNTHETIC_TEST')", index or [(d, 1500.0) for d in days])
    con.commit()
    con.close()
    return path
