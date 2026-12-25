"""Sổ đầu tư MÔ PHỎNG: tiền mặt, giao dịch, lãi/lỗ đã và chưa thực hiện, có phí môi giới, thuế bán và chu kỳ T+2.

Đơn vị: giá cổ phiếu là nghìn đồng (như bảng giá), mọi khoản tiền là đồng.
Bảng `ledger` chỉ ghi thêm. Lô mở đầu (nằm sẵn trong `positions`, không có dòng BUY) được coi là vốn góp bằng cổ phiếu tại giá mua.
Hằng đẳng thức được test: NAV - vốn góp ròng = lãi/lỗ đã thực hiện + lãi/lỗ chưa thực hiện.
Không có lệnh thật: mọi giao dịch là do người dùng tự ghi.
"""
import bisect
import contextlib
import math
import threading

from v4 import core
from v41 import store as s41

from . import rules

DDL = """
CREATE TABLE IF NOT EXISTS ledger (id INTEGER PRIMARY KEY, book TEXT NOT NULL DEFAULT 'SIM', kind TEXT NOT NULL CHECK (kind IN ('DEPOSIT', 'WITHDRAW', 'BUY', 'SELL')),
  trade_date TEXT NOT NULL, symbol TEXT, quantity INTEGER, price REAL, amount INTEGER NOT NULL CHECK (amount > 0), fee INTEGER NOT NULL DEFAULT 0, tax INTEGER NOT NULL DEFAULT 0,
  lot_id TEXT, note TEXT, created_at TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS ledger_update BEFORE UPDATE ON ledger BEGIN SELECT RAISE(ABORT, 'ledger: chi duoc ghi them'); END;
CREATE TRIGGER IF NOT EXISTS ledger_delete BEFORE DELETE ON ledger BEGIN SELECT RAISE(ABORT, 'ledger: chi duoc ghi them'); END;
CREATE TABLE IF NOT EXISTS watchlist (symbol TEXT PRIMARY KEY, added_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL);
"""
K = 1000                                                    # nghìn đồng -> đồng
LOCK = threading.RLock()                                    # trong một tiến trình, các lần ghi sổ chạy lần lượt (G43-01)


@contextlib.contextmanager
def _writing(con):
    """Kiểm tra và ghi nằm trong MỘT giao dịch CSDL giữ khóa ghi từ đầu: hai lệnh cùng lúc không thể cùng qua bước kiểm tra, và lỗi giữa chừng không để lại gì."""
    with LOCK:
        con.execute("BEGIN IMMEDIATE")
        try:
            yield
            con.commit()
        except BaseException:
            con.rollback()
            raise


def fee_rate(con):
    r = con.execute("SELECT value FROM settings WHERE key='fee_rate'").fetchone()
    return float(r[0]) if r else rules.DEFAULT_FEE


def set_fee_rate(con, rate):
    rate = float(rate)
    if not math.isfinite(rate) or not 0 <= rate <= 0.01:
        raise ValueError("phí môi giới phải từ 0% đến 1%")
    con.execute("INSERT INTO settings VALUES ('fee_rate', ?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at", (repr(rate), s41.stamp()))
    con.commit()
    return rate


def sessions(con):
    return [r[0] for r in con.execute("SELECT DISTINCT date FROM prices ORDER BY date")]


def _load(con):
    fees = {r["lot_id"]: r["fee"] for r in con.execute("SELECT lot_id, fee FROM ledger WHERE kind='BUY'")}
    lots = [dict(r) | {"fee": fees.get(r["lot_id"], 0), "opening": r["lot_id"] not in fees}
            for r in con.execute("SELECT lot_id, symbol, quantity, buy_price, buy_date FROM positions WHERE book='SIM' ORDER BY buy_date, lot_id")]
    return lots, [dict(r) for r in con.execute("SELECT * FROM ledger WHERE book='SIM' ORDER BY trade_date, id")]


