"""Worker của V4.3: chạy chuỗi agent của v42 trên CSDL của worktree này (tên mô-đun riêng để START/STOP nhận đúng tiến trình).

  python -m v43.worker [--interval 30]
Khác V4.2 ở hai chỗ (G43-12): agent Portfolio và dấu vân tay dữ liệu đọc cả sổ giao dịch V4.3.
Lệnh BÁN chỉ nằm trong bảng ledger; nếu chỉ đọc bảng positions như V4.2 thì agent vẫn tính cả cổ đã bán.
"""
import sqlite3
import sys

from v42 import agents as ag, worker as w42

from . import book, db  # noqa: F401  (db: đăng ký các trường kế hoạch của V4.3)


def holdings(ctx):
    """Vị thế còn lại tới ngày ctx.asof theo sổ V4.3 (FIFO, đã trừ lệnh bán). Đơn vị như V4.2: giá vốn bằng nghìn đồng."""
    con = ctx.con
    try:
        lots, events = book._load(con)
    except sqlite3.OperationalError:                        # CSDL chưa có bảng ledger: không có lệnh bán nào
        return ag.Portfolio.v42_holdings(ctx)
    out = {}
    for l in book.replay(lots, events, book.sessions(con), upto=ctx.asof)["lots"]:
        if l["left"]:
            o = out.setdefault(l["symbol"], {"symbol": l["symbol"], "quantity": 0, "cost": 0.0})
            o["quantity"] += l["left"]
            o["cost"] += l["left"] * l["buy_price"]
    for o in out.values():
        r = con.execute("SELECT close FROM prices WHERE symbol=? AND date<=? ORDER BY date DESC LIMIT 1", (o["symbol"], ctx.asof)).fetchone()
        o["last"] = r and r[0]
    return list(out.values())


def fingerprint(con):
    """Thêm số dòng sổ giao dịch, để một lệnh bán mới cũng làm chuỗi agent chạy lại."""
    try:
        n = con.execute("SELECT count(*) FROM ledger").fetchone()[0]
    except sqlite3.OperationalError:
        n = 0
    return _fingerprint(con) + [n]


if not hasattr(ag.Portfolio, "v42_holdings"):
    ag.Portfolio.v42_holdings = ag.Portfolio.holdings
    ag.Portfolio.holdings = staticmethod(holdings)
    _fingerprint, w42.fingerprint = w42.fingerprint, fingerprint

if __name__ == "__main__":
    sys.exit(w42.main())
