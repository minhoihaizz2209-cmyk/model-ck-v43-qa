#!/usr/bin/env python3
"""strategy_gate.py - cổng kiểm định: chiến lược chưa chứng minh được thì không phát khuyến nghị.

Chỉ dùng thư viện chuẩn. Đầu vào là lợi nhuận từng kỳ NGOÀI MẪU, ĐÃ TRỪ PHÍ, THUẾ VÀ TRƯỢT GIÁ, theo thứ tự thời gian.

  python3 strategy_gate.py oos_returns.csv --trials 40 --per-year 252
  python3 strategy_gate.py oos_returns.csv --trials 40 --trades trades.csv
  (mỗi CSV lấy cột cuối là số thập phân, 0.012 nghĩa là +1,2%; dòng không phải số bị bỏ qua.
   trades.csv: mỗi dòng là lợi nhuận ròng của một lệnh mô phỏng đã đóng)

--trials là TỔNG số biến thể đã từng thử (tham số, bộ lọc, bản v1.x...), kể cả bản đã bỏ.
Khai thiếu số này thì kết quả đẹp hơn sự thật.

Kết luận DAT / CHUA_CHUNG_MINH / KHONG_DAT chỉ dựa trên Sharpe đã khử may mắn. Winrate giao dịch được in kèm
cùng mức winrate hòa vốn: winrate cao mà lãi trung bình nhỏ hơn lỗ trung bình thì vẫn lỗ.

Công thức: sai số Sharpe theo Lo (2002); Deflated Sharpe Ratio theo Bailey và López de Prado (2014);
khoảng tin cậy winrate theo Wilson.
"""
import argparse
import csv
import json
import math
import sys
from statistics import NormalDist

N01 = NormalDist()
EULER = 0.5772156649015329
MIN_PERIODS = 60
PASS_LEVEL = 0.95


def moments(r):
    n = len(r)
    mean = sum(r) / n
    m2, m3, m4 = (sum((x - mean) ** k for x in r) / n for k in (2, 3, 4))
    if m2 <= 1e-18:
        raise ValueError("Lợi nhuận không biến động, không tính được Sharpe")
    sd = math.sqrt(m2 * n / (n - 1))
    return mean / sd, m3 / m2 ** 1.5, m4 / m2 ** 2          # Sharpe mỗi kỳ, độ lệch, độ nhọn (chuẩn = 3)


def expected_max_sharpe(trials, var_sr):
    """Sharpe cao nhất kỳ vọng khi thử 'trials' chiến lược vô dụng."""
    if trials <= 1:
        return 0.0
    return math.sqrt(var_sr) * ((1 - EULER) * N01.inv_cdf(1 - 1 / trials)
                                + EULER * N01.inv_cdf(1 - 1 / (trials * math.e)))


def prob_sharpe_above(sr, benchmark, n, skew, kurt):
    """Xác suất Sharpe thật lớn hơn 'benchmark'."""
    denom = math.sqrt(max(1e-12, 1 - skew * sr + (kurt - 1) / 4 * sr * sr))
    return N01.cdf((sr - benchmark) * math.sqrt(n - 1) / denom)


def evaluate(returns, trials, per_year=252, var_sr=None):
    n = len(returns)
    if trials < 1:
        raise ValueError("trials phải từ 1 trở lên")
    if n < 10:
        return {"verdict": "CHUA_DU_DU_LIEU", "n": n, "allow_recommendation": False,
                "reason": f"Chỉ có {n} kỳ, cần ít nhất {MIN_PERIODS}"}
    sr, skew, kurt = moments(returns)
    se = math.sqrt((1 + sr * sr / 2) / n)
    bench = expected_max_sharpe(trials, var_sr if var_sr is not None else 1 / (n - 1))
    dsr = prob_sharpe_above(sr, bench, n, skew, kurt)
    y = math.sqrt(per_year)
    out = {"n": n, "trials": trials, "sharpe_year": round(sr * y, 3),
           "ci95_year": [round((sr - 1.96 * se) * y, 3), round((sr + 1.96 * se) * y, 3)],
           "sharpe_needed_year": round(bench * y, 3), "deflated_sharpe_prob": round(dsr, 4)}
    if sr <= 0:
        verdict, reason = "KHONG_DAT", "Lỗ hoặc hòa ngoài mẫu"
    elif n < MIN_PERIODS:
        verdict, reason = "CHUA_DU_DU_LIEU", f"Chỉ có {n} kỳ, cần ít nhất {MIN_PERIODS}"
    elif dsr < PASS_LEVEL:
        verdict, reason = "CHUA_CHUNG_MINH", f"Có thể chỉ là may mắn sau {trials} lần thử"
    else:
        verdict, reason = "DAT", "Vượt mức may mắn kỳ vọng; vẫn không bảo đảm tương lai"
    return out | {"verdict": verdict, "reason": reason, "allow_recommendation": verdict == "DAT"}


