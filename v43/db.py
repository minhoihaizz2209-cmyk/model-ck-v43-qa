"""CSDL của V4.3: kho nghiên cứu V4.1 + bảng V4.2 + sổ tiền, watchlist, cài đặt của V4.3 (data/research.db của worktree này)."""
from v42 import db as db42, portfolio

from . import book

DB, RUN = db42.DB, db42.RUN
# Trường kế hoạch thêm của V4.3 (kế hoạch cũ vẫn đọc được vì mọi trường đều không bắt buộc).
EXTRA = {"SHORT": [("entry_conditions", "Điều kiện vào lệnh", portfolio.TEXT), ("key_indicators", "Chỉ báo kỹ thuật chính", portfolio.TEXT)],
         "LONG": [("valuation_multiples", "Bội số định giá (P/E, P/B, EV/EBITDA)", portfolio.TEXT), ("earnings_growth", "Tăng trưởng lợi nhuận", portfolio.TEXT),
                  ("cash_flow_quality", "Chất lượng dòng tiền", portfolio.TEXT), ("moat", "Lợi thế cạnh tranh", portfolio.TEXT)]}
for _k, _fields in EXTRA.items():
    portfolio.FIELDS[_k] += [f for f in _fields if f not in portfolio.FIELDS[_k]]


def open_db(path=DB, kind="RESEARCH"):
    con = db42.open_db(path, kind)
    con.executescript(book.DDL)
    return con