def replay(lots, events, days, upto=None):
    """Chạy lại sổ theo thứ tự thời gian tới hết ngày `upto`. Báo ValueError nếu có lúc tiền âm hoặc bán quá số cổ đã về tài khoản."""
    at = lambda d: bisect.bisect_left(days, d)             # ngày không có phiên (nghỉ lễ, trước dữ liệu) tính như phiên kế tiếp (G43-16)
    lots = [l | {"left": l["quantity"]} for l in lots if upto is None or l["buy_date"] <= upto]
    opening = sum(l["quantity"] * l["buy_price"] * K for l in lots if l["opening"])
    s = {"cash": 0, "contributed": opening, "gross_in": opening, "realized": 0, "fees": 0, "taxes": 0, "lots": lots, "closed": [], "unsettled": []}
    for e in events:
        if upto is not None and e["trade_date"] > upto:
            break
        if e["kind"] == "DEPOSIT":
            s["cash"] += e["amount"]
            s["contributed"] += e["amount"]
            s["gross_in"] += e["amount"]
        elif e["kind"] == "WITHDRAW":
            # G43-02: tiền bán cổ phiếu về sau 2 phiên. Trong lúc chờ vẫn dùng mua được (sức mua), nhưng chưa rút được.
            waiting = sum(n for i, n in s["unsettled"] if at(e["trade_date"]) - i < rules.SETTLE_SESSIONS)
            if waiting and s["cash"] - waiting < e["amount"] - 0.5:
                raise ValueError(f"ngày {e['trade_date']}: chỉ rút được {max(0, round(s['cash'] - waiting)):,} đ; {round(waiting):,} đ tiền bán cổ phiếu chưa về tài khoản (T+2)")
            s["cash"] -= e["amount"]
            s["contributed"] -= e["amount"]
        elif e["kind"] == "BUY":
            s["cash"] -= e["amount"] + e["fee"]
            s["fees"] += e["fee"]
        else:
            need, cost = e["quantity"], 0.0
            for l in lots:
                if need and l["symbol"] == e["symbol"] and l["left"] and at(e["trade_date"]) - at(l["buy_date"]) >= rules.SETTLE_SESSIONS:
                    take = min(need, l["left"])
                    cost += take * l["buy_price"] * K + l["fee"] * take / l["quantity"]
                    l["left"] -= take
                    need -= take
            if need:
                raise ValueError(f"ngày {e['trade_date']}: bán {e['quantity']} {e['symbol']} nhưng số cổ đã về tài khoản (T+2) thiếu {need}")
            net = e["amount"] - e["fee"] - e["tax"]
            s["cash"] += net
            s["unsettled"].append((at(e["trade_date"]), net))
            s["realized"] += net - cost
            s["fees"] += e["fee"]
            s["taxes"] += e["tax"]
            s["closed"].append({"date": e["trade_date"], "symbol": e["symbol"], "quantity": e["quantity"], "price": e["price"], "cost": round(cost), "net": net, "pnl": round(net - cost)})
        if s["cash"] < -0.5:
            raise ValueError(f"ngày {e['trade_date']}: tiền mặt âm {round(s['cash']):,} đ")
    return s