def performance(returns, per_year=252):
    """Lợi nhuận gộp, lợi nhuận năm (kép), sụt giảm lớn nhất và hệ số lợi nhuận tính trên các kỳ."""
    equity = peak = 1.0
    mdd = 0.0
    for x in returns:
        equity *= 1 + x
        peak = max(peak, equity)
        mdd = max(mdd, 1 - equity / peak)
    gain, loss = sum(x for x in returns if x > 0), -sum(x for x in returns if x < 0)
    return {"total_return_pct": round(100 * (equity - 1), 2),
            "annual_return_pct": round(100 * (equity ** (per_year / len(returns)) - 1), 2),
            "max_drawdown_pct": round(100 * mdd, 2),
            "profit_factor_periods": round(gain / loss, 3) if loss > 0 else None}


def trade_stats(trades):
    """Winrate giao dịch và kỳ vọng mỗi lệnh. Khoảng Wilson coi các lệnh là độc lập; lệnh cùng ngày thường
    thắng thua cùng nhau nên khoảng thật rộng hơn."""
    n = len(trades)
    wins, losses = [x for x in trades if x > 0], [x for x in trades if x < 0]
    if not n:
        return {"n": 0}
    p, z = len(wins) / n, 1.959964
    mid, half = (p + z * z / (2 * n)) / (1 + z * z / n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    avg_win = sum(wins) / len(wins) if wins else 0.0
    avg_loss = -sum(losses) / len(losses) if losses else 0.0
    out = {"n": n, "winrate": round(p, 4), "winrate_ci95": [round(mid - half, 4), round(mid + half, 4)],
           "avg_win_pct": round(100 * avg_win, 3), "avg_loss_pct": round(100 * avg_loss, 3),
           "payoff_ratio": round(avg_win / avg_loss, 3) if avg_loss > 0 else None,
           "profit_factor": round(sum(wins) / -sum(losses), 3) if losses else None,
           "expectancy_pct": round(100 * sum(trades) / n, 4),
           "breakeven_winrate": round(avg_loss / (avg_win + avg_loss), 4) if avg_win + avg_loss > 0 else None}
    be = out["breakeven_winrate"]
    out["note"] = ("Chưa đủ lệnh để nói về winrate (cần từ 100 lệnh)" if n < 100
                   else "Winrate chắc chắn trên mức hòa vốn" if be is not None and mid - half > be
                   else "Winrate chắc chắn dưới mức hòa vốn" if be is not None and mid + half < be
                   else "Winrate chưa phân biệt được với mức hòa vốn")
    return out


def read_column(path):
    values, skipped = [], 0
    with open(path, encoding="utf-8-sig", newline="") as f:
        for row in csv.reader(f):
            try:
                x = float(row[-1])
            except (ValueError, IndexError):
                skipped += 1
                continue
            if not math.isfinite(x) or x <= -1:
                sys.exit(f"Giá trị không hợp lệ trong {path}: {row}")
            values.append(x)
    if skipped > 1:
        print(f"CẢNH BÁO: bỏ qua {skipped} dòng không phải số trong {path}", file=sys.stderr)
    return values


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("csv")
    ap.add_argument("--trials", type=int, required=True)
    ap.add_argument("--per-year", type=int, default=252)
    ap.add_argument("--trades", help="CSV lợi nhuận ròng từng lệnh mô phỏng đã đóng")
    a = ap.parse_args()
    values = read_column(a.csv)
    result = evaluate(values, a.trials, a.per_year)
    if values:
        result["performance"] = performance(values, a.per_year)
    if a.trades:
        result["trades"] = trade_stats(read_column(a.trades))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["allow_recommendation"] else 1


if __name__ == "__main__":
    sys.exit(main())
