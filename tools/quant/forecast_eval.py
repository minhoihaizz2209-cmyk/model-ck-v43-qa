#!/usr/bin/env python3
"""forecast_eval.py - sổ dự báo, chấm điểm và mổ xẻ dự báo sai (thư viện chuẩn, không gọi AI).

  python3 forecast_eval.py init data/platform.db                  # tạo hoặc nâng cấp bảng forecast_ledger + trigger chống sửa
  python3 forecast_eval.py score --db data/platform.db            # chấm mọi model_version, mọi kỳ hạn
  python3 forecast_eval.py score --csv backtest.csv --target 0.70 --baseline 0.60 --min-confidence 0.65
  python3 forecast_eval.py score --db data/platform.db --by sector          # tách theo symbol | sector | regime | signal
  python3 forecast_eval.py compare --db data/platform.db --old champion_v1.3.0 --new challenger_v1 --horizon 5
  python3 forecast_eval.py autopsy --db data/platform.db --out reports/autopsy.md   # nguyên nhân sai theo tuần, tháng

Quy ước: xác suất ba lớp tăng / giảm / đi ngang, tổng bằng 1. "Đi ngang" là lợi nhuận nằm trong
±flat_band_pct (%), ngưỡng này được ghi kèm từng dự báo lúc phát hành. Kết quả được tính từ
realized_price / ref_price, hai giá phải cùng cơ sở điều chỉnh.

Ba thước đo khác nhau, không được gộp:
- Đúng hướng (directional accuracy): mô hình nghiêng về tăng hay giảm, và giá đến hạn cao hay thấp hơn giá tham chiếu.
- Winrate giao dịch và lợi nhuận danh mục: tính từ lệnh mô phỏng đã trừ phí, bằng strategy_gate.py.
- Chất lượng xác suất: Brier, log loss, hiệu chuẩn.

Sai số được ước lượng bằng bootstrap theo khối ngày, vì các mã trong cùng một ngày đi cùng nhau
và các kỳ hạn dài chồng lên nhau. Có hai mốc so sánh cho Brier:
- Mốc tích lũy: tại mỗi ngày, lấy tỷ lệ tăng / giảm / đi ngang của các dự báo đã đến hạn trước đó
  (chưa đủ 30 kết quả thì dùng 1/3 mỗi lớp). Mốc này không nhìn trước. Kém mốc này rõ rệt -> KEM_MOC.
- Mốc khó: một hằng số biết trước tỷ lệ của cả mẫu. Chỉ khi thắng cả mốc này mới ghi HON_MOC,
  để mô hình không được khen chỉ vì đoán đúng tỷ lệ chung.
Khả năng xếp hạng mã (IC) được đo riêng và nhạy hơn Brier với lợi thế nhỏ.

Mục tiêu winrate (--target) chỉ được công nhận khi CẬN DƯỚI của khoảng tin cậy 99% đạt mục tiêu.
Ngưỡng --min-confidence phải được chốt trước khi xem kết quả, nếu không con số sẽ đẹp giả.
"""
import argparse
import csv
import datetime as dt
import json
import math
import random
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

ICT = dt.timezone(dt.timedelta(hours=7))
MIN_ROWS, MIN_DATES, MIN_PERIODS = 200, 40, 8      # đủ dữ liệu: >= 200 dự báo, >= 40 ngày, >= 8 kỳ không chồng lấn
REPS, SEED, EPS, WORSE_MARGIN = 2000, 7, 1e-9, 0.002
CONF_EDGES = (0.5, 0.55, 0.6, 0.65, 0.7, 0.8, 1.0001)
GROUP_MIN, MIN_CLUSTERS = 30, 8                    # nhóm nhỏ hơn hoặc trải trên ít cụm thời gian hơn thì không dùng để kết luận
NEW_COLS = ["sector", "signal_type", "thesis", "data_warning"]
ISSUE_COLS = ["forecast_id", "issued_at", "data_asof", "symbol", "horizon_sessions", "model_version", "input_hash",
              "ref_price", "p_up", "p_down", "p_flat", "flat_band_pct", "q10", "q50", "q90", "raw_score",
              "calibrated", "regime", "drivers", "invalidation", "due_date"] + NEW_COLS
NEED = ["issued_at", "symbol", "horizon_sessions", "model_version", "ref_price", "p_up", "p_down", "p_flat", "flat_band_pct"]
DIMS = {"symbol": "symbol", "sector": "sector", "regime": "regime", "signal": "signal"}
TRIGGERS = ["forecast_ledger_no_backdate", "forecast_ledger_no_delete", "forecast_ledger_frozen", "forecast_ledger_not_due"]

