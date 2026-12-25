"""Danh mục đầu tư: phân loại ngắn hạn / dài hạn, kế hoạch và ghi chú của người dùng.

Ba loại thông tin không bao giờ trộn vào nhau:
  facts : tính từ sổ vị thế và giá trong CSDL (số lượng, giá vốn, giá đóng cửa gần nhất, lãi/lỗ)
  ai    : output của các agent ở lượt chạy đạt kiểm định gần nhất
  user  : kế hoạch và ghi chú do người dùng nhập; hệ thống không tự điền
Mỗi lần lưu kế hoạch là một phiên bản mới; ghi chú chỉ ghi thêm. Chỉ sổ MÔ PHỎNG (book SIM): không có lệnh thật.
"""
import json
import math

from v4 import core
from v41 import store as s41

DDL = """
CREATE TABLE IF NOT EXISTS investment_plan (id INTEGER PRIMARY KEY, book TEXT NOT NULL, symbol TEXT NOT NULL, strategy TEXT NOT NULL CHECK (strategy IN ('SHORT', 'LONG')),
  fields TEXT NOT NULL, saved_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS investment_note (id INTEGER PRIMARY KEY, book TEXT NOT NULL, symbol TEXT NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL, created_at TEXT NOT NULL);
""" + "".join(f"CREATE TRIGGER IF NOT EXISTS {t}_{op.lower()} BEFORE {op} ON {t} BEGIN SELECT RAISE(ABORT, '{t}: chi duoc ghi them'); END;\n"
              for t in ("investment_plan", "investment_note") for op in ("UPDATE", "DELETE"))

TEXT, NUMBER, DATE, CHOICE = "text", "number", "date", "choice"
RISK = ("Thấp", "Vừa", "Cao")
FIELDS = {   # (khóa, nhãn, kiểu)
    "SHORT": [("thesis", "Luận điểm đầu tư", TEXT), ("holding_period", "Thời gian nắm giữ dự kiến", TEXT), ("risk_level", "Mức rủi ro (tự đánh giá)", CHOICE),
              ("target_price", "Giá mục tiêu", NUMBER), ("stop_loss", "Giá cắt lỗ", NUMBER), ("exit_conditions", "Điều kiện thoát", TEXT), ("last_review", "Ngày xem lại gần nhất", DATE)],
    "LONG": [("thesis", "Luận điểm đầu tư dài hạn", TEXT), ("fundamental_assessment", "Đánh giá cơ bản", TEXT), ("business_quality", "Chất lượng doanh nghiệp", TEXT),
             ("growth_potential", "Tiềm năng tăng trưởng", TEXT), ("valuation", "Định giá", TEXT), ("dividend", "Cổ tức", TEXT), ("risk_factors", "Rủi ro dài hạn", TEXT),
             ("review_schedule", "Lịch xem lại", TEXT)],
}
NOTE_KINDS = {"ly_do_mua": "Lý do mua", "gia_thuyet": "Giả thuyết đầu tư", "dieu_kien_sai": "Điều kiện khiến giả thuyết sai", "du_lieu_theo_doi": "Dữ liệu cần theo dõi",
              "mua_them": "Kế hoạch mua thêm", "thoai_von": "Kế hoạch thoái vốn", "khac": "Khác"}
MAX_TEXT = 2000


def _held(con, symbol):
    s = core._symbol(symbol)
    if not con.execute("SELECT 1 FROM positions WHERE book='SIM' AND symbol=?", (s,)).fetchone():
        raise ValueError(f"{s} không có trong sổ mô phỏng")
    return s


def save_plan(con, symbol, strategy, fields):
    """Lưu một phiên bản kế hoạch mới. Trường để trống thì bỏ qua; không tự điền gì."""
    s = _held(con, symbol)
    if strategy not in FIELDS:
        raise ValueError("strategy phải là SHORT hoặc LONG")
    clean = {}
    for key, label, kind in FIELDS[strategy]:
        v = (fields or {}).get(key)
        if v is None or str(v).strip() == "":
            continue
        if kind == NUMBER:
            x = float(v)
            if not math.isfinite(x) or x <= 0:
                raise ValueError(f"{label}: phải là số dương")
            clean[key] = x
        elif kind == DATE:
            d = core.dt.date.fromisoformat(str(v).strip())
            if d > core.now_ict().date():
                raise ValueError(f"{label}: không được ở tương lai")
            clean[key] = d.isoformat()
        elif kind == CHOICE:
            if v not in RISK:
                raise ValueError(f"{label}: phải là một trong {', '.join(RISK)}")
            clean[key] = v
        else:
            if len(str(v)) > MAX_TEXT:
                raise ValueError(f"{label}: tối đa {MAX_TEXT} ký tự")
            clean[key] = str(v).strip()
    unknown = set(fields or {}) - {k for k, *_ in FIELDS[strategy]}
    if unknown:
        raise ValueError(f"trường không hợp lệ: {', '.join(sorted(unknown))}")
    con.execute("INSERT INTO investment_plan (book, symbol, strategy, fields, saved_at) VALUES ('SIM', ?, ?, ?, ?)", (s, strategy, json.dumps(clean, ensure_ascii=False), s41.stamp()))
    con.commit()
    return plan(con, s)


def add_note(con, symbol, kind, text):
    s, text = _held(con, symbol), str(text or "").strip()
    if kind not in NOTE_KINDS:
        raise ValueError("loại ghi chú không hợp lệ")
    if not text or len(text) > MAX_TEXT:
        raise ValueError(f"ghi chú phải có nội dung, tối đa {MAX_TEXT} ký tự")
    con.execute("INSERT INTO investment_note (book, symbol, kind, text, created_at) VALUES ('SIM', ?, ?, ?, ?)", (s, kind, text, s41.stamp()))
    con.commit()
    return notes(con, s)


