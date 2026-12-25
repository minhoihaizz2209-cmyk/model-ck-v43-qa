"""Kho nghiên cứu V4.1: dữ liệu giá thật, dự báo đã khóa, trí nhớ có phiên bản. Tách hẳn với data/v4.db."""
import csv
import datetime as dt
import json
from bisect import bisect_right
from pathlib import Path

from v4 import core

DB = core.ROOT / "data" / "research.db"
RAW = core.ROOT / "data" / "raw"
SRC = {"prices": "Kaggle bolongv/stock-prices-vn30-index-vietnam-82025 (MIT)", "market": "Kaggle keithvo/vnstockdata (ODbL/DbCL)"}
MARKET = {"VNINDEX": "HOSE_DLY_VNINDEX1D.csv", "USDVND": "USDVND1D.csv"}
SECTOR = {**dict.fromkeys("ACB BID CTG HDB LPB MBB SHB SSB STB TCB TPB VCB VIB VPB".split(), "Ngân hàng"),
          **dict.fromkeys("BCM VHM VIC VRE".split(), "Bất động sản"), **dict.fromkeys("MSN SAB VNM".split(), "Hàng tiêu dùng")}

DDL = """
CREATE TABLE IF NOT EXISTS bars (symbol TEXT, date TEXT, high REAL, low REAL, volume REAL, PRIMARY KEY (symbol, date));
CREATE TABLE IF NOT EXISTS market (series TEXT, date TEXT, close REAL, source TEXT, PRIMARY KEY (series, date));
CREATE TABLE IF NOT EXISTS replay_forecast (
  model TEXT, protocol TEXT, symbol TEXT, asof TEXT, due TEXT, sessions INTEGER, ref REAL, p_up REAL, p_down REAL, p_flat REAL,
  band REAL, q10 REAL, q50 REAL, q90 REAL, score REAL, regime TEXT, part TEXT, sealed_at TEXT NOT NULL,
  PRIMARY KEY (model, protocol, symbol, asof), CHECK (asof < due), CHECK (abs(p_up + p_down + p_flat - 1) < 0.001));
CREATE TABLE IF NOT EXISTS replay_outcome (
  protocol TEXT, symbol TEXT, asof TEXT, realized REAL, worst_low REAL, worst_high REAL, revealed_at TEXT NOT NULL, PRIMARY KEY (protocol, symbol, asof));
CREATE TABLE IF NOT EXISTS opinions (model TEXT, symbol TEXT, asof TEXT, agent TEXT, status TEXT, score REAL, weight REAL, evidence TEXT, assumption TEXT, source TEXT,
  PRIMARY KEY (model, symbol, asof, agent));
CREATE TABLE IF NOT EXISTS memory (
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL CHECK (kind IN ('SEMANTIC', 'PROCEDURAL', 'ERROR')), key TEXT NOT NULL, version INTEGER NOT NULL,
  content TEXT NOT NULL, evidence TEXT NOT NULL, source TEXT NOT NULL, created_at TEXT NOT NULL, confidence TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('DE_XUAT', 'DA_KIEM_CHUNG', 'BAC_BO')), n INTEGER NOT NULL, clusters INTEGER NOT NULL, UNIQUE (kind, key, version),
  CHECK (status <> 'DA_KIEM_CHUNG' OR (n >= 30 AND clusters >= 8)));
"""
FROZEN = "".join(f"CREATE TRIGGER IF NOT EXISTS {t}_{op.lower()} BEFORE {op} ON {t} BEGIN SELECT RAISE(ABORT, '{t}: chi duoc ghi them'); END;\n"
                 for t in ("replay_forecast", "replay_outcome", "memory") for op in ("UPDATE", "DELETE"))
FROZEN += """CREATE TRIGGER IF NOT EXISTS replay_sealed_first BEFORE INSERT ON replay_forecast
WHEN EXISTS (SELECT 1 FROM replay_outcome o WHERE o.protocol = NEW.protocol AND o.asof = NEW.asof)
BEGIN SELECT RAISE(ABORT, 'replay_forecast: ket qua da mo, khong duoc them du bao'); END;"""