DDL_TABLE = """
CREATE TABLE IF NOT EXISTS forecast_ledger (
  forecast_id      TEXT PRIMARY KEY,
  issued_at        TEXT NOT NULL,                 -- giờ Việt Nam, ISO 8601 có +07:00
  data_asof        TEXT NOT NULL,                 -- thời điểm của giá tham chiếu; không dùng dữ liệu nào mới hơn
  symbol           TEXT NOT NULL,
  horizon_sessions INTEGER NOT NULL CHECK (horizon_sessions > 0),
  model_version    TEXT NOT NULL,
  input_hash       TEXT,                          -- băm của dữ liệu đầu vào, để tái lập
  ref_price        REAL NOT NULL CHECK (ref_price > 0),
  p_up REAL NOT NULL, p_down REAL NOT NULL, p_flat REAL NOT NULL,
  flat_band_pct    REAL NOT NULL CHECK (flat_band_pct >= 0),
  q10 REAL, q50 REAL, q90 REAL,                   -- khoảng giá kỳ vọng tại ngày đến hạn
  raw_score        REAL,                          -- điểm xếp hạng gốc của mô hình, nếu có
  calibrated       INTEGER NOT NULL DEFAULT 0,    -- 1 nếu xác suất đã hiệu chỉnh trên dữ liệu đã chốt
  regime           TEXT,                          -- trạng thái thị trường lúc phát hành
  drivers          TEXT,                          -- yếu tố ảnh hưởng chính (JSON)
  invalidation     TEXT,                          -- điều kiện làm dự báo mất hiệu lực
  due_date         TEXT NOT NULL,                 -- ngày phiên đến hạn, YYYY-MM-DD
  resolved_at TEXT, realized_price REAL, invalidated_at TEXT,
  sector           TEXT,
  signal_type      TEXT,                          -- loại tín hiệu chính tạo ra dự báo
  thesis           TEXT,                          -- luận điểm ngắn
  data_warning     TEXT,                          -- cảnh báo chất lượng dữ liệu lúc phát hành, nếu có
  CHECK (p_up >= 0 AND p_down >= 0 AND p_flat >= 0 AND abs(p_up + p_down + p_flat - 1) < 0.001),
  CHECK (q10 IS NULL OR (q50 IS NOT NULL AND q90 IS NOT NULL AND q10 <= q50 AND q50 <= q90)),
  CHECK (due_date > substr(data_asof, 1, 10) AND substr(data_asof, 1, 10) <= substr(issued_at, 1, 10))
);
CREATE UNIQUE INDEX IF NOT EXISTS forecast_ledger_one_per_day
  ON forecast_ledger (substr(data_asof, 1, 10), symbol, horizon_sessions, model_version);
CREATE INDEX IF NOT EXISTS forecast_ledger_due ON forecast_ledger (due_date) WHERE resolved_at IS NULL;
"""

DDL_TRIGGERS = """
CREATE TRIGGER forecast_ledger_no_backdate BEFORE INSERT ON forecast_ledger
WHEN NEW.resolved_at IS NOT NULL OR NEW.realized_price IS NOT NULL OR NEW.invalidated_at IS NOT NULL
  OR substr(NEW.issued_at, 1, 10) < date('now', '-1 day') OR substr(NEW.issued_at, 1, 10) > date('now', '+1 day')
  OR substr(NEW.data_asof, 1, 10) < date(substr(NEW.issued_at, 1, 10), '-5 day')
BEGIN SELECT RAISE(ABORT, 'forecast_ledger: chi duoc ghi du bao phat hanh hom nay, tu gia moi nhat, chua co ket qua'); END;

CREATE TRIGGER forecast_ledger_no_delete BEFORE DELETE ON forecast_ledger
BEGIN SELECT RAISE(ABORT, 'forecast_ledger: khong duoc xoa du bao'); END;

CREATE TRIGGER forecast_ledger_frozen BEFORE UPDATE ON forecast_ledger
WHEN OLD.resolved_at IS NOT NULL
  OR (OLD.invalidated_at IS NOT NULL AND NEW.invalidated_at IS NOT OLD.invalidated_at)
  OR (NEW.resolved_at IS NULL AND NEW.realized_price IS NOT NULL)
  OR {changed}
BEGIN SELECT RAISE(ABORT, 'forecast_ledger: noi dung du bao khong duoc sua, ket qua chi ghi mot lan'); END;

CREATE TRIGGER forecast_ledger_not_due BEFORE UPDATE ON forecast_ledger
WHEN NEW.resolved_at IS NOT NULL
  AND (substr(NEW.resolved_at, 1, 10) < OLD.due_date OR NEW.realized_price IS NULL OR NEW.realized_price <= 0)
BEGIN SELECT RAISE(ABORT, 'forecast_ledger: chua den han hoac thieu gia thuc te'); END;
""".format(changed=" OR ".join(f"NEW.{c} IS NOT OLD.{c}" for c in ISSUE_COLS))


def init_db(path):
    con = sqlite3.connect(path)
    con.executescript(DDL_TABLE)
    have = {r[1] for r in con.execute("PRAGMA table_info(forecast_ledger)")}
    for col in NEW_COLS:                               # nâng cấp bảng tạo từ bản cũ
        if col not in have:
            con.execute(f"ALTER TABLE forecast_ledger ADD COLUMN {col} TEXT")
    con.executescript("".join(f"DROP TRIGGER IF EXISTS {t};" for t in TRIGGERS) + DDL_TRIGGERS)
    con.commit()
    con.close()


# ---------- đọc dữ liệu ----------
def _num(v):
    if v is None or str(v).strip() == "":
        return None
    x = float(v)
    return x if math.isfinite(x) else None


def _txt(v):
    return str(v).strip() or None if v is not None else None


def clean(raw):
    """Chuẩn hóa một dòng. Trả về None nếu dòng không dùng được."""
    try:
        r = {"id": _txt(raw.get("forecast_id")), "symbol": str(raw["symbol"]).strip(), "model": str(raw["model_version"]).strip(),
             "date": str(raw.get("data_asof") or raw["issued_at"])[:10], "h": int(float(raw["horizon_sessions"])),
             "ref": _num(raw["ref_price"]), "band": _num(raw["flat_band_pct"]),
             "p": tuple(_num(raw[k]) for k in ("p_up", "p_down", "p_flat")),
             "q": tuple(_num(raw.get(k)) for k in ("q10", "q50", "q90")),
             "score": _num(raw.get("raw_score")), "regime": _txt(raw.get("regime")),
             "sector": _txt(raw.get("sector")), "signal": _txt(raw.get("signal_type")), "warn": bool(_txt(raw.get("data_warning"))),
             "due": str(raw.get("due_date") or "")[:10], "real": _num(raw.get("realized_price")),
             "invalid": bool(_txt(raw.get("invalidated_at")))}
    except (KeyError, ValueError, TypeError):
        return None
    if None in r["p"] or r["ref"] is None or r["band"] is None or r["ref"] <= 0 or r["h"] <= 0:
        return None
    if min(r["p"]) < 0 or abs(sum(r["p"]) - 1) > 0.01 or (r["real"] is not None and r["real"] <= 0):
        return None
    if None in r["q"] or not r["q"][0] <= r["q"][1] <= r["q"][2]:
        r["q"] = None
    return r


