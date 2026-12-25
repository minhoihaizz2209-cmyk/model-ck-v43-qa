"""Lõi V4: giá, vị thế, dự báo mốc baseline_v1, chốt kết quả và chạy lại lịch sử. Chỉ dùng thư viện chuẩn.

Mỗi file DB mang đúng một nhãn: FACT (dữ liệu thật) hoặc TEST (dữ liệu giả để kiểm thử). Không trộn hai loại.
Công thức baseline_v1 và quy tắc phát hành lấy từ docs/prompts/MASTER_IMPLEMENTATION_PROMPT.txt, Phase 1C.
Giá phải cùng một cơ sở điều chỉnh trong suốt chuỗi; module này không tự điều chỉnh cổ tức hay chia tách.
"""
import csv
import datetime as dt
import hashlib
import json
import math
import re
import sqlite3
import sys
from pathlib import Path
from statistics import stdev

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools" / "quant"))
import forecast_eval as fe  # noqa: E402

ICT = fe.ICT
MODEL = "baseline_v1"
HORIZONS = (1, 5, 10, 20)
MIN_SESSIONS, BAND_WINDOW, PROB_WINDOW = 120, 250, 500
CLOSE_TIME, OPEN_TIME = dt.time(15, 0), dt.time(9, 0)

DDL = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS prices (
  symbol TEXT NOT NULL, date TEXT NOT NULL, close REAL NOT NULL CHECK (close > 0),
  source TEXT NOT NULL, fetched_at TEXT NOT NULL, PRIMARY KEY (symbol, date));
CREATE TABLE IF NOT EXISTS positions (
  book TEXT NOT NULL CHECK (book IN ('REAL', 'SIM')), lot_id TEXT NOT NULL, symbol TEXT NOT NULL,
  quantity INTEGER NOT NULL CHECK (quantity > 0), buy_price REAL NOT NULL CHECK (buy_price > 0),
  buy_date TEXT NOT NULL, PRIMARY KEY (book, lot_id));
