"""Pre-registered forecasts: the `predictions` table in the paper ledger, its resolution, scoring (hit rate, Brier) and error taxonomy.

A forecast must be registered BEFORE 09:00 of its trade date and can never be edited or deleted afterwards (database triggers).
It is resolved exactly once, when the close of its last horizon session is known.
"""
import datetime as dt

ERROR_CLASSES = ("macro_miss", "news_lag", "technical_false_signal", "sizing_error", "regime_mismatch")
CUTOFF = dt.time(9, 0)
DDL = """
CREATE TABLE IF NOT EXISTS predictions (id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, trade_date TEXT NOT NULL, symbol TEXT NOT NULL, horizon_sessions INTEGER NOT NULL,
  direction TEXT NOT NULL CHECK (direction IN ('UP', 'DOWN')), target_low REAL NOT NULL, target_high REAL NOT NULL, confidence REAL NOT NULL CHECK (confidence >= 0 AND confidence <= 1),
  invalidation_level REAL NOT NULL, ref_price REAL NOT NULL, playbook_version TEXT, rationale TEXT,
  due_date TEXT, resolved_at TEXT, outcome_price REAL, hit INTEGER, in_band INTEGER, invalidated INTEGER, error_class TEXT, UNIQUE (trade_date, symbol, horizon_sessions));
CREATE TRIGGER IF NOT EXISTS predictions_no_delete BEFORE DELETE ON predictions BEGIN SELECT RAISE(ABORT, 'forecasts are permanent'); END;
CREATE TRIGGER IF NOT EXISTS predictions_frozen BEFORE UPDATE ON predictions WHEN
  OLD.resolved_at IS NOT NULL OR NEW.created_at IS NOT OLD.created_at OR NEW.trade_date IS NOT OLD.trade_date OR NEW.symbol IS NOT OLD.symbol OR NEW.horizon_sessions IS NOT OLD.horizon_sessions
  OR NEW.direction IS NOT OLD.direction OR NEW.target_low IS NOT OLD.target_low OR NEW.target_high IS NOT OLD.target_high OR NEW.confidence IS NOT OLD.confidence
  OR NEW.invalidation_level IS NOT OLD.invalidation_level OR NEW.ref_price IS NOT OLD.ref_price
  BEGIN SELECT RAISE(ABORT, 'a registered forecast cannot be changed'); END;
"""


class LateForecast(Exception):
    """Registration attempted at or after the 09:00 cut-off of the trade date."""


def ensure(con):
    con.executescript(DDL)


def register(con, now, trade_date, forecasts, playbook_version):
    """Insert today's forecasts. Idempotent per (date, symbol, horizon). Raises LateForecast once the session has opened."""
    ensure(con)
    day = dt.date.fromisoformat(str(trade_date))
    if now >= dt.datetime.combine(day, CUTOFF):
        raise LateForecast(f"forecasts for {day} must be registered before 09:00; it is {now:%Y-%m-%d %H:%M}")
    n = 0
    for f in forecasts:
        cur = con.execute("INSERT OR IGNORE INTO predictions (created_at, trade_date, symbol, horizon_sessions, direction, target_low, target_high, confidence, invalidation_level, ref_price, playbook_version, rationale) "
                          "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (now.isoformat(), str(day), f["symbol"], f["horizon_sessions"], f["direction"], f["target_low"], f["target_high"], f["confidence"],
                                                              f["invalidation_level"], f["ref_price"], playbook_version, f.get("rationale")))
        n += cur.rowcount
    con.commit()
    return n