def summary(con):
    """Toàn bộ trạng thái sổ: tổng hợp, từng vị thế, đường giá trị tài sản, sổ giao dịch."""
    lots, events = _load(con)
    days = sessions(con)
    last, rate = (days[-1] if days else None), fee_rate(con)
    s = replay(lots, events, days)
    at, rows = (lambda d: bisect.bisect_left(days, d)), []
    for sym in sorted({l["symbol"] for l in s["lots"] if l["left"]}):
        mine = [l for l in s["lots"] if l["symbol"] == sym and l["left"]]
        qty, cost = sum(l["left"] for l in mine), sum(l["left"] * l["buy_price"] * K + l["fee"] * l["left"] / l["quantity"] for l in mine)
        px = [tuple(r) for r in con.execute("SELECT date, close FROM prices WHERE symbol=? ORDER BY date DESC LIMIT 2", (sym,))]
        price, pdate, ref = (px[0][1], px[0][0], px[1][1] if len(px) > 1 else None) if px else (None, None, None)
        priced = price is not None
        value = qty * price * K if priced else cost            # G43-06: thiếu giá thì ghi theo giá vốn (lãi/lỗ 0), không coi như mất trắng; mã được nêu trong missing_price
        today = bool(priced and ref and pdate == last)         # mã không có giá phiên mới nhất thì không có thay đổi trong phiên
        sellable = sum(l["left"] for l in mine if last and at(last) - at(l["buy_date"]) >= rules.SETTLE_SESSIONS)
        fee, tax = rules.sell_costs(value, rate) if priced else (0, 0)
        # cổ mua ngay trong phiên mới nhất: lãi/lỗ trong phiên tính từ giá mua, không phải từ giá tham chiếu
        day = round(sum(l["left"] * (price - (l["buy_price"] if l["buy_date"] == last and not l["opening"] else ref)) for l in mine) * K) if today else None
        ex = rules.exchange(sym)
        rows.append({"symbol": sym, "exchange": ex, "sector": s41.SECTOR.get(sym, "Khác"), "quantity": qty, "sellable": sellable, "pending": qty - sellable, "lots": len(mine),
                     "first_buy": min(l["buy_date"] for l in mine), "avg_price": cost / qty / K, "cost": round(cost), "price": price, "price_date": pdate, "ref": ref,
                     "color": rules.color(price, ref, ex) if today else "REF", "day_change": price / ref - 1 if today else None, "day_pnl": day,
                     "value": round(value), "unrealized": round(value - cost), "unrealized_pct": value / cost - 1 if priced and cost else None, "exit_costs": fee + tax,
                     "unrealized_net": round(value - cost - fee - tax), "priced": priced})
    mv, cost = sum(r["value"] or 0 for r in rows), sum(r["cost"] for r in rows)
    nav = s["cash"] + mv
    for r in rows:
        r["weight"] = r["value"] / nav if r["value"] and nav else None
    pending = sum(e["amount"] - e["fee"] - e["tax"] for e in events if e["kind"] == "SELL" and last and at(last) - at(e["trade_date"]) < rules.SETTLE_SESSIONS)
    starts = [l["buy_date"] for l in lots if l["opening"]] + [e["trade_date"] for e in events if e["kind"] == "DEPOSIT"]
    day_pnl = sum(r["day_pnl"] or 0 for r in rows)
    by_sector = [{"name": name, "value": v, "weight": v / nav if nav else None, "positions": n}
                 for name in sorted({r["sector"] for r in rows}) for v, n in [(sum(r["value"] or 0 for r in rows if r["sector"] == name), sum(r["sector"] == name for r in rows))]]
    total = {"nav": round(nav), "cash": round(s["cash"]), "cash_pending": round(pending), "cash_available": max(0, round(s["cash"] - pending)), "invested": round(cost), "market_value": round(mv),
             "realized": round(s["realized"]), "realized_pct": s["realized"] / s["gross_in"] if s["gross_in"] else None,
             "unrealized": round(mv - cost), "unrealized_pct": mv / cost - 1 if cost else None, "unrealized_net": sum(r["unrealized_net"] or 0 for r in rows),
             "fees_paid": round(s["fees"]), "taxes_paid": round(s["taxes"]), "contributed": round(s["contributed"]), "contributed_gross": round(s["gross_in"]),
             # G43-05: chia cho TỔNG vốn đã góp (không trừ tiền rút), nên rút vốn hay rút lãi không làm đổi dấu hoặc thổi phồng tỷ suất
             "cum_return": (nav - s["contributed"]) / s["gross_in"] if s["gross_in"] else None, "baseline_date": min(starts) if starts else None,
             "day_pnl": day_pnl, "day_pct": day_pnl / (nav - day_pnl) if nav - day_pnl else None, "price_date": last, "fee_rate": rate, "sell_tax": rules.SELL_TAX,
             "positions": len(rows), "missing_price": [r["symbol"] for r in rows if r["price"] is None]}
    return {"summary": total, "holdings": rows, "by_sector": by_sector, "closed": s["closed"][::-1], "curve": curve(con, lots, events, days, total["baseline_date"]),
            "ledger": [e | {"net": (e["amount"] - e["fee"] - e["tax"]) if e["kind"] == "SELL" else (e["amount"] + e["fee"]) if e["kind"] == "BUY" else e["amount"]} for e in events[::-1]],
            "opening_lots": [{k: l[k] for k in ("lot_id", "symbol", "quantity", "buy_price", "buy_date")} for l in lots if l["opening"]]}