def load(args):
    if args.csv:
        with open(args.csv, encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            missing = [c for c in NEED if c not in (reader.fieldnames or [])]
            if missing:
                sys.exit(f"File thiếu cột: {missing}")
            raw = list(reader)
    else:
        con = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        try:
            raw = [dict(x) for x in con.execute("SELECT * FROM forecast_ledger")]
        except sqlite3.OperationalError as e:
            sys.exit(f"Không đọc được bảng forecast_ledger: {e}. Chạy lệnh init trước.")
        finally:
            con.close()
    rows = [clean(x) for x in raw]
    return [r for r in rows if r], sum(r is None for r in rows)


# ---------- thống kê ----------
def block_ci(by_date, block, reps=None, seed=SEED, level=0.95):
    """by_date: danh sách (tổng, số lượng) theo thứ tự ngày. Trả về (ước lượng, cận dưới, cận trên) của tổng/số lượng."""
    reps = reps or REPS
    total = sum(c for _, c in by_date)
    est = sum(s for s, _ in by_date) / total
    n = len(by_date)
    if n < 2:
        return est, float("nan"), float("nan")
    rng, k, vals = random.Random(seed), math.ceil(n / block), []
    for _ in range(reps):
        s = c = 0.0
        for _ in range(k):
            start = rng.randrange(n)
            for j in range(block):
                a, b = by_date[(start + j) % n]
                s += a
                c += b
        vals.append(s / c if c else est)
    vals.sort()
    tail = (1 - level) / 2
    return est, vals[int(tail * reps)], vals[max(0, int((1 - tail) * reps) - 1)]


def t_upper(t, df):
    """Xác suất đuôi trên của phân phối Student t (tích phân Simpson)."""
    if t <= 0:
        return 1 - t_upper(-t, df) if t < 0 else 0.5
    c = math.exp(math.lgamma((df + 1) / 2) - math.lgamma(df / 2)) / math.sqrt(df * math.pi)
    f = lambda x: (1 + x * x / df) ** (-(df + 1) / 2)
    n, top = 2000, min(t, 200.0)
    step = top / n
    area = f(0) + f(top) + sum((4 if i % 2 else 2) * f(i * step) for i in range(1, n))
    return max(0.0, 0.5 - c * area * step / 3)


def outcome(r):
    ret = r["real"] / r["ref"] - 1
    b = r["band"] / 100
    return ret, (0 if ret > b else 1 if ret < -b else 2)


def direction(r):
    """(hướng dự báo, độ tự tin, đúng hay sai). Hướng: 0 tăng, 1 giảm. None nếu mô hình không nghiêng bên nào hoặc giá không đổi."""
    pu, pd = r["p"][0], r["p"][1]
    ret = r["real"] / r["ref"] - 1
    if pu == pd or ret == 0:
        return None
    pred = 0 if pu > pd else 1
    return pred, max(pu, pd) / (pu + pd), pred == (0 if ret > 0 else 1)


def brier(p, o):
    return sum((p[k] - (k == o)) ** 2 for k in range(3))


def ranks(v):
    order = sorted(range(len(v)), key=v.__getitem__)
    out, i = [0.0] * len(v), 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and v[order[j + 1]] == v[order[i]]:
            j += 1
        for t in range(i, j + 1):
            out[order[t]] = (i + j) / 2
        i = j + 1
    return out


def spearman(x, y):
    a, b = ranks(x), ranks(y)
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    va, vb = sum((u - ma) ** 2 for u in a), sum((u - mb) ** 2 for u in b)
    return sum((u - ma) * (w - mb) for u, w in zip(a, b)) / math.sqrt(va * vb) if va > 0 and vb > 0 else None


def daily_ic(rows):
    """Tương quan hạng giữa điểm và lợi nhuận thực, tính riêng từng ngày có ít nhất 5 mã."""
    per = defaultdict(list)
    for r in rows:
        if r["score"] is not None:
            per[r["date"]].append((r["score"], outcome(r)[0]))
    out = {}
    for d, v in per.items():
        ic = spearman([a for a, _ in v], [b for _, b in v]) if len(v) >= 5 else None
        if ic is not None:
            out[d] = ic
    return out


def enough(n, n_dates, h):
    return n >= MIN_ROWS and n_dates >= max(MIN_DATES, MIN_PERIODS * h)


def by_date_sums(rows, values):
    acc = defaultdict(lambda: [0.0, 0])
    for r, v in zip(rows, values):
        acc[r["date"]][0] += v
        acc[r["date"]][1] += 1
    return [tuple(acc[d]) for d in sorted(acc)]


def direction_stats(done, h, target=None, baseline=None, min_conf=0.0):
    """Đúng hướng, đường hiệu chuẩn theo độ tự tin, và kiểm tra mục tiêu winrate."""
    d = [(r, *x) for r in done if (x := direction(r))]
    if not d:
        return None
    rows = [x[0] for x in d]
    est = block_ci(by_date_sums(rows, [float(x[3]) for x in d]), h)
    ups = sum((x[1] == 0) == x[3] for x in d) / len(d)        # tỷ lệ lần giá thật sự tăng
    out = {"n": len(d), "excluded": len(done) - len(d), "accuracy_ci": [round(v, 3) for v in est], "always_up": round(ups, 3), "buckets": []}
    for lo, hi in zip(CONF_EDGES, CONF_EDGES[1:]):
        b = [x for x in d if lo <= x[2] < hi]
        if b:
            out["buckets"].append({"confidence": f"{lo:.0%}-{min(hi, 1):.0%}", "n": len(b),
                                   "mean_confidence": round(sum(x[2] for x in b) / len(b), 3),
                                   "accuracy": round(sum(x[3] for x in b) / len(b), 3)})
    if target is not None:
        sel = [x for x in d if x[2] >= min_conf]
        t = {"target": target, "baseline": baseline, "min_confidence": min_conf, "n": len(sel), "coverage": round(len(sel) / len(d), 3)}
        if sel:
            srows = [x[0] for x in sel]
            e = block_ci(by_date_sums(srows, [float(x[3]) for x in sel]), h, level=0.99)     # tuyên bố lớn cần bằng chứng chặt hơn
            ok = enough(len(sel), len({r["date"] for r in srows}), h)
            t["accuracy_ci99"] = [round(v, 3) for v in e]
            t["verdict"] = ("CHUA_DU_DU_LIEU" if not ok else "DAT_MUC_TIEU" if e[1] >= target
                            else "VUOT_BASELINE" if baseline is not None and e[1] > baseline
                            else "KEM_BASELINE" if baseline is not None and e[2] < baseline else "CHUA_CHUNG_MINH")
        else:
            t["verdict"] = "CHUA_DU_DU_LIEU"
        out["target"] = t
    return out


def score_group(rows, h, today, target=None, baseline=None, min_conf=0.0):
    done = [r for r in rows if r["real"] is not None]
    out = {"n": len(done), "open": len(rows) - len(done),
           "overdue": sum(r["real"] is None and r["due"] and r["due"] < today for r in rows)}
    if not done:
        return out | {"n_dates": 0, "verdict": "CHUA_DU_DU_LIEU"}
    res = [outcome(r) for r in done]
    n = len(done)
    base = [sum(o == k for _, o in res) / n for k in range(3)]
    dates = sorted({r["date"] for r in done})
    idx = {d: i for i, d in enumerate(dates)}
    per_day = [[0, 0, 0] for _ in dates]
    for r, (_, o) in zip(done, res):
        per_day[idx[r["date"]]][o] += 1
    prefix = [[0, 0, 0]]                               # prefix[k]: số kết quả từng lớp của k ngày đầu
    for c in per_day:
        prefix.append([a + b for a, b in zip(prefix[-1], c)])
    ref = []
    for i in range(len(dates)):
        c = prefix[max(0, i - h + 1)]                  # chỉ dùng các ngày đã đến hạn trước ngày i
        ref.append([x / sum(c) for x in c] if sum(c) >= 30 else [1 / 3] * 3)
    bs = [brier(r["p"], o) for r, (_, o) in zip(done, res)]
    bs0 = [brier(ref[idx[r["date"]]], o) for r, (_, o) in zip(done, res)]
    pred = [max(range(3), key=r["p"].__getitem__) for r in done]
    ref_hit = sum(max(range(3), key=ref[idx[r["date"]]].__getitem__) == o for r, (_, o) in zip(done, res))
    n_dates = len(dates)
    diff = block_ci(by_date_sums(done, [a - b for a, b in zip(bs, bs0)]), h)
    hard = block_ci(by_date_sums(done, [a - brier(base, o) for a, (_, o) in zip(bs, res)]), h)
    acc = block_ci(by_date_sums(done, [float(p == o) for p, (_, o) in zip(pred, res)]), h)
    ok = enough(n, n_dates, h)
    verdict = "CHUA_DU_DU_LIEU" if not ok else "HON_MOC" if hard[2] < -EPS else "KEM_MOC" if diff[1] > WORSE_MARGIN else "KHONG_KHAC_MOC"
    f1 = []
    for k in range(3):
        tp = sum(p == k and o == k for p, (_, o) in zip(pred, res))
        fp, fn = sum(p == k for p in pred) - tp, sum(o == k for _, o in res) - tp
        f1.append({"precision": tp / (tp + fp) if tp + fp else None, "recall": tp / (tp + fn) if tp + fn else None,
                   "f1": 2 * tp / (2 * tp + fp + fn) if tp + fp + fn else None})
    logloss = sum(-math.log(max(1e-6, r["p"][o])) for r, (_, o) in zip(done, res)) / n
    logloss0 = sum(-math.log(max(1e-6, ref[idx[r["date"]]][o])) for r, (_, o) in zip(done, res)) / n

    cells = defaultdict(lambda: [0.0, 0, 0])          # (lớp, ô xác suất) -> [tổng p, số lần xảy ra, số dự báo]
    for r, (_, o) in zip(done, res):
        for k in range(3):
            c = cells[k, min(9, int(r["p"][k] * 10))]
            c[0] += r["p"][k]
            c[1] += o == k
            c[2] += 1
    ece = sum(abs(c[0] - c[1]) for c in cells.values()) / (3 * n)
    table = []
    for b in range(5):
        c = [sum(cells[0, j][i] for j in (2 * b, 2 * b + 1)) for i in range(3)]
        if c[2]:
            table.append({"bin": f"{b * 20}-{b * 20 + 20}%", "predicted": round(c[0] / c[2], 3), "observed": round(c[1] / c[2], 3), "n": c[2]})

    rnd = lambda x: None if x is None else round(x, 3)
    out |= {"n_dates": n_dates, "enough_data": ok, "verdict": verdict, "base_rates": [round(x, 3) for x in base],
            "brier": round(sum(bs) / n, 4), "brier_base": round(sum(bs0) / n, 4), "brier_diff_ci": [round(x, 4) for x in diff],
            "brier_vs_hard_ci": [round(x, 4) for x in hard],
            "skill": round(1 - sum(bs) / sum(bs0), 4) if sum(bs0) else None,
            "log_loss": round(logloss, 4), "log_loss_base": round(logloss0, 4),
            "accuracy_ci": [round(x, 3) for x in acc], "accuracy_base": round(ref_hit / n, 3),
            "precision_up": rnd(f1[0]["precision"]), "recall_up": rnd(f1[0]["recall"]), "f1_up": rnd(f1[0]["f1"]),
            "f1_macro": round(sum(x["f1"] for x in f1 if x["f1"] is not None) / sum(x["f1"] is not None for x in f1), 3),
            "ece": round(ece, 4), "calibration_p_up": table}
    dstat = direction_stats(done, h, target, baseline, min_conf)
    if dstat:
        out["direction"] = dstat

    rng = [(r, ret, o, p) for r, (ret, o), p in zip(done, res, pred) if r["q"]]
    if rng:
        rr = [x[0] for x in rng]
        inside = [float(r["q"][0] <= r["real"] <= r["q"][2]) for r in rr]
        cov = block_ci(by_date_sums(rr, inside), h)
        pin = 0.0
        for r in rr:
            for tau, q in zip((0.1, 0.5, 0.9), r["q"]):
                e = (r["real"] - q) / r["ref"]
                pin += max(tau * e, (tau - 1) * e) / 3
        err = [(r["real"] - r["q"][1]) / r["ref"] for r in rr]
        rets = [x[1] for x in rng]
        m = len(rr)
        out["range"] = {"n": m, "coverage_ci": [round(x, 3) for x in cov], "target": 0.8,
                        "verdict": "KHOP" if cov[1] <= 0.8 <= cov[2] else "QUA_HEP" if cov[2] < 0.8 else "QUA_RONG",
                        "avg_width_pct": round(100 * sum((r["q"][2] - r["q"][0]) / r["ref"] for r in rr) / m, 2),
                        "pinball_pct": round(100 * pin / m, 3),
                        "mae_pct": round(100 * sum(map(abs, err)) / m, 3), "mae_no_change_pct": round(100 * sum(map(abs, rets)) / m, 3),
                        "rmse_pct": round(100 * math.sqrt(sum(e * e for e in err) / m), 3),
                        "rmse_no_change_pct": round(100 * math.sqrt(sum(e * e for e in rets) / m), 3),
                        "strict_success": round(sum(i and p == o and not r["invalid"] for i, (r, _, o, p) in zip(inside, rng)) / m, 3)}
    ic = daily_ic(done)
    if len(ic) >= 2:
        est = block_ci([(ic[d], 1) for d in sorted(ic)], h, level=0.99)     # khoảng 99%: bù cho việc các kỳ chồng lấn
        ic_ok = len(ic) >= max(MIN_DATES, MIN_PERIODS * h)
        out["ic"] = {"n_dates": len(ic), "mean_ci99": [round(x, 4) for x in est],
                     "verdict": "CHUA_DU_DU_LIEU" if not ic_ok else "CO_XEP_HANG" if est[1] > 0 else "XEP_HANG_NGUOC" if est[2] < 0 else "CHUA_THAY"}
    reg = defaultdict(list)
    for r, a, b in zip(done, bs, bs0):
        if r["regime"]:
            reg[r["regime"]].append((a, b))
    out["by_regime"] = {k: {"n": len(v), "brier": round(sum(a for a, _ in v) / len(v), 4),
                            "brier_base": round(sum(b for _, b in v) / len(v), 4)} for k, v in sorted(reg.items()) if len(v) >= GROUP_MIN}
    return out


def breakdown(rows, dim):
    """Đúng hướng và Brier theo từng nhóm của một chiều (mã, ngành, trạng thái, loại tín hiệu)."""
    groups = defaultdict(list)
    for r in rows:
        if r["real"] is not None and r[DIMS[dim]]:
            groups[r[DIMS[dim]]].append(r)
    out = []
    for name, v in groups.items():
        d = [x for r in v if (x := direction(r))]
        if len(v) >= GROUP_MIN:
            out.append({"group": name, "n": len(v), "n_dates": len({r["date"] for r in v}),
                        "directional_accuracy": round(sum(x[2] for x in d) / len(d), 3) if d else None,
                        "brier": round(sum(brier(r["p"], outcome(r)[1]) for r in v) / len(v), 4)})
    return sorted(out, key=lambda x: -x["n"]), len(groups)


VERDICT_TEXT = {"CHUA_DU_DU_LIEU": "chưa đủ dữ liệu để kết luận, các số dưới đây chỉ để tham khảo",
                "HON_MOC": "thắng cả mốc khó: xác suất có mang thông tin riêng",
                "KEM_MOC": "kém mốc tích lũy: xác suất đang gây hại, nên thay bằng tần suất nền",
                "KHONG_KHAC_MOC": "xác suất chưa cho thấy thông tin riêng so với tần suất nền"}
TARGET_TEXT = {"CHUA_DU_DU_LIEU": "chưa đủ dữ liệu", "DAT_MUC_TIEU": "cận dưới khoảng tin cậy 99% đã đạt mục tiêu",
               "VUOT_BASELINE": "chắc chắn hơn baseline nhưng CHƯA chứng minh được mục tiêu",
               "KEM_BASELINE": "chắc chắn kém baseline", "CHUA_CHUNG_MINH": "chưa phân biệt được với baseline"}


def print_group(model, h, m):
    print(f"\n== {model} | kỳ hạn {h} phiên ==")
    print(f"Đã chốt {m['n']} dự báo trên {m['n_dates']} ngày | đang mở {m['open']} | quá hạn chưa chốt {m['overdue']}")
    print(f"KẾT LUẬN: {m['verdict']} ({VERDICT_TEXT[m['verdict']]})")
    if not m["n"]:
        return
    lo, hi = m["brier_diff_ci"][1:]
    print(f"Tỷ lệ tăng/giảm/ngang của cả mẫu: {m['base_rates']}")
    print(f"Brier {m['brier']} | mốc tích lũy {m['brier_base']} | chênh {m['brier_diff_ci'][0]:+} [{lo:+}; {hi:+}] (âm là tốt) | skill {m['skill']}")
    k = m["brier_vs_hard_ci"]
    print(f"So với mốc khó: chênh {k[0]:+} [{k[1]:+}; {k[2]:+}] | Log loss {m['log_loss']} (mốc tích lũy {m['log_loss_base']})")
    a = m["accuracy_ci"]
    print(f"Đúng lớp {a[0]:.1%} [{a[1]:.1%}; {a[2]:.1%}] | mốc {m['accuracy_base']:.1%} | lớp tăng: precision {m['precision_up']}, "
          f"recall {m['recall_up']}, F1 {m['f1_up']} | F1 trung bình các lớp {m['f1_macro']}")
    print(f"Sai lệch hiệu chuẩn ECE {m['ece']} | P(tăng) dự báo so với thực tế: "
          + "; ".join(f"{t['bin']}: {t['predicted']} / {t['observed']} (n={t['n']})" for t in m["calibration_p_up"]))
    if "direction" in m:
        d = m["direction"]
        c = d["accuracy_ci"]
        print(f"ĐÚNG HƯỚNG {c[0]:.1%} [{c[1]:.1%}; {c[2]:.1%}] trên {d['n']} dự báo (bỏ {d['excluded']} dự báo không nghiêng hướng hoặc giá đứng yên) "
              f"| giá thật sự tăng {d['always_up']:.1%} số lần")
        print("Theo độ tự tin (tự tin TB / đúng hướng): "
              + "; ".join(f"{b['confidence']}: {b['mean_confidence']} / {b['accuracy']} (n={b['n']})" for b in d["buckets"]))
        if "target" in d:
            t = d["target"]
            ci = t.get("accuracy_ci99")
            print(f"MỤC TIÊU {t['target']:.0%} (baseline {t['baseline']}, tự tin tối thiểu {t['min_confidence']}): {t['verdict']} "
                  f"({TARGET_TEXT[t['verdict']]}) | {t['n']} dự báo, phủ {t['coverage']:.1%}"
                  + (f" | đúng hướng {ci[0]:.1%} [{ci[1]:.1%}; {ci[2]:.1%}] (khoảng 99%)" if ci else ""))
    if "range" in m:
        g = m["range"]
        c = g["coverage_ci"]
        print(f"Khoảng giá 80%: phủ {c[0]:.1%} [{c[1]:.1%}; {c[2]:.1%}] -> {g['verdict']} | rộng TB {g['avg_width_pct']}% | "
              f"MAE {g['mae_pct']}% (mốc giá đứng yên {g['mae_no_change_pct']}%) | RMSE {g['rmse_pct']}% (mốc {g['rmse_no_change_pct']}%)")
        print(f"Thành công chặt (đúng lớp, nằm trong khoảng, không bị vô hiệu): {g['strict_success']:.1%}")
    if "ic" in m:
        i = m["ic"]
        print(f"IC xếp hạng {i['mean_ci99'][0]:+} [{i['mean_ci99'][1]:+}; {i['mean_ci99'][2]:+}] (khoảng 99%) trên {i['n_dates']} ngày -> {i['verdict']}")
    for k, v in m["by_regime"].items():
        print(f"  Trạng thái {k}: n={v['n']}, Brier {v['brier']} (mốc {v['brier_base']})")


def cmd_score(args):
    rows, bad = load(args)
    today = dt.datetime.now(ICT).date().isoformat()
    groups = defaultdict(list)
    for r in rows:
        groups[r["model"], r["h"]].append(r)
    result = {f"{m}|{h}": score_group(v, h, today, args.target, args.baseline, args.min_confidence) for (m, h), v in sorted(groups.items())}
    if args.by:
        for (m, h), v in sorted(groups.items()):
            result[f"{m}|{h}"]["breakdown"], result[f"{m}|{h}"]["breakdown_groups"] = breakdown(v, args.by)
    if args.json:
        print(json.dumps({"bad_rows": bad, "groups": result}, ensure_ascii=False, indent=1))
        return 0
    print(f"Đọc {len(rows)} dự báo hợp lệ, bỏ {bad} dòng lỗi. Ngưỡng đủ dữ liệu: >= {MIN_ROWS} dự báo, "
          f">= {MIN_DATES} ngày và >= {MIN_PERIODS} lần kỳ hạn.")
    for key, m in result.items():
        model, h = key.rsplit("|", 1)
        print_group(model, int(h), m)
        if args.by and m.get("breakdown"):
            print(f"Theo {args.by} (nhóm từ {GROUP_MIN} dự báo; có {m['breakdown_groups']} nhóm, nhóm đứng đầu và đứng cuối thường do may rủi, "
                  f"chỉ tin khi lặp lại ở giai đoạn sau):")
            for g in m["breakdown"][:25]:
                print(f"  {g['group']}: n={g['n']} trên {g['n_dates']} ngày | đúng hướng {g['directional_accuracy']} | Brier {g['brier']}")
    return 0


def cmd_compare(args):
    rows, _ = load(args)
    side = {args.old: {}, args.new: {}}
    for r in rows:
        if r["model"] in side and r["real"] is not None:
            side[r["model"]][r["date"], r["symbol"], r["h"]] = r
    keys = sorted(set(side[args.old]) & set(side[args.new]))
    final = None
    for h in sorted({k[2] for k in keys}):
        pairs, skipped = [], 0
        for k in (k for k in keys if k[2] == h):
            a, b = side[args.old][k], side[args.new][k]
            same = all(math.isclose(a[f], b[f], rel_tol=1e-6, abs_tol=1e-9) for f in ("ref", "band", "real"))
            if same:
                pairs.append((a, b))
            else:
                skipped += 1
        if not pairs:
            print(f"\n== kỳ hạn {h} phiên == không có cặp nào so được ({skipped} cặp khác giá tham chiếu hoặc ngưỡng đi ngang)")
            continue
        olds, news = [a for a, _ in pairs], [b for _, b in pairs]
        d = [brier(b["p"], outcome(b)[1]) - brier(a["p"], outcome(a)[1]) for a, b in pairs]
        est = block_ci(by_date_sums(news, d), h)
        n_dates = len({a["date"] for a in olds})
        ok = enough(len(pairs), n_dates, h)
        verdict = "CHUA_DU_DU_LIEU" if not ok else "MOI_TOT_HON" if est[2] < -EPS else "MOI_KEM_HON" if est[1] > EPS else "CHUA_PHAN_BIET"
        print(f"\n== {args.new} so với {args.old} | kỳ hạn {h} phiên ==")
        print(f"{len(pairs)} cặp cùng ngày cùng mã trên {n_dates} ngày" + (f" | bỏ {skipped} cặp không cùng cơ sở" if skipped else ""))
        print(f"KẾT LUẬN: {verdict}")
        print(f"Chênh Brier (mới - cũ) {est[0]:+.4f} [{est[1]:+.4f}; {est[2]:+.4f}] (âm là mới tốt hơn)")
        both = [(direction(a), direction(b), b) for a, b in pairs]
        both = [(x[2], y[2], r) for x, y, r in both if x and y]
        if both:
            e = block_ci(by_date_sums([r for *_, r in both], [float(y) - float(x) for x, y, _ in both]), h)
            print(f"Đúng hướng: cũ {sum(x for x, *_ in both) / len(both):.1%} | mới {sum(y for _, y, _ in both) / len(both):.1%} | "
                  f"chênh {e[0]:+.1%} [{e[1]:+.1%}; {e[2]:+.1%}] trên {len(both)} cặp cả hai cùng nghiêng hướng")
        io, inew = daily_ic(olds), daily_ic(news)
        common = sorted(set(io) & set(inew))
        if len(common) >= 2:
            e = block_ci([(inew[x] - io[x], 1) for x in common], h)
            print(f"IC cũ {sum(io[x] for x in common) / len(common):+.4f} | IC mới {sum(inew[x] for x in common) / len(common):+.4f} | "
                  f"chênh {e[0]:+.4f} [{e[1]:+.4f}; {e[2]:+.4f}] trên {len(common)} ngày")
        if args.horizon == h:
            final = verdict
    if args.horizon:
        return 0 if final == "MOI_TOT_HON" else 1
    return 0


# ---------- mổ xẻ dự báo sai ----------
CAUSES = {"DU_LIEU": "dữ liệu đầu vào có cảnh báo lúc phát hành",
          "BAT_THUONG": "biến động vượt 3 độ lệch chuẩn của kỳ hạn: sự kiện bất thường",
          "THI_TRUONG": "từ 65% số mã cùng đi ngược hướng dự báo: sai nhận định trạng thái thị trường",
          "THOI_DIEM": "sai ở kỳ hạn này nhưng đúng hướng ở kỳ hạn dài hơn: sai thời điểm",
          "QUA_TU_TIN": "tự tin từ 65% mà sai: tín hiệu bị đánh giá quá cao",
          "NHIEU": "giá chỉ dao động trong vùng đi ngang: nhiễu, không phải lỗi rõ ràng",
          "KHAC": "chưa phân loại được: cần xem luận điểm và giả định"}


def classify_misses(rows):
    """Gắn một nguyên nhân chính cho mỗi dự báo sai hướng. Trả về (tất cả dự báo có hướng, các dự báo sai)."""
    done = [r for r in rows if r["real"] is not None]
    per_day = defaultdict(list)
    longer = defaultdict(list)
    for r in done:
        ret = r["real"] / r["ref"] - 1
        per_day[r["model"], r["h"], r["date"]].append((ret, r["band"] / 100))
        longer[r["model"], r["date"], r["symbol"]].append((r["h"], ret))
    market = {k: (median(x for x, _ in v), median(b for _, b in v), sum(x > 0 for x, _ in v) / len(v), sum(x < 0 for x, _ in v) / len(v))
              for k, v in per_day.items() if len(v) >= 10}      # (trung vị lợi nhuận, ngưỡng đi ngang, tỷ lệ mã tăng, tỷ lệ mã giảm)
    scored, misses = [], []
    for r in done:
        d = direction(r)
        if not d:
            continue
        pred, conf, hit = d
        scored.append((r, conf, hit))
        if hit:
            continue
        ret, band = r["real"] / r["ref"] - 1, r["band"] / 100
        mk = market.get((r["model"], r["h"], r["date"]))
        sign = 1 if pred == 0 else -1
        if r["warn"]:
            cause = "DU_LIEU"
        elif band > 0 and abs(ret) >= 6 * band:                     # band = 0,5 độ lệch chuẩn, nên 6 band = 3 độ lệch chuẩn
            cause = "BAT_THUONG"
        elif mk and mk[0] * sign < 0 and abs(mk[0]) > mk[1] and mk[3 if pred == 0 else 2] >= 0.65:
            cause = "THI_TRUONG"
        elif any(h2 > r["h"] and ret2 * sign > 0 for h2, ret2 in longer[r["model"], r["date"], r["symbol"]]):
            cause = "THOI_DIEM"
        elif conf >= 0.65:
            cause = "QUA_TU_TIN"
        elif abs(ret) < band:
            cause = "NHIEU"
        else:
            cause = "KHAC"
        misses.append((r, conf, ret, cause))
    return scored, misses


def build_autopsy(rows):
    """Trả về (các dòng báo cáo, số dự báo có hướng, số lần sai, danh sách nhóm bị gắn cờ)."""
    scored, misses = classify_misses(rows)
    flagged = []
    L = [f"# Mổ xẻ dự báo sai ({dt.datetime.now(ICT):%Y-%m-%d})", ""]
    if not scored:
        L.append("Chưa có dự báo có hướng nào đã chốt. Không có gì để mổ xẻ, và không được suy diễn nguyên nhân.")
    else:
        n, w = len(scored), len(misses)
        L += [f"{n} dự báo có hướng đã chốt, {w} sai ({w / n:.1%}).", "",
              "Quy tắc: không sửa skill dựa trên nhóm có dưới 30 dự báo, hoặc dựa trên vài lần thắng thua gần đây.", "",
              "## Nguyên nhân chính", "", "| Nguyên nhân | Số lần | Tỷ lệ trong các lần sai | Ý nghĩa |", "|---|--:|--:|---|"]
        cnt = Counter(c for *_, c in misses)
        L += [f"| {c} | {cnt[c]} | {cnt[c] / w:.1%} | {CAUSES[c]} |" for c in CAUSES if cnt[c]]
        for title, key in (("tuần", lambda d: "{0}-W{1:02}".format(*dt.date.fromisoformat(d).isocalendar())), ("tháng", lambda d: d[:7])):
            tot, bad = Counter(), defaultdict(Counter)
            for r, *_ in scored:
                tot[key(r["due"] or r["date"])] += 1
            for r, _, _, c in misses:
                bad[key(r["due"] or r["date"])][c] += 1
            L += ["", f"## Theo {title} (ngày đến hạn)", "", f"| {title.capitalize()} | Dự báo | Sai | Tỷ lệ sai | Nguyên nhân nhiều nhất |", "|---|--:|--:|--:|---|"]
            for k in sorted(tot)[-12:]:
                b = sum(bad[k].values())
                L.append(f"| {k} | {tot[k]} | {b} | {b / tot[k]:.1%} | {', '.join(f'{c} {v}' for c, v in bad[k].most_common(2))} |")
        rate = w / n
        width = 7 * math.ceil(max(r["h"] for r, *_ in scored) / 5)          # cụm thời gian đủ dài để các kỳ hạn ít chồng lên nhau
        cluster = lambda r: dt.date.fromisoformat(r["date"]).toordinal() // width
        allc = defaultdict(lambda: [0, 0])
        for r, _, hit in scored:
            allc[cluster(r)][0] += 1
            allc[cluster(r)][1] += not hit
        tests = []
        for dim, field in DIMS.items():
            g = defaultdict(lambda: defaultdict(lambda: [0, 0]))
            for r, _, hit in scored:
                if r[field]:
                    x = g[r[field]][cluster(r)]
                    x[0] += 1
                    x[1] += not hit
            for name, cl in g.items():
                m = sum(x[0] for x in cl.values())
                if m >= GROUP_MIN and len(cl) >= MIN_CLUSTERS:
                    # regime là thuộc tính theo thời gian nên so với tỷ lệ chung; các chiều khác so với cùng cụm thời gian
                    e = [x[1] - x[0] * (rate if dim == "regime" else allc[c][1] / allc[c][0]) for c, x in cl.items()]
                    tests.append((dim, name, m, sum(x[1] for x in cl.values()), e))
        L += ["", "## Lỗi có tính hệ thống", "",
              f"Sàng lọc {len(tests)} nhóm (từ {GROUP_MIN} dự báo, trải trên ít nhất {MIN_CLUSTERS} cụm {width} ngày). So sánh theo cụm thời gian "
              "vì các mã trong cùng giai đoạn sai cùng nhau; đã hiệu chỉnh vì thử nhiều nhóm. Đây là danh sách cần điều tra, chưa phải kết luận.", ""]
        for dim, name, m, bad_n, e in tests:
            c, mean = len(e), sum(e) / len(e)
            sd = math.sqrt(sum((x - mean) ** 2 for x in e) / (c - 1))
            p_adj = min(1.0, t_upper(mean / (sd / math.sqrt(c)), c - 1) * len(tests)) if sd > 0 else 1.0
            if p_adj < 0.05:
                flagged.append(f"- {dim} = {name}: sai {bad_n}/{m} ({bad_n / m:.1%}) so với chung {rate:.1%}, trên {c} cụm, p đã hiệu chỉnh {p_adj:.3f}")
        L += flagged or ["Không nhóm nào sai nhiều hơn mức chung một cách rõ rệt. Các lần sai hiện giống ngẫu nhiên hơn là lỗi hệ thống, "
                         "hoặc chưa đủ dữ liệu để thấy."]
        L += ["", "## 15 lần sai tự tin nhất (ưu tiên đọc luận điểm)", "", "| Mã dự báo | Ngày | Mã | Kỳ hạn | Tự tin | Lợi nhuận thực | Nguyên nhân |", "|---|---|---|--:|--:|--:|---|"]
        for r, conf, ret, c in sorted(misses, key=lambda x: -x[1])[:15]:
            L.append(f"| {r['id'] or '-'} | {r['date']} | {r['symbol']} | {r['h']} | {conf:.0%} | {ret:+.1%} | {c} |")
    return L, len(scored), len(misses), flagged


def cmd_autopsy(args):
    rows, _ = load(args)
    rows = [r for r in rows if (not args.model or r["model"] == args.model) and (not args.since or (r["due"] or r["date"]) >= args.since)]
    L, n, w, flagged = build_autopsy(rows)
    text = "\n".join(L) + "\n"
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"Đã ghi {args.out}: {n} dự báo có hướng, {w} sai, {len(flagged)} nhóm cần điều tra.")
    else:
        print(text)
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init")
    p.add_argument("db")
    for name in ("score", "compare", "autopsy"):
        p = sub.add_parser(name)
        g = p.add_mutually_exclusive_group(required=True)
        g.add_argument("--db")
        g.add_argument("--csv")
        if name == "score":
            p.add_argument("--json", action="store_true")
            p.add_argument("--by", choices=sorted(DIMS))
            p.add_argument("--target", type=float)
            p.add_argument("--baseline", type=float)
            p.add_argument("--min-confidence", type=float, default=0.0)
        elif name == "compare":
            p.add_argument("--old", required=True)
            p.add_argument("--new", required=True)
            p.add_argument("--horizon", type=int)
        else:
            p.add_argument("--model")
            p.add_argument("--since")
            p.add_argument("--out")
    args = ap.parse_args()
    if args.cmd == "init":
        init_db(args.db)
        print("Đã có bảng forecast_ledger và 4 trigger bảo vệ. Các bảng khác không bị đụng tới.")
        return 0
    return {"score": cmd_score, "compare": cmd_compare, "autopsy": cmd_autopsy}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
