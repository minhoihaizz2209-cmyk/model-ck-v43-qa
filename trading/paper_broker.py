"""VietnamPaperBroker: SQLite-backed paper trading with Vietnam market rules. No network, no real orders.

Matching model (daily bars, honest about what the data can support):
- Orders are accepted during the session and matched once that session's bar is known (match_session, run after the close).
- LO buy fills at its limit when the session low traded at or below it (sell: high at or above). ATC fills at the close with adverse slippage.
  ATO needs an open price; the local database has none, so ATO is rejected unless the bar carries one.
- Fill size is capped at max_participation of the session volume; the unfilled remainder expires at the close (day orders).
Settlement: bought shares are sellable from 13:00 on T+2; sale proceeds settle on T+2 (usable as buying power before that, never withdrawable).
"""
import datetime as dt
import sqlite3
from pathlib import Path

from . import vn_market_rules as vn
from .broker_base import AccountSummary, BrokerInterface, Fill, OrderRequest, OrderResult, Position, Quote
from .safety import TRADING_MODE

K = 1000
DDL = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS cash_ledger (id INTEGER PRIMARY KEY, ts TEXT NOT NULL, kind TEXT NOT NULL, amount INTEGER NOT NULL, settle_at TEXT NOT NULL, order_id TEXT);
CREATE TABLE IF NOT EXISTS orders (order_id TEXT PRIMARY KEY, created_at TEXT NOT NULL, trade_date TEXT NOT NULL, symbol TEXT NOT NULL, side TEXT NOT NULL, order_type TEXT NOT NULL,
  quantity INTEGER NOT NULL, limit_price REAL, ref_price REAL, status TEXT NOT NULL, filled_qty INTEGER NOT NULL DEFAULT 0, avg_price REAL, reason TEXT, tag TEXT);
CREATE TABLE IF NOT EXISTS fills (id INTEGER PRIMARY KEY, order_id TEXT NOT NULL, ts TEXT NOT NULL, trade_date TEXT NOT NULL, symbol TEXT NOT NULL, side TEXT NOT NULL, quantity INTEGER NOT NULL,
  price REAL NOT NULL, gross INTEGER NOT NULL, fee INTEGER NOT NULL, tax INTEGER NOT NULL, slippage_cost INTEGER NOT NULL, realized_pnl INTEGER, cost_basis INTEGER);
CREATE TABLE IF NOT EXISTS lots (id INTEGER PRIMARY KEY, symbol TEXT NOT NULL, quantity INTEGER NOT NULL, remaining INTEGER NOT NULL, price REAL NOT NULL, buy_fee INTEGER NOT NULL,
  trade_date TEXT NOT NULL, settle_at TEXT NOT NULL, order_id TEXT);