def curve(con, lots, events, days, start, limit=750):
    """Giá trị tài sản ròng cuối mỗi phiên từ ngày gốc: tiền mặt + cổ phiếu theo giá đóng cửa của phiên đó."""
    if not start:
        return []
    span = [d for d in days if d >= start][-limit:]
    syms = sorted({l["symbol"] for l in lots})
    close = {}
    for sym in syms:
        first = span[0] if span else start
        last = (con.execute("SELECT close FROM prices WHERE symbol=? AND date<? ORDER BY date DESC LIMIT 1", (sym, first)).fetchone() or [None])[0]      # G43-20: lấy giá gần nhất trước khoảng vẽ
        have = dict(con.execute("SELECT date, close FROM prices WHERE symbol=? AND date>=?", (sym, first)))
        for d in span:
            last = have.get(d, last)
            close[sym, d] = last
    out = []
    for d in span:
        s = replay(lots, events, days, upto=d)
        mv = sum(l["left"] * (close.get((l["symbol"], d)) or l["buy_price"]) * K for l in s["lots"])
        out.append({"date": d, "nav": round(s["cash"] + mv), "contributed": round(s["contributed"])})
    return out


def _check(con, event):
    """Thử thêm một dòng vào sổ: chạy lại toàn bộ để chắc chắn không lúc nào tiền âm hay bán quá số cổ."""
    lots, events = _load(con)
    if event["kind"] == "BUY":
        lots = sorted(lots + [{"lot_id": event["lot_id"], "symbol": event["symbol"], "quantity": event["quantity"], "buy_price": event["price"], "buy_date": event["trade_date"],
                               "fee": event["fee"], "opening": False}], key=lambda l: (l["buy_date"], l["lot_id"]))
    events = sorted(events + [event | {"id": 10 ** 12}], key=lambda e: (e["trade_date"], e["id"]))
    replay(lots, events, sessions(con))