def add_lot(con, symbol, quantity, buy_price, buy_date):
    """Thêm một lô mua MÔ PHỎNG. Mã phải có giá trong CSDL và ngày mua phải là một phiên có giá."""
    s = core._symbol(symbol)
    day = core.dt.date.fromisoformat(str(buy_date).strip()).isoformat()
    if not con.execute("SELECT 1 FROM prices WHERE symbol=? AND date=?", (s, day)).fetchone():
        raise ValueError(f"{s} không có giá ngày {day} trong CSDL")
    n = con.execute("SELECT count(*) FROM positions WHERE book='SIM'").fetchone()[0]
    lot = f"sim-{s}-{day}-{n + 1}"
    r = core.import_positions(con, [{"book": "SIM", "lot_id": lot, "symbol": s, "quantity": quantity, "buy_price": buy_price, "buy_date": day}])
    if r["errors"] or not r["added"]:
        raise ValueError("; ".join(r["errors"] + r["conflicts"]) or "không thêm được lô")
    return lot


def plan(con, symbol):
    r = con.execute("SELECT * FROM investment_plan WHERE book='SIM' AND symbol=? ORDER BY id DESC LIMIT 1", (symbol,)).fetchone()
    n = con.execute("SELECT count(*) FROM investment_plan WHERE book='SIM' AND symbol=?", (symbol,)).fetchone()[0]
    return {"strategy": r["strategy"], "fields": json.loads(r["fields"]), "saved_at": r["saved_at"], "versions": n} if r else None


def notes(con, symbol):
    return [dict(r) | {"kind_label": NOTE_KINDS.get(r["kind"], r["kind"])}
            for r in con.execute("SELECT id, kind, text, created_at FROM investment_note WHERE book='SIM' AND symbol=? ORDER BY id DESC", (symbol,))]


def lots(con, symbol=None):
    q = "SELECT lot_id, symbol, quantity, buy_price, buy_date FROM positions WHERE book='SIM'" + (" AND symbol=?" if symbol else "") + " ORDER BY buy_date DESC, lot_id"
    return [dict(r) | {"amount": r["quantity"] * r["buy_price"], "side": "MUA", "book": "SIM"} for r in con.execute(q, (symbol,) if symbol else ())]


def positions(con, ai=None):
    """Mỗi mã một dòng. ai: {mã: {...}} lấy từ output của agent, có thể rỗng."""
    out = []
    for r in con.execute("""SELECT symbol, sum(quantity) quantity, sum(quantity * buy_price) cost, min(buy_date) first_buy, count(*) lots FROM positions
                            WHERE book='SIM' GROUP BY symbol ORDER BY symbol"""):
        px = con.execute("SELECT close, date FROM prices WHERE symbol=? ORDER BY date DESC LIMIT 1", (r["symbol"],)).fetchone()
        prev = con.execute("SELECT close FROM prices WHERE symbol=? ORDER BY date DESC LIMIT 1 OFFSET 1", (r["symbol"],)).fetchone()
        f = {"quantity": r["quantity"], "cost": r["cost"], "avg_price": r["cost"] / r["quantity"], "first_buy": r["first_buy"], "lots": r["lots"],
             "price": px and px["close"], "price_date": px and px["date"], "value": None, "pnl": None, "pnl_pct": None, "day_change_pct": None, "day_pnl": None}
        if px and px["date"] >= r["first_buy"]:
            f |= {"value": r["quantity"] * px["close"], "pnl": r["quantity"] * px["close"] - r["cost"], "pnl_pct": r["quantity"] * px["close"] / r["cost"] - 1}
            if prev:
                f |= {"day_change_pct": px["close"] / prev["close"] - 1, "day_pnl": r["quantity"] * (px["close"] - prev["close"])}
        p = plan(con, r["symbol"])
        out.append({"symbol": r["symbol"], "sector": s41.SECTOR.get(r["symbol"], "Khác"), "book": "SIM", "strategy": p["strategy"] if p else None, "facts": f,
                    "ai": (ai or {}).get(r["symbol"]), "user": p, "notes": con.execute("SELECT count(*) FROM investment_note WHERE book='SIM' AND symbol=?", (r["symbol"],)).fetchone()[0]})
    return out


def summary(rows):
    ok = [r for r in rows if r["facts"]["value"] is not None]
    total = lambda rs, k: sum(r["facts"][k] or 0 for r in rs)
    group = lambda key: [{"name": name, "positions": len(rs), "cost": total(rs, "cost"), "value": total(rs, "value"), "pnl": total(rs, "pnl"),
                          "pnl_pct": total(rs, "value") / total(rs, "cost") - 1 if total(rs, "cost") else None, "weight": total(rs, "value") / total(ok, "value") if total(ok, "value") else None}
                         for name in sorted({key(r) for r in ok}, key=str) for rs in [[r for r in ok if key(r) == name]]]
    cost, value = total(ok, "cost"), total(ok, "value")
    return {"positions": len(rows), "priced": len(ok), "cost": cost, "value": value, "pnl": value - cost, "pnl_pct": value / cost - 1 if cost else None,
            "day_pnl": total(ok, "day_pnl"), "day_pct": total(ok, "day_pnl") / (value - total(ok, "day_pnl")) if value - total(ok, "day_pnl") else None,
            "price_date": max((r["facts"]["price_date"] for r in ok), default=None),
            "by_strategy": group(lambda r: r["strategy"] or "CHUA_PHAN_LOAI"), "by_sector": group(lambda r: r["sector"])}