def classify(p, outcome, md, due, cards=(), losing_symbols=()):
    """Deterministic error label for one resolved forecast (None when it was simply right). Heuristic rules, applied in this order:

    sizing_error            direction right, but the invalidation level was hit on the way or the linked paper trade still lost money
    news_lag                a knowledge card about the ticker, published after registration and before the due date, pointed the other way
    macro_miss              the VN-Index itself moved 1.5% or more against the call over the horizon
    regime_mismatch         the call went against the market regime at registration (VN-Index on the wrong side of its 50-session average)
    technical_false_signal  none of the above: the price signal was simply wrong
    """
    sign = 1 if p["direction"] == "UP" else -1
    if outcome["hit"]:
        return "sizing_error" if outcome["invalidated"] or p["symbol"] in losing_symbols else None
    for c in cards:
        f = c["front"]
        if p["symbol"] in (f.get("tickers") or []) and p["created_at"] < str(f.get("published_at") or f.get("date")) and str(f.get("date")) <= due and (f.get("sentiment") or 0) * sign < -0.2:
            return "news_lag"
    before = md.index_history(md_prev(md, p["trade_date"]), 50)
    idx_ref, idx_out = (before[-1][1] if before else None), md.index_close(due)[1]
    if idx_ref and idx_out and (idx_out / idx_ref - 1) * sign <= -0.015:
        return "macro_miss"
    if len(before) == 50 and (before[-1][1] - sum(x[1] for x in before) / 50) * sign < 0:
        return "regime_mismatch"
    return "technical_false_signal"


def md_prev(md, trade_date):
    """Last session strictly before trade_date."""
    days = md.sessions(end=trade_date)
    days = [d for d in days if d < str(trade_date)]
    return days[-1] if days else str(trade_date)


def resolve(con, md, today, now, cards=(), losing_symbols=()):
    """Resolve every open forecast whose horizon has completed by `today`. Returns the rows resolved in this call."""
    ensure(con)
    cols, done = [c[1] for c in con.execute("PRAGMA table_info(predictions)")], []
    for p in [dict(zip(cols, r)) for r in con.execute("SELECT * FROM predictions WHERE resolved_at IS NULL AND trade_date <= ? ORDER BY id", (str(today),))]:
        days = md.sessions(p["trade_date"], today)
        if len(days) < p["horizon_sessions"]:
            continue
        due = days[p["horizon_sessions"] - 1]
        price = md.last_close(p["symbol"], due)[1]
        if price is None:
            continue
        bars = [b for b in (md.bar(p["symbol"], d) for d in days[:p["horizon_sessions"]]) if b]
        up = p["direction"] == "UP"
        outcome = {"hit": int(price > p["ref_price"] if up else price < p["ref_price"]), "in_band": int(p["target_low"] <= price <= p["target_high"]),
                   "invalidated": int(any(b["low"] <= p["invalidation_level"] for b in bars) if up else any(b["high"] >= p["invalidation_level"] for b in bars))}
        label = classify(p, outcome, md, due, cards, losing_symbols)
        con.execute("UPDATE predictions SET due_date=?, resolved_at=?, outcome_price=?, hit=?, in_band=?, invalidated=?, error_class=? WHERE id=?",
                    (due, now.isoformat(), price, outcome["hit"], outcome["in_band"], outcome["invalidated"], label, p["id"]))
        done.append(p | outcome | {"due_date": due, "outcome_price": price, "error_class": label})
    con.commit()
    return done


def brier(rows):
    """Mean squared error of the stated confidence against the 0/1 outcome 'direction was right'. 0 is perfect, 0.25 is a coin flip said with 50%."""
    return sum((r["confidence"] - r["hit"]) ** 2 for r in rows) / len(rows) if rows else None


def metrics(con, start=None, end=None):
    """Forecast accuracy for forecasts RESOLVED with a due date inside [start, end]."""
    ensure(con)
    q, args = "SELECT * FROM predictions WHERE resolved_at IS NOT NULL", []
    if start:
        q, args = q + " AND due_date >= ?", args + [str(start)]
    if end:
        q, args = q + " AND due_date <= ?", args + [str(end)]
    cols = [c[1] for c in con.execute("PRAGMA table_info(predictions)")]
    rows = [dict(zip(cols, r)) for r in con.execute(q, args)]
    n, hits = len(rows), sum(r["hit"] for r in rows)
    return {"resolved": n, "hits": hits, "hit_rate": hits / n if n else None, "brier": brier(rows), "in_band_rate": sum(r["in_band"] for r in rows) / n if n else None,
            "avg_confidence": sum(r["confidence"] for r in rows) / n if n else None, "errors": {c: sum(1 for r in rows if r["error_class"] == c) for c in ERROR_CLASSES},
            "pending": con.execute("SELECT count(*) FROM predictions WHERE resolved_at IS NULL").fetchone()[0]}