def _insert(con, e):
    con.execute("INSERT INTO ledger (book, kind, trade_date, symbol, quantity, price, amount, fee, tax, lot_id, note, created_at) VALUES ('SIM', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (e["kind"], e["trade_date"], e.get("symbol"), e.get("quantity"), e.get("price"), e["amount"], e.get("fee", 0), e.get("tax", 0), e.get("lot_id"), e.get("note"), s41.stamp()))
    con.commit()


def _day(con, value):
    day = core.dt.date.fromisoformat(str(value).strip()).isoformat()
    if not con.execute("SELECT 1 FROM prices WHERE date=? LIMIT 1", (day,)).fetchone():
        raise ValueError(f"{day} không phải phiên giao dịch có trong dữ liệu")
    return day


def cash(con, kind, amount, date, note=None):
    """Nạp hoặc rút tiền mô phỏng."""
    if kind not in ("DEPOSIT", "WITHDRAW"):
        raise ValueError("loại giao dịch tiền phải là DEPOSIT hoặc WITHDRAW")
    amount = float(amount)
    if not math.isfinite(amount) or amount <= 0 or amount != int(amount) or amount > 10 ** 13:
        raise ValueError("số tiền phải là số nguyên dương (đồng)")
    e = {"kind": kind, "trade_date": _day(con, date), "amount": int(amount), "fee": 0, "tax": 0, "note": str(note or "")[:200] or None}
    with _writing(con):
        _check(con, e)
        _insert(con, e)
    return e


def trade(con, side, symbol, quantity, price, date, note=None):
    """Ghi một lệnh mua hoặc bán MÔ PHỎNG đã khớp. Kiểm tra: lô chẵn, giá nằm trong khoảng thấp nhất-cao nhất của phiên, đủ tiền, đủ cổ đã về."""
    sym, day = core._symbol(symbol), _day(con, date)
    if side not in ("BUY", "SELL"):
        raise ValueError("lệnh phải là BUY hoặc SELL")
    q, p = float(quantity), float(price)
    if not math.isfinite(q) or q <= 0 or q != int(q):
        raise ValueError("số lượng phải là số nguyên dương")
    q = int(q)
    bar = con.execute("SELECT p.close, b.high, b.low FROM prices p LEFT JOIN bars b ON b.symbol=p.symbol AND b.date=p.date WHERE p.symbol=? AND p.date=?", (sym, day)).fetchone()
    if not bar:
        raise ValueError(f"{sym} không có giá ngày {day}")
    lo, hi = (bar["low"], bar["high"]) if bar["high"] is not None and bar["low"] is not None else (bar["close"], bar["close"])
    if not math.isfinite(p) or not lo - 1e-9 <= p <= hi + 1e-9:
        raise ValueError(f"giá {p:g} nằm ngoài khoảng giao dịch của {sym} ngày {day} ({lo:g} đến {hi:g} nghìn đồng)")
    with _writing(con):                                     # G43-01: từ đây tới khi ghi xong là một giao dịch CSDL giữ khóa ghi
        held = sum(l["left"] for l in replay(*_load(con), sessions(con), upto=day)["lots"] if l["symbol"] == sym)      # số cổ tính tới ngày giao dịch (G43-16)
        if q % rules.LOT and not (side == "SELL" and q == held):
            raise ValueError(f"số lượng phải là bội số của lô chẵn {rules.LOT} cổ (bán hết phần lẻ còn lại thì được)")
        amount, rate = round(q * p * K), fee_rate(con)
        e = {"kind": side, "trade_date": day, "symbol": sym, "quantity": q, "price": p, "amount": amount, "fee": round(amount * rate), "tax": 0, "note": str(note or "")[:200] or None}
        if side == "SELL":
            e["fee"], e["tax"] = rules.sell_costs(amount, rate)
        else:                                                   # mã lô lấy số thứ tự trong lúc đang giữ khóa ghi nên không trùng
            e["lot_id"] = f"sim-{sym}-{day}-{con.execute('SELECT count(*) FROM positions').fetchone()[0] + 1}"
        _check(con, e)
        if side == "BUY":                                       # lô mua và dòng sổ được commit cùng nhau; lỗi ở bước nào cũng hoàn tác cả hai
            con.execute("INSERT INTO positions VALUES ('SIM', ?, ?, ?, ?, ?)", (e["lot_id"], sym, q, p, day))
        _insert(con, e)
    return e


def watch(con, symbol, on=True):
    sym = core._symbol(symbol)
    if on:
        if not con.execute("SELECT 1 FROM prices WHERE symbol=? LIMIT 1", (sym,)).fetchone():
            raise ValueError(f"{sym} không có trong dữ liệu giá")
        con.execute("INSERT OR IGNORE INTO watchlist VALUES (?, ?)", (sym, s41.stamp()))
    else:
        con.execute("DELETE FROM watchlist WHERE symbol=?", (sym,))
    con.commit()
    return watchlist(con)


def watchlist(con):
    return [r[0] for r in con.execute("SELECT symbol FROM watchlist ORDER BY symbol")]