"""


def now_ict():
    return dt.datetime.now(ICT)


def holidays():
    path = ROOT / "config" / "calendar.json"
    return set(json.loads(path.read_text(encoding="utf-8"))["holidays"]) if path.exists() else set()


def init(path, kind):
    """Tạo DB nếu chưa có. DB đã mang nhãn khác thì từ chối."""
    if kind not in ("FACT", "TEST", "RESEARCH"):               # RESEARCH: giá thật trong quá khứ, chỉ để thí nghiệm
        raise ValueError("kind phải là FACT, TEST hoặc RESEARCH")
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    fe.init_db(str(path))
    con = connect(path)
    con.executescript(DDL)
    con.execute("INSERT OR IGNORE INTO meta VALUES ('kind', ?)", (kind,))
    con.commit()
    if db_kind(con) != kind:
        con.close()
        raise ValueError(f"DB này mang nhãn khác {kind}")
    return con


def connect(path, readonly=False):
    con = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro" if readonly else str(path), uri=readonly, timeout=10)
    con.row_factory = sqlite3.Row
    return con


def db_kind(con):
    return con.execute("SELECT value FROM meta WHERE key='kind'").fetchone()[0]


# ---------- nhập dữ liệu ----------
def _symbol(v):
    s = str(v).strip().upper()
    if not re.fullmatch(r"[A-Z0-9]{1,12}", s):
        raise ValueError(f"mã không hợp lệ: {v!r}")
    return s


def _date(v, today):
    d = dt.date.fromisoformat(str(v).strip())
    if d > today:
        raise ValueError(f"ngày ở tương lai: {d}")
    if d.weekday() > 4:
        raise ValueError(f"ngày cuối tuần: {d}")
    return d.isoformat()


def _positive(v):
    x = float(v)
    if not math.isfinite(x) or x <= 0:
        raise ValueError(f"số không hợp lệ: {v!r}")
    return x


def read_csv(path, need):
    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        missing = [c for c in need if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"File thiếu cột: {missing}")
        return list(reader)


def import_prices(con, rows, source, now=None):
    """Nhập giá đóng cửa. Không bao giờ ghi đè: dòng trùng ngày mà khác giá được báo là xung đột."""
    now = now or now_ict()
    if not str(source).strip():
        raise ValueError("Phải ghi nguồn của dữ liệu giá")
    out = {"added": 0, "same": 0, "conflicts": [], "errors": []}
    for n, r in enumerate(rows, 2):
        try:
            sym, day, close = _symbol(r["symbol"]), _date(r["date"], now.date()), _positive(r["close"])
            if day == now.date().isoformat() and now.time() < CLOSE_TIME:
                raise ValueError("phiên hôm nay chưa đóng cửa")
        except (KeyError, ValueError, TypeError) as e:
            out["errors"].append(f"dòng {n}: {e}")
            continue
        old = con.execute("SELECT close FROM prices WHERE symbol=? AND date=?", (sym, day)).fetchone()
        if old is None:
            con.execute("INSERT INTO prices VALUES (?,?,?,?,?)", (sym, day, close, source.strip(), now.isoformat(timespec="seconds")))
            out["added"] += 1
        elif math.isclose(old["close"], close, rel_tol=1e-9):
            out["same"] += 1
        else:
            out["conflicts"].append(f"dòng {n}: {sym} {day} đang là {old['close']}, file ghi {close}")
    con.commit()
    return out


def import_positions(con, rows, now=None):
    now = now or now_ict()
    out = {"added": 0, "same": 0, "conflicts": [], "errors": []}
    for n, r in enumerate(rows, 2):
        try:
            book, lot = str(r["book"]).strip().upper(), str(r["lot_id"]).strip()
            qty = _positive(r["quantity"])
            if book not in ("REAL", "SIM") or not lot or qty != int(qty):
                raise ValueError("book phải là REAL hoặc SIM, lot_id không rỗng, quantity là số nguyên")
            new = (_symbol(r["symbol"]), int(qty), _positive(r["buy_price"]), _date(r["buy_date"], now.date()))
        except (KeyError, ValueError, TypeError) as e:
            out["errors"].append(f"dòng {n}: {e}")
            continue
        old = con.execute("SELECT symbol, quantity, buy_price, buy_date FROM positions WHERE book=? AND lot_id=?", (book, lot)).fetchone()
        if old is None:
            con.execute("INSERT INTO positions VALUES (?,?,?,?,?,?)", (book, lot, *new))
            out["added"] += 1
        elif tuple(old) == new:
            out["same"] += 1
        else:
            out["conflicts"].append(f"dòng {n}: {book}/{lot} đã có với nội dung khác")
    con.commit()
    return out


# ---------- lịch phiên ----------
def add_sessions(day, n, off):
    d = dt.date.fromisoformat(day)
    while n > 0:
        d += dt.timedelta(days=1)
        if d.weekday() < 5 and d.isoformat() not in off:
            n -= 1
    return d.isoformat()


def last_closed_session(now, off):
    d = now.date()
    while d.weekday() > 4 or d.isoformat() in off or (d == now.date() and now.time() < CLOSE_TIME):
        d -= dt.timedelta(days=1)
    return d.isoformat()


# ---------- dự báo mốc ----------
def quantile(sorted_v, q):
    pos = (len(sorted_v) - 1) * q
    lo = math.floor(pos)
    hi = min(lo + 1, len(sorted_v) - 1)
    return sorted_v[lo] + (sorted_v[hi] - sorted_v[lo]) * (pos - lo)


def baseline(closes, h):
    """closes: giá đóng cửa tăng dần theo ngày, phần tử cuối là ngày D. Trả về None nếu chưa đủ dữ liệu."""
    if len(closes) < MIN_SESSIONS:
        return None
    closes = closes[-(PROB_WINDOW + h):]
    rets = [b / a - 1 for a, b in zip(closes, closes[h:])]
    sd = stdev(rets[-BAND_WINDOW:])
    if sd <= 0:
        return None
    band = 0.5 * sd
    n, up, down = len(rets), sum(r > band for r in rets), sum(r < -band for r in rets)
    s, ref = sorted(rets), closes[-1]
    return {"ref_price": ref, "p_up": up / n, "p_down": down / n, "p_flat": (n - up - down) / n, "flat_band_pct": 100 * band,
            "q10": ref * (1 + quantile(s, .1)), "q50": ref * (1 + quantile(s, .5)), "q90": ref * (1 + quantile(s, .9)),
            "raw_score": (up - down) / n}


def series(con, symbol):
    return [(r["date"], r["close"]) for r in con.execute("SELECT date, close FROM prices WHERE symbol=? ORDER BY date", (symbol,))]


def symbols(con):
    return [r[0] for r in con.execute("SELECT DISTINCT symbol FROM prices ORDER BY symbol")]


def issue(con, now=None):
    """Phát hành từ sau 15:00 ngày D đến trước 09:00 phiên kế tiếp. Chạy lại không tạo dòng trùng."""
    now, off = now or now_ict(), holidays()
    day = last_closed_session(now, off)
    out = {"session": day, "issued": 0, "existing": 0, "skipped": []}
    nxt = dt.datetime.combine(dt.date.fromisoformat(add_sessions(day, 1, off)), OPEN_TIME, ICT)
    if now >= nxt:
        out["skipped"].append("đã quá 09:00 phiên kế tiếp")
        return out
    for sym in symbols(con):
        s = series(con, sym)
        if s[-1][0] != day:
            out["skipped"].append(f"{sym}: giá mới nhất là {s[-1][0]}, không phải {day}")
            continue
        closes = [c for _, c in s]
        for h in HORIZONS:
            f = baseline(closes, h)
            if f is None:
                out["skipped"].append(f"{sym} kỳ {h}: dưới {MIN_SESSIONS} phiên hoặc giá không biến động")
                continue
            fid = f"{MODEL}:{sym}:{day}:{h}"
            if con.execute("SELECT 1 FROM forecast_ledger WHERE forecast_id=?", (fid,)).fetchone():
                out["existing"] += 1
                continue
            row = {"forecast_id": fid, "issued_at": now.isoformat(timespec="seconds"), "data_asof": f"{day}T15:00:00+07:00",
                   "symbol": sym, "horizon_sessions": h, "model_version": MODEL,
                   "input_hash": hashlib.sha256(json.dumps(s[-(PROB_WINDOW + h):]).encode()).hexdigest(),
                   "drivers": json.dumps(["tần suất lịch sử, không dùng tín hiệu"], ensure_ascii=False),
                   "invalidation": "giá bị điều chỉnh do cổ tức hoặc chia tách trước hạn",
                   "due_date": add_sessions(day, h, off), "calibrated": 0, **f}
            con.execute(f"INSERT INTO forecast_ledger ({','.join(row)}) VALUES ({','.join('?' * len(row))})", tuple(row.values()))
            out["issued"] += 1
    con.commit()
    return out


def resolve(con, now=None):
    """Chốt dự báo đến hạn bằng giá đóng cửa ngày đến hạn, hoặc phiên có giao dịch kế tiếp."""
    now = now or now_ict()
    out = {"resolved": 0, "waiting_for_price": 0}
    for r in con.execute("SELECT forecast_id, symbol, due_date FROM forecast_ledger WHERE resolved_at IS NULL AND due_date<=?",
                         (now.date().isoformat(),)).fetchall():
        p = con.execute("SELECT close FROM prices WHERE symbol=? AND date>=? ORDER BY date LIMIT 1", (r["symbol"], r["due_date"])).fetchone()
        if p is None:
            out["waiting_for_price"] += 1
            continue
        con.execute("UPDATE forecast_ledger SET resolved_at=?, realized_price=? WHERE forecast_id=?",
                    (now.isoformat(timespec="seconds"), p["close"], r["forecast_id"]))
        out["resolved"] += 1
    con.commit()
    return out


# ---------- chạy lại lịch sử ----------
FIELDS = ["forecast_id", "issued_at", "data_asof", "symbol", "horizon_sessions", "model_version", "ref_price", "p_up", "p_down", "p_flat",
          "flat_band_pct", "q10", "q50", "q90", "raw_score", "due_date", "realized_price"]


def replay_rows(con, horizons=HORIZONS):
    """Mỗi dự báo tại phiên i chỉ thấy giá đến hết phiên i. Kết quả là giá sau h phiên của chính mã đó."""
    for sym in symbols(con):
        s = series(con, sym)
        closes = [c for _, c in s]
        for h in horizons:
            for i in range(MIN_SESSIONS - 1, len(s) - h):
                f = baseline(closes[max(0, i + 1 - PROB_WINDOW - h):i + 1], h)
                if f:
                    day = s[i][0]
                    yield {"forecast_id": f"replay:{sym}:{day}:{h}", "issued_at": f"{day}T15:00:00+07:00", "data_asof": f"{day}T15:00:00+07:00",
                           "symbol": sym, "horizon_sessions": h, "model_version": MODEL, **f, "due_date": s[i + h][0], "realized_price": closes[i + h]}


def replay(con, csv_path, json_path):
    rows = list(replay_rows(con))
    Path(csv_path).parent.mkdir(parents=True, exist_ok=True)
    with open(csv_path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, FIELDS)
        w.writeheader()
        w.writerows(rows)
    result = {"kind": db_kind(con), "created_at": now_ict().isoformat(timespec="seconds"), "method": "chạy lại lịch sử (backtest), không phải sổ dự báo thật",
              "groups": score([fe.clean(r) for r in rows])}
    Path(json_path).parent.mkdir(parents=True, exist_ok=True)
    Path(json_path).write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return result


def score(rows):
    groups = {}
    for r in rows:
        groups.setdefault((r["model"], r["h"]), []).append(r)
    today = now_ict().date().isoformat()
    return _no_nan([{"model": m, "horizon": h, **fe.score_group(v, h, today)} for (m, h), v in sorted(groups.items())])


def _no_nan(x):
    """NaN (chưa có khoảng tin cậy) thành None: JSON chuẩn không có NaN."""
    if isinstance(x, dict):
        return {k: _no_nan(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_no_nan(v) for v in x]
    return None if isinstance(x, float) and not math.isfinite(x) else x


# ---------- dữ liệu cho dashboard ----------
def portfolio(con, now=None):
    """Lãi/lỗ chưa trừ phí, thuế, chưa cộng cổ tức. Thiếu giá hoặc giá cũ hơn ngày mua thì để trống, không ước lượng."""
    now, off = now or now_ict(), holidays()
    current, out = last_closed_session(now, off), []
    for p in con.execute("SELECT * FROM positions ORDER BY book, symbol, lot_id"):
        q = con.execute("SELECT date, close, source FROM prices WHERE symbol=? ORDER BY date DESC LIMIT 1", (p["symbol"],)).fetchone()
        r = dict(p) | {"last_price": None, "price_date": None, "source": None, "freshness": "THIẾU GIÁ", "pnl": None, "pnl_pct": None}
        if q:
            r |= {"last_price": q["close"], "price_date": q["date"], "source": q["source"], "freshness": "MỚI" if q["date"] >= current else "CŨ"}
            if q["date"] < p["buy_date"]:
                r["freshness"] = "GIÁ CŨ HƠN NGÀY MUA"
            else:
                r["pnl"] = round((q["close"] - p["buy_price"]) * p["quantity"], 2)
                r["pnl_pct"] = round(100 * (q["close"] / p["buy_price"] - 1), 2)
        out.append(r)
    return out


def forecasts(con, limit=400):
    out = []
    for r in con.execute("SELECT * FROM forecast_ledger ORDER BY data_asof DESC, symbol, horizon_sessions LIMIT ?", (limit,)):
        d = {k: r[k] for k in ("symbol", "horizon_sessions", "model_version", "issued_at", "data_asof", "due_date", "ref_price", "p_up", "p_down",
                               "p_flat", "q10", "q50", "q90", "calibrated", "realized_price", "resolved_at")}
        d["actual"] = d["actual_return_pct"] = None
        if r["realized_price"] is not None:
            ret, o = fe.outcome(fe.clean(dict(r)))
            d["actual"], d["actual_return_pct"] = ("TĂNG", "GIẢM", "ĐI NGANG")[o], round(100 * ret, 2)
        out.append(d)
    return out


def health(con):
    n, last, syms = con.execute("SELECT count(*), max(date), count(DISTINCT symbol) FROM prices").fetchone()
    trig = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    total, done = con.execute("SELECT count(*), count(resolved_at) FROM forecast_ledger").fetchone()
    ledger_ok = set(fe.TRIGGERS) <= trig
    integrity = con.execute("PRAGMA quick_check").fetchone()[0]
    return {"status": "ok" if ledger_ok and integrity == "ok" else "error", "data_kind": db_kind(con), "db_integrity": integrity, "ledger_protected": ledger_ok,
            "price_rows": n, "price_symbols": syms, "latest_price_date": last, "forecasts": total, "forecasts_resolved": done,
            "time": now_ict().isoformat(timespec="seconds")}
