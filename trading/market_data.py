"""Point-in-time market data port. Every read is checked against `asof`: asking for a bar after that date raises LeakageError and is counted.

Source today: the local research database (daily bars: high, low, close, volume; no open price) plus optional `live_bars` appended by the market_data job.
Prices are adjusted closes in thousand VND, so price limits derived from them are estimates.
"""
import bisect
import sqlite3
from pathlib import Path


class LeakageError(Exception):
    """A consumer asked for data dated after its information cut-off."""


class MarketData:
    def __init__(self, research_db, live_db=None, asof=None):
        self.asof, self.violations = asof, 0
        self._s, self._index = {}, ([], [])
        con = sqlite3.connect(f"{Path(research_db).resolve().as_uri()}?mode=ro", uri=True)
        try:
            for sym, d, c, hi, lo, v in con.execute("SELECT p.symbol, p.date, p.close, b.high, b.low, b.volume FROM prices p LEFT JOIN bars b ON b.symbol=p.symbol AND b.date=p.date ORDER BY p.symbol, p.date"):
                s = self._s.setdefault(sym, {"d": [], "c": [], "h": [], "l": [], "v": [], "o": []})
                for k, x in zip("dchlvo", (d, c, hi if hi is not None else c, lo if lo is not None else c, v or 0, None)):
                    s[k].append(x)
            rows = con.execute("SELECT date, close FROM market WHERE series='VNINDEX' ORDER BY date").fetchall()
            self._index = ([r[0] for r in rows], [r[1] for r in rows])
        finally:
            con.close()
        if live_db and Path(live_db).exists():
            self._load_live(live_db)

    def _load_live(self, live_db):
        con = sqlite3.connect(f"{Path(live_db).resolve().as_uri()}?mode=ro", uri=True)
        try:
            if not con.execute("SELECT 1 FROM sqlite_master WHERE name='live_bars'").fetchone():
                return
            for sym, d, o, hi, lo, c, v in con.execute("SELECT symbol, date, open, high, low, close, volume FROM live_bars ORDER BY symbol, date"):
                if sym == "VNINDEX":
                    if not self._index[0] or d > self._index[0][-1]:
                        self._index[0].append(d)
                        self._index[1].append(c)
                    continue
                s = self._s.setdefault(sym, {"d": [], "c": [], "h": [], "l": [], "v": [], "o": []})
                if not s["d"] or d > s["d"][-1]:                 # live bars only extend history, never rewrite it
                    for k, x in zip("dchlvo", (d, c, hi, lo, v or 0, o)):
                        s[k].append(x)
        finally:
            con.close()

    # ---- the guard
    def _check(self, date):
        if self.asof is not None and date is not None and str(date) > str(self.asof):
            self.violations += 1
            raise LeakageError(f"data for {date} requested with information cut-off {self.asof}")

    def set_asof(self, date):
        self.asof = None if date is None else str(date)

    # ---- reads
    def symbols(self):
        return sorted(self._s)

    def exchange(self, symbol):
        return "HOSE"            # every symbol in the local database is a VN30 (HOSE) stock; replace when a securities master is ingested

    def calendar(self):
        """Every known session date. Dates only (a public calendar), so this is not subject to the look-ahead guard."""
        return {d for s in self._s.values() for d in s["d"]}

    def latest_date(self):
        """Latest session visible under the cut-off."""
        last = max((s["d"][-1] for s in self._s.values()), default=None)
        return min(last, self.asof) if last and self.asof else last

    def sessions(self, start=None, end=None):
        days = sorted({d for s in self._s.values() for d in s["d"]})
        end = min(str(end), self.asof) if end and self.asof else (str(end) if end else self.asof)
        return [d for d in days if (start is None or d >= str(start)) and (end is None or d <= end)]

    def _upto(self, symbol, upto):
        self._check(upto)
        s = self._s.get(symbol)
        if not s:
            return None, 0
        cut = str(upto) if upto is not None else (self.asof or s["d"][-1])
        return s, bisect.bisect_right(s["d"], cut)

    def bar(self, symbol, date):
        """The daily bar of `date` with its reference price (previous close), or None when the symbol did not trade that day."""
        s, n = self._upto(symbol, date)
        if not s or n == 0 or s["d"][n - 1] != str(date):
            return None
        i = n - 1
        return {"date": s["d"][i], "open": s["o"][i], "high": s["h"][i], "low": s["l"][i], "close": s["c"][i], "volume": s["v"][i], "ref": s["c"][i - 1] if i else None}

    def last_close(self, symbol, upto=None):
        """(date, close) of the latest session on or before `upto` (default: the cut-off)."""
        s, n = self._upto(symbol, upto)
        return (s["d"][n - 1], s["c"][n - 1]) if s and n else (None, None)

    def ref_price(self, symbol, trade_date):
        """Reference price for `trade_date`: the close of the last session strictly before it."""
        s = self._s.get(symbol)
        if not s:
            return None
        i = bisect.bisect_left(s["d"], str(trade_date))
        if i and self.asof is not None and s["d"][i - 1] > self.asof:
            self._check(s["d"][i - 1])
        return s["c"][i - 1] if i else None

    def history(self, symbol, upto, n):
        """Up to n most recent bars on or before `upto`, oldest first: list of (date, close, high, low, volume)."""
        s, end = self._upto(symbol, upto)
        if not s:
            return []
        a = max(0, end - n)
        return list(zip(s["d"][a:end], s["c"][a:end], s["h"][a:end], s["l"][a:end], s["v"][a:end]))

    def avg_volume(self, symbol, upto, n=20):
        h = self.history(symbol, upto, n)
        return sum(x[4] for x in h) / len(h) if h else 0

    def index_close(self, upto):
        self._check(upto)
        d, c = self._index
        i = bisect.bisect_right(d, str(upto))
        return (d[i - 1], c[i - 1]) if i else (None, None)

    def index_history(self, upto, n):
        self._check(upto)
        d, c = self._index
        i = bisect.bisect_right(d, str(upto))
        return list(zip(d[max(0, i - n):i], c[max(0, i - n):i]))
