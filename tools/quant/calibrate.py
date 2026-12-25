#!/usr/bin/env python3
"""calibrate.py - hiệu chỉnh độ tự tin về hướng theo kết quả đã chốt, không nhìn trước (thư viện chuẩn).

  python3 calibrate.py walkforward --csv backtest.csv --model champion_v1.3.0 --horizon 5 --out calibrated.csv
      Với từng ngày, chỉ học từ các dự báo đã ĐẾN HẠN trước ngày đó, rồi ghi lại xác suất đã hiệu chỉnh dưới tên
      model "<model>+cal". Sau đó so sánh bằng:
      python3 forecast_eval.py compare --csv calibrated.csv --old <model> --new <model>+cal --horizon 5
  python3 calibrate.py fit --db data/platform.db --model champion_v1.3.0 --horizon 5 --asof 2026-12-28 --out data/calibration/champion_h5.json
  python3 calibrate.py apply --map data/calibration/champion_h5.json --p-up 0.55 --p-down 0.25 --p-flat 0.20

Độ tự tin về hướng = max(p_up, p_down) / (p_up + p_down). Công cụ đo tỷ lệ đúng hướng thực tế ở từng mức tự tin
(hồi quy đơn điệu, mỗi ô được kéo nhẹ về 50% khi ít dữ liệu) rồi thay độ tự tin bằng tỷ lệ đó.

Nguyên tắc "không có bằng chứng thì không được tự tin":
- Chưa đủ dữ liệu đã chốt (dưới 300 dự báo hoặc dưới 40 ngày): độ tự tin bị chặn ở 60%, cờ calibrated = 0.
- Mức tự tin cao hơn mọi mức từng quan sát: dùng tỷ lệ của mức cao nhất đã có dữ liệu, không ngoại suy lên.
- Tỷ lệ đúng thực tế dưới 50%: trả về 50% (không nghiêng), không tự đảo hướng dự báo.
p_flat được giữ nguyên. Chỉ được dùng bản hiệu chỉnh khi lệnh compare kết luận MOI_TOT_HON.
"""
import argparse
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import forecast_eval as fe  # noqa: E402

MIN_FIT_ROWS, MIN_FIT_DATES, CAP, BINS, PSEUDO = 300, 40, 0.60, 20, 4


def confidence(p):
    return max(p[0], p[1]) / (p[0] + p[1]) if p[0] + p[1] > 0 else 0.5


def fit(rows, asof):
    """Học bảng hiệu chỉnh từ các dự báo đã đến hạn TRƯỚC ngày asof (YYYY-MM-DD)."""
    use = [(r, d) for r in rows if r["real"] is not None and r["due"] and r["due"] < asof and (d := fe.direction(r))]
    n, n_dates = len(use), len({r["date"] for r, _ in use})
    out = {"asof": asof, "n": n, "n_dates": n_dates, "cap": CAP}
    if n < MIN_FIT_ROWS or n_dates < MIN_FIT_DATES:
        return out | {"status": "CHUA_DU_DU_LIEU", "bins": []}
    cnt = [[0, 0] for _ in range(BINS)]                       # ô độ tự tin rộng 2,5 điểm từ 50% đến 100%: [số dự báo, số lần đúng]
    for _, (_, c, hit) in use:
        b = min(BINS - 1, int((c - 0.5) * 2 * BINS))
        cnt[b][0] += 1
        cnt[b][1] += hit
    blocks = [[b, b, m + PSEUDO, h + PSEUDO / 2] for b, (m, h) in enumerate(cnt) if m]      # [ô đầu, ô cuối, trọng số, số lần đúng]
    i = 0
    while i < len(blocks) - 1:                                # gộp các ô vi phạm tính đơn điệu
        if blocks[i][3] / blocks[i][2] > blocks[i + 1][3] / blocks[i + 1][2]:
            blocks[i] = [blocks[i][0], blocks[i + 1][1], blocks[i][2] + blocks[i + 1][2], blocks[i][3] + blocks[i + 1][3]]
            del blocks[i + 1]
            i = max(0, i - 1)
        else:
            i += 1
    bins = [{"from": round(0.5 + lo / (2 * BINS), 4), "value": round(max(0.5, h / m), 4), "n": int(m - PSEUDO * sum(1 for b in range(lo, hi + 1) if cnt[b][0]))}
            for lo, hi, m, h in blocks]
    return out | {"status": "DA_HIEU_CHINH", "bins": bins}