CREATE TABLE IF NOT EXISTS nav_history (date TEXT PRIMARY KEY, nav INTEGER NOT NULL, cash INTEGER NOT NULL, market_value INTEGER NOT NULL, benchmark REAL, daily_return REAL);
CREATE TABLE IF NOT EXISTS rule_violations (id INTEGER PRIMARY KEY, ts TEXT NOT NULL, kind TEXT NOT NULL, detail TEXT);
"""


class VietnamPaperBroker(BrokerInterface):
    mode = TRADING_MODE

    def __init__(self, db_path, market, cfg, holidays=(), clock=None, sessions=None):
        """cfg: the `paper` settings section. sessions: known historical session dates (replay/backtest) so settlement skips real market holidays."""
        self.md, self.cfg, self.holidays, self.sessions = market, cfg, set(holidays), set(sessions) if sessions else None
        self.clock = clock or (lambda: dt.datetime.now().replace(microsecond=0))
        if str(db_path) != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(str(db_path), timeout=30)
        self.con.row_factory = sqlite3.Row
        if str(db_path) != ":memory:":
            self.con.execute("PRAGMA journal_mode=WAL")
        self.con.executescript(DDL)
        if not self.con.execute("SELECT 1 FROM meta WHERE key='starting_nav'").fetchone():
            now = self.clock().isoformat()
            self.con.execute("INSERT INTO meta VALUES ('starting_nav', ?), ('created_at', ?), ('mode', ?)", (str(int(cfg["starting_nav"])), now, TRADING_MODE))
            self.con.execute("INSERT INTO cash_ledger (ts, kind, amount, settle_at) VALUES (?, 'DEPOSIT', ?, ?)", (now, int(cfg["starting_nav"]), now))
            self.con.commit()

    def close(self):
        self.con.close()

    # ---- calendar helpers
    def _is_session(self, day):
        return vn.is_trading_day(day, self.holidays, self.sessions)

    # ---- state queries
    def _cash(self, now):
        total, pending = self.con.execute("SELECT coalesce(sum(amount), 0), coalesce(sum(CASE WHEN amount > 0 AND settle_at > ? THEN amount ELSE 0 END), 0) FROM cash_ledger", (now.isoformat(),)).fetchone()
        return int(total), int(pending)

    def _open_orders(self, symbol=None, side=None):
        q, args = "SELECT * FROM orders WHERE status='NEW'", []
        for cond, v in (("symbol=?", symbol), ("side=?", side)):
            if v:
                q, args = q + " AND " + cond, args + [v]
        return [dict(r) for r in self.con.execute(q, args)]

    def _worst_cost(self, o):
        """Cash an open buy can consume at most: its limit, or the ceiling for auction orders, plus the fee."""
        price = o["limit_price"] if o["limit_price"] is not None else vn.limits(o["ref_price"], self.md.exchange(o["symbol"]))[1]
        return vn.buy_cost(round((o["quantity"] - o["filled_qty"]) * price * K), self.cfg["buy_fee"])[1]

    def _qty(self, symbol, now=None):
        """(total, sellable): sellable counts lots already settled at `now`, minus quantity locked by open sell orders."""
        now = now or self.clock()
        total, sellable = self.con.execute("SELECT coalesce(sum(remaining), 0), coalesce(sum(CASE WHEN settle_at <= ? THEN remaining ELSE 0 END), 0) FROM lots WHERE symbol=?", (now.isoformat(), symbol)).fetchone()
        locked = sum(o["quantity"] - o["filled_qty"] for o in self._open_orders(symbol, "SELL"))
        return int(total), max(0, int(sellable) - locked)

    def _mark(self, symbol):
        return self.md.last_close(symbol)[1]

    def _market_value(self):
        mv = 0
        for sym, qty in self.con.execute("SELECT symbol, sum(remaining) FROM lots GROUP BY symbol HAVING sum(remaining) > 0"):
            price = self._mark(sym)
            mv += round(qty * (price if price is not None else 0) * K)
        return mv

    # ---- BrokerInterface
    def get_account_summary(self):
        now = self.clock()
        total, pending = self._cash(now)
        reserved = sum(self._worst_cost(o) for o in self._open_orders(side="BUY"))
        base = total if self.cfg.get("buy_with_unsettled_cash", True) else total - pending
        mv = self._market_value()
        return AccountSummary(TRADING_MODE, total, total - pending, pending, max(0, base - reserved), mv, total + mv, now.isoformat())

    def get_positions(self):
        now, out = self.clock(), []
        for sym, qty, cost in self.con.execute("SELECT symbol, sum(remaining), sum(remaining * price * 1000 + buy_fee * 1.0 * remaining / quantity) FROM lots GROUP BY symbol HAVING sum(remaining) > 0 ORDER BY symbol"):
            total, sellable = self._qty(sym, now)
            raw = self.con.execute("SELECT coalesce(sum(CASE WHEN settle_at <= ? THEN remaining ELSE 0 END), 0), min(CASE WHEN settle_at > ? THEN settle_at END) FROM lots WHERE symbol=? AND remaining > 0",
                                   (now.isoformat(), now.isoformat(), sym)).fetchone()
            price = self._mark(sym)
            value = round(qty * price * K) if price is not None else round(cost)
            out.append(Position(sym, int(qty), sellable, int(qty) - int(raw[0]), cost / qty / K, price, value, round(value - cost), raw[1]))
        return out

    def get_quote(self, symbol):
        today = self.clock().date()
        date, last = self.md.last_close(symbol)
        if last is None:
            raise KeyError(f"no price for {symbol}")
        ex = self.md.exchange(symbol)
        ref = self.md.ref_price(symbol, today) or last
        lo, hi = vn.limits(ref, ex)
        expected = vn.prev_trading_day(today, self.holidays, self.sessions).isoformat()
        return Quote(symbol, ex, ref, hi, lo, last, date, date < expected)

    def _reject(self, req, now, reason, ref=None):
        oid = self._new_id(now)
        self.con.execute("INSERT INTO orders (order_id, created_at, trade_date, symbol, side, order_type, quantity, limit_price, ref_price, status, reason, tag) VALUES (?,?,?,?,?,?,?,?,?,'REJECTED',?,?)",
                         (oid, now.isoformat(), now.date().isoformat(), req.symbol, req.side, req.order_type, int(req.quantity or 0), req.price, ref, reason, req.tag))
        self.con.commit()
        return OrderResult(oid, "REJECTED", reason, int(req.quantity or 0), req.price)

    def _new_id(self, now):
        n = self.con.execute("SELECT count(*) FROM orders").fetchone()[0] + 1
        return f"P{now:%Y%m%d}-{n:05d}"

    def place_order(self, request: OrderRequest):
        """Validate against Vietnam market rules and account risk limits, then queue the order for this session. Never routes anywhere."""
        now, req, c = self.clock(), request, self.cfg
        if req.side not in ("BUY", "SELL") or req.order_type not in ("LO", "ATO", "ATC"):
            return self._reject(req, now, "side must be BUY or SELL and order type LO, ATO or ATC")
        if not self._is_session(now.date()):
            return self._reject(req, now, "not a trading day")
        ph = vn.phase(now.time())
        if ph == "CLOSED" or (req.order_type == "ATO" and ph not in ("PRE_OPEN", "ATO")) or (req.order_type == "ATC" and ph != "ATC"):
            return self._reject(req, now, f"session phase {ph} does not accept {req.order_type} orders")
        ex, ref = self.md.exchange(req.symbol), self.md.ref_price(req.symbol, now.date())
        if ref is None:
            return self._reject(req, now, "no reference price for this symbol")
        qty = int(req.quantity) if float(req.quantity) == int(req.quantity) else 0
        if qty > 0 and qty % vn.LOT and c.get("odd_lot") == "round_down":
            qty = vn.round_lot(qty)
        if qty <= 0 or qty % vn.LOT:
            return self._reject(req, now, f"quantity must be a positive multiple of the {vn.LOT}-share board lot", ref)
        lo, hi = vn.limits(ref, ex)
        price = req.price
        if req.order_type == "LO":
            if price is None or price <= 0:
                return self._reject(req, now, "limit orders need a price", ref)
            if not lo - 1e-9 <= price <= hi + 1e-9:
                if c.get("invalid_price") != "clamp":
                    return self._reject(req, now, f"price {price:g} outside the {ex} band {lo:g} to {hi:g} (reference {ref:g}, ±{vn.BAND[ex]:.0%})", ref)
                price = min(hi, max(lo, price))
            if not vn.on_tick(price, ex):
                price = min(hi, max(lo, vn.snap(price, ex, down=req.side == "BUY")))
        else:
            price = None
        acct = self.get_account_summary()
        if req.side == "SELL":
            total, sellable = self._qty(req.symbol, now)
            if total <= 0:
                return self._reject(req, now, "no position: short selling is not allowed", ref)
            if qty > sellable:
                return self._reject(req, now, f"only {sellable} of {total} shares are settled and free to sell (T+2.5)", ref)
        else:
            last = self.con.execute("SELECT daily_return FROM nav_history ORDER BY date DESC LIMIT 1").fetchone()
            if last and last[0] is not None and last[0] <= -c["max_daily_drawdown"]:
                return self._reject(req, now, f"daily drawdown stop: last session NAV fell {last[0]:.1%}, new buys are blocked for this session", ref)
            worst = vn.buy_cost(round(qty * (price if price is not None else hi) * K), c["buy_fee"])[1]
            if worst > acct.buying_power:
                return self._reject(req, now, f"insufficient buying power: need {worst:,} VND, have {acct.buying_power:,}", ref)
            if acct.cash_total - sum(self._worst_cost(o) for o in self._open_orders(side="BUY")) - worst < c["cash_reserve_floor"] * acct.nav:
                return self._reject(req, now, f"cash reserve floor: the order would leave less than {c['cash_reserve_floor']:.0%} of NAV in cash", ref)
            held = next((p.market_value for p in self.get_positions() if p.symbol == req.symbol), 0)
            queued = sum(self._worst_cost(o) for o in self._open_orders(req.symbol, "BUY"))
            if (held + queued + worst) > c["max_position_weight"] * acct.nav:
                return self._reject(req, now, f"position limit: {req.symbol} would exceed {c['max_position_weight']:.0%} of NAV", ref)
        oid = self._new_id(now)
        self.con.execute("INSERT INTO orders (order_id, created_at, trade_date, symbol, side, order_type, quantity, limit_price, ref_price, status, tag) VALUES (?,?,?,?,?,?,?,?,?,'NEW',?)",
                         (oid, now.isoformat(), now.date().isoformat(), req.symbol, req.side, req.order_type, qty, price, ref, req.tag))
        self.con.commit()
        return OrderResult(oid, "NEW", None, qty, price)

    def cancel_order(self, order_id):
        r = self.con.execute("SELECT status FROM orders WHERE order_id=?", (order_id,)).fetchone()
        if r is None:
            return OrderResult(order_id, "REJECTED", "unknown order")
        if r[0] != "NEW":
            return OrderResult(order_id, r[0], "only orders that are still open can be cancelled")
        self.con.execute("UPDATE orders SET status='CANCELLED' WHERE order_id=?", (order_id,))
        self.con.commit()
        return OrderResult(order_id, "CANCELLED")

    def get_order_status(self, order_id):
        r = self.con.execute("SELECT * FROM orders WHERE order_id=?", (order_id,)).fetchone()
        if r is None:
            raise KeyError(order_id)
        return dict(r)

    def get_trade_history(self, since=None):
        q, args = "SELECT order_id, trade_date, symbol, side, quantity, price, gross, fee, tax, slippage_cost, realized_pnl FROM fills", []
        if since:
            q, args = q + " WHERE trade_date >= ?", [str(since)]
        return [Fill(*r) for r in self.con.execute(q + " ORDER BY id", args)]

    # ---- matching and valuation (called after the session's bar is known)
    def _violation(self, now, kind, detail):
        self.con.execute("INSERT INTO rule_violations (ts, kind, detail) VALUES (?,?,?)", (now.isoformat(), kind, detail))

    def violations(self):
        return [dict(r) for r in self.con.execute("SELECT * FROM rule_violations ORDER BY id")]

    def match_session(self, trade_date):
        """Match every open order of `trade_date` against that session's bar. Returns the list of fills."""
        day, c, out = str(trade_date), self.cfg, []
        d = dt.date.fromisoformat(day)
        for o in [o for o in self._open_orders() if o["trade_date"] <= day]:
            if o["trade_date"] < day:                                  # a day order left over from an earlier session can never fill later
                self.con.execute("UPDATE orders SET status='EXPIRED', reason='not matched on its session' WHERE order_id=?", (o["order_id"],))
                continue
            bar, ex = self.md.bar(o["symbol"], day), self.md.exchange(o["symbol"])
            if bar is None or not bar["volume"]:
                self.con.execute("UPDATE orders SET status='EXPIRED', reason='symbol did not trade this session' WHERE order_id=?", (o["order_id"],))
                continue
            lo, hi = vn.limits(o["ref_price"], ex)
            buy, price, slip = o["side"] == "BUY", None, 0.0
            if o["order_type"] == "LO":
                if (buy and bar["low"] <= o["limit_price"] + 1e-9) or (not buy and bar["high"] >= o["limit_price"] - 1e-9):
                    price = o["limit_price"]
            else:
                base = bar["close"] if o["order_type"] == "ATC" else bar["open"]
                if base is not None:
                    bps = vn.slippage_bps(o["quantity"], self.md.avg_volume(o["symbol"], vn.prev_trading_day(d, self.holidays, self.sessions), 20),
                                          c["slippage_base_bps"], c["slippage_impact_bps"], c["slippage_cap_bps"])
                    raw = base * (1 + bps / 1e4) if buy else base * (1 - bps / 1e4)
                    price = min(hi, max(lo, vn.snap(raw, ex, down=not buy)))      # adverse rounding, but never outside the day's band
                    slip = abs(price - base)
            cap = vn.round_lot(c["max_participation"] * bar["volume"])
            qty = min(o["quantity"], cap)
            if price is None or qty <= 0:
                why = "price not reached" if price is None and o["order_type"] == "LO" else "no open price in the data source" if price is None else "session volume too thin"
                self.con.execute("UPDATE orders SET status='EXPIRED', reason=? WHERE order_id=?", (why, o["order_id"]))
                continue
            ts = dt.datetime.combine(d, vn.ATC[1] if o["order_type"] == "ATC" else max(dt.time.fromisoformat(o["created_at"][11:19]), vn.ATO[1]))
            out.append(self._fill(o, qty, price, slip, ts))
            done = qty == o["quantity"]
            self.con.execute("UPDATE orders SET status=?, filled_qty=?, avg_price=?, reason=? WHERE order_id=?",
                             ("FILLED" if done else "PARTIAL", qty, price, None if done else "partly filled: capped by session volume; the rest expired", o["order_id"]))
        self.con.commit()
        return out

    def _fill(self, o, qty, price, slip, ts):
        c, gross, day = self.cfg, round(qty * price * K), dt.date.fromisoformat(o["trade_date"])
        if not (vn.limits(o["ref_price"], self.md.exchange(o["symbol"]))[0] - 1e-9 <= price <= vn.limits(o["ref_price"], self.md.exchange(o["symbol"]))[1] + 1e-9):
            self._violation(ts, "PRICE_BAND", f"{o['order_id']} filled at {price} outside the band")
        if qty % vn.LOT:
            self._violation(ts, "LOT", f"{o['order_id']} filled {qty} shares")
        if o["side"] == "BUY":
            fee, total = vn.buy_cost(gross, c["buy_fee"])
            self.con.execute("INSERT INTO cash_ledger (ts, kind, amount, settle_at, order_id) VALUES (?, 'BUY', ?, ?, ?)", (ts.isoformat(), -total, ts.isoformat(), o["order_id"]))
            self.con.execute("INSERT INTO lots (symbol, quantity, remaining, price, buy_fee, trade_date, settle_at, order_id) VALUES (?,?,?,?,?,?,?,?)",
                             (o["symbol"], qty, qty, price, fee, o["trade_date"], vn.shares_settle_at(day, self.holidays, self.sessions).isoformat(), o["order_id"]))
            tax, realized, cost = 0, None, None
            if self._cash(ts)[0] < 0:
                self._violation(ts, "NEGATIVE_CASH", o["order_id"])
        else:
            fee, tax, net = vn.sell_proceeds(gross, c["sell_fee"], c["sell_tax"])
            need, cost = qty, 0.0
            for lot in self.con.execute("SELECT * FROM lots WHERE symbol=? AND remaining > 0 AND settle_at <= ? ORDER BY trade_date, id", (o["symbol"], o["created_at"])).fetchall():
                take = min(need, lot["remaining"])
                if take:
                    cost += take * lot["price"] * K + lot["buy_fee"] * take / lot["quantity"]
                    self.con.execute("UPDATE lots SET remaining = remaining - ? WHERE id=?", (take, lot["id"]))
                    need -= take
            if need:
                self._violation(ts, "OVERSELL", f"{o['order_id']} sold {need} shares that were not settled")
            cost, realized = round(cost), round(net - cost)
            self.con.execute("INSERT INTO cash_ledger (ts, kind, amount, settle_at, order_id) VALUES (?, 'SELL', ?, ?, ?)",
                             (ts.isoformat(), net, vn.cash_settle_at(day, self.holidays, self.sessions).isoformat(), o["order_id"]))
        slip_cost = round(slip * qty * K)
        self.con.execute("INSERT INTO fills (order_id, ts, trade_date, symbol, side, quantity, price, gross, fee, tax, slippage_cost, realized_pnl, cost_basis) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (o["order_id"], ts.isoformat(), o["trade_date"], o["symbol"], o["side"], qty, price, gross, fee, tax, slip_cost, realized, cost))
        return Fill(o["order_id"], o["trade_date"], o["symbol"], o["side"], qty, price, gross, fee, tax, slip_cost, realized)

    def mark_to_market(self, date):
        """Record the end-of-day NAV for `date` (positions at that session's close) with the VN-Index close as benchmark."""
        day = str(date)
        cash, mv = self._cash(dt.datetime.combine(dt.date.fromisoformat(day), dt.time(23, 59)))[0], 0
        for sym, qty in self.con.execute("SELECT symbol, sum(remaining) FROM lots GROUP BY symbol HAVING sum(remaining) > 0"):
            price = self.md.last_close(sym, day)[1]
            mv += round(qty * (price or 0) * K)
        nav = cash + mv
        prev = self.con.execute("SELECT nav FROM nav_history WHERE date < ? ORDER BY date DESC LIMIT 1", (day,)).fetchone()
        base = prev[0] if prev else int(self.con.execute("SELECT value FROM meta WHERE key='starting_nav'").fetchone()[0])
        bench = self.md.index_close(day)
        self.con.execute("INSERT INTO nav_history VALUES (?,?,?,?,?,?) ON CONFLICT(date) DO UPDATE SET nav=excluded.nav, cash=excluded.cash, market_value=excluded.market_value, "
                         "benchmark=excluded.benchmark, daily_return=excluded.daily_return", (day, nav, cash, mv, bench[1] if bench[0] == day else None, nav / base - 1 if base else None))
        self.con.commit()
        return {"date": day, "nav": nav, "cash": cash, "market_value": mv, "daily_return": nav / base - 1 if base else None, "benchmark": bench[1] if bench[0] == day else None}

    def first_buy_date(self, symbol):
        r = self.con.execute("SELECT min(trade_date) FROM lots WHERE symbol=? AND remaining > 0", (symbol,)).fetchone()
        return r[0]

    def orders_on(self, trade_date):
        return [dict(r) for r in self.con.execute("SELECT * FROM orders WHERE trade_date=? ORDER BY created_at, order_id", (str(trade_date),))]

    def nav_history(self, since=None):
        return [dict(r) for r in self.con.execute("SELECT * FROM nav_history WHERE date >= ? ORDER BY date", (str(since or "0000"),))]