def stamp():
    return core.now_ict().isoformat(timespec="seconds")


def open_db(path=DB, kind="RESEARCH"):
    con = core.init(path, kind)
    con.executescript(DDL + FROZEN)
    return con


def load_raw(con, raw=RAW):
    """Nạp dữ liệu thô. Dòng lặp giống hệt bị loại, dòng lặp khác giá bị báo xung đột chứ không ghi đè."""
    report = {}
    for f in sorted((raw / "vn30" / "vn30_dataset").glob("*.csv")):
        rows = core.read_csv(f, ["time", "high", "low", "close", "volume", "symbol"])
        r = core.import_prices(con, ({"symbol": x["symbol"], "date": x["time"][:10], "close": x["close"]} for x in rows), SRC["prices"])
        con.executemany("INSERT OR IGNORE INTO bars VALUES (?,?,?,?,?)",
                        [(x["symbol"], x["time"][:10], float(x["high"]), float(x["low"]), float(x["volume"])) for x in rows])
        report[rows[0]["symbol"]] = {"added": r["added"], "duplicate": r["same"], "conflicts": len(r["conflicts"]), "errors": len(r["errors"])}
    for name, file in MARKET.items():
        with open(raw / "index" / file, newline="") as h:
            rows = [(name, dt.datetime.fromtimestamp(float(x["time"]), core.ICT).date().isoformat(), float(x["close"]), SRC["market"]) for x in csv.DictReader(h)]
        con.executemany("INSERT OR IGNORE INTO market VALUES (?,?,?,?)", rows)
        report[name] = {"added": len(rows)}
    con.commit()
    return report


class Panel:
    """Giá theo mã. view(ngày) trả về một Panel chỉ còn dữ liệu đến hết ngày đó: mô hình không có đường nào nhìn thấy tương lai."""

    def __init__(self, px, market, labels=None, full_index=None):
        self.px, self.market = px, market              # {mã: (ngày, đóng, cao, thấp, khối lượng)}, {chuỗi: (ngày, đóng)}
        self.labels = {} if labels is None else labels  # {ngày: nhãn trạng thái}; nhãn của ngày D chỉ tính từ dữ liệu đến D
        self.full_index = full_index or market["VNINDEX"]

    @classmethod
    def load(cls, con):
        px, mk = {}, {}
        for s, d, *v in con.execute("SELECT p.symbol, p.date, p.close, b.high, b.low, b.volume FROM prices p JOIN bars b USING (symbol, date) ORDER BY 1, 2"):
            t = px.setdefault(s, ([], [], [], [], []))
            for lst, x in zip(t, (d, *v)):
                lst.append(x)
        for s, d, c in con.execute("SELECT series, date, close FROM market ORDER BY 1, 2"):
            t = mk.setdefault(s, ([], []))
            t[0].append(d)
            t[1].append(c)
        return cls(px, mk)

    def view(self, day):
        cut = lambda t: tuple(x[:bisect_right(t[0], day)] for x in t)
        prev = (dt.date.fromisoformat(day) - dt.timedelta(days=1)).isoformat()
        cut_fx = lambda t: tuple(x[:bisect_right(t[0], prev)] for x in t)
        return Panel({s: cut(t) for s, t in self.px.items()}, {s: (cut_fx if s == "USDVND" else cut)(t) for s, t in self.market.items()},
                     self.labels, self.full_index)

    def sessions(self):
        return sorted({d for t in self.px.values() for d in t[0]})


def remember(con, kind, key, content, evidence, source, confidence, status, n=0, clusters=0):
    """Thêm một phiên bản mới. CSDL từ chối DA_KIEM_CHUNG khi dưới 30 quan sát hoặc dưới 8 cụm thời gian."""
    v = con.execute("SELECT coalesce(max(version), 0) + 1 FROM memory WHERE kind=? AND key=?", (kind, key)).fetchone()[0]
    con.execute("INSERT INTO memory (kind, key, version, content, evidence, source, created_at, confidence, status, n, clusters) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (kind, key, v, content, json.dumps(evidence, ensure_ascii=False), source, stamp(), confidence, status, n, clusters))
    con.commit()
    return v