def apply(cmap, p):
    """Trả về ((p_up, p_down, p_flat) đã hiệu chỉnh, cờ calibrated)."""
    if p[0] == p[1]:
        return tuple(p), int(cmap["status"] == "DA_HIEU_CHINH")
    c = confidence(p)
    if cmap["status"] != "DA_HIEU_CHINH":
        new, flag = min(c, cmap["cap"]), 0
    else:
        below = [b["value"] for b in cmap["bins"] if b["from"] <= c + 1e-12]
        new, flag = (below[-1] if below else 0.5), 1          # thấp hơn mọi mức đã thấy thì coi như không nghiêng
    mass = p[0] + p[1]
    hi, lo = mass * new, mass * (1 - new)
    return ((hi, lo, p[2]) if p[0] > p[1] else (lo, hi, p[2])), flag


def cmd_walkforward(a):
    rows, _ = fe.load(a)
    rows = [r for r in rows if r["model"] == a.model and r["h"] == a.horizon]
    if not rows:
        sys.exit("Không có dự báo nào khớp --model và --horizon")
    dates = sorted({r["date"] for r in rows})
    cols = ["forecast_id", "issued_at", "data_asof", "symbol", "horizon_sessions", "model_version", "ref_price", "p_up", "p_down", "p_flat",
            "flat_band_pct", "q10", "q50", "q90", "raw_score", "calibrated", "regime", "sector", "signal_type", "due_date", "realized_price"]
    cmap, used = None, 0
    with open(a.out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for i, d in enumerate(dates):
            if cmap is None or i % a.refit == 0:
                cmap = fit(rows, d)
            used += cmap["status"] == "DA_HIEU_CHINH"
            for r in (r for r in rows if r["date"] == d):
                q = r["q"] or ("", "", "")
                base = [r["date"], r["date"], r["symbol"], r["h"]]
                tail = [r["regime"] or "", r["sector"] or "", r["signal"] or "", r["due"], "" if r["real"] is None else r["real"]]
                score = "" if r["score"] is None else r["score"]
                w.writerow([r["id"] or "", *base, r["model"], r["ref"], *r["p"], r["band"], *q, score, 0, *tail])
                p2, flag = apply(cmap, r["p"])
                w.writerow([f"{r['id'] or ''}+cal", *base, r["model"] + "+cal", r["ref"], *(round(x, 6) for x in p2), r["band"], *q, score, flag, *tail])
    print(f"Đã ghi {a.out}: {len(rows)} dự báo trên {len(dates)} ngày; {used} ngày có đủ dữ liệu để hiệu chỉnh, "
          f"{len(dates) - used} ngày đầu chỉ chặn độ tự tin ở {CAP:.0%}.")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("walkforward", "fit"):
        p = sub.add_parser(name)
        g = p.add_mutually_exclusive_group(required=True)
        g.add_argument("--db")
        g.add_argument("--csv")
        p.add_argument("--model", required=True)
        p.add_argument("--horizon", type=int, required=True)
        p.add_argument("--out", required=True)
        if name == "fit":
            p.add_argument("--asof", required=True)
        else:
            p.add_argument("--refit", type=int, default=5, help="học lại sau mỗi N ngày")
    p = sub.add_parser("apply")
    p.add_argument("--map", required=True)
    for k in ("--p-up", "--p-down", "--p-flat"):
        p.add_argument(k, type=float, required=True)
    a = ap.parse_args()
    if a.cmd == "walkforward":
        return cmd_walkforward(a)
    if a.cmd == "fit":
        rows, _ = fe.load(a)
        cmap = fit([r for r in rows if r["model"] == a.model and r["h"] == a.horizon], a.asof) | {"model": a.model, "horizon": a.horizon}
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(cmap, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"{cmap['status']}: {cmap['n']} dự báo đã đến hạn trước {a.asof}, trên {cmap['n_dates']} ngày -> {a.out}")
        return 0
    cmap = json.loads(Path(a.map).read_text(encoding="utf-8"))
    p2, flag = apply(cmap, (a.p_up, a.p_down, a.p_flat))
    print(json.dumps({"p_up": round(p2[0], 4), "p_down": round(p2[1], 4), "p_flat": round(p2[2], 4), "calibrated": flag}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
