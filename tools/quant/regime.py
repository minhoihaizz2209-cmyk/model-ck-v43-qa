#!/usr/bin/env python3
"""regime.py - gắn nhãn trạng thái thị trường cho từng phiên, chỉ dùng dữ liệu đến hết phiên đó (thư viện chuẩn).

  python3 regime.py index.csv --out data/regimes.csv
  (index.csv có cột date và close của chỉ số, ví dụ VN-Index, theo thứ tự thời gian)

Nhãn gồm ba phần, ví dụ "TANG/CAO" hoặc "DI_NGANG/THUONG/SUKIEN":
- Xu hướng: lợi nhuận 60 phiên chia cho độ lệch chuẩn 60 phiên. Trên +0,5 là TANG, dưới -0,5 là GIAM, còn lại DI_NGANG.
- Biến động: độ lệch chuẩn 20 phiên so với 250 giá trị trước đó. Từ phân vị 80 là CAO, đến phân vị 20 là THAP.
- Sự kiện: trong 3 phiên gần nhất có phiên biến động quá 3 lần độ lệch chuẩn của 60 phiên trước nó.
Chưa đủ lịch sử thì ghi CHUA_RO. Sự kiện đã lên lịch (họp chính sách, mùa báo cáo) không suy ra được từ giá,
phải lấy từ lịch sự kiện của dự án.

Nhãn mô tả quãng vừa qua, không dự báo tương lai. Với ngưỡng 0,5, một thị trường không có xu hướng thật vẫn
được gắn TANG hoặc GIAM ở khoảng 60% số phiên. Mức biến động được so với 250 phiên gần nhất, nên giai đoạn
biến động cao kéo dài sẽ dần được coi là bình thường.

Các ngưỡng trên là mặc định có ghi rõ, không phải chân lý. Mỗi lần đổi ngưỡng rồi xem lại kết quả là một lần thử,
phải ghi vào sổ trials. Nhãn chỉ được dùng để ra quyết định sau khi chứng minh ngoài mẫu rằng nó giúp dự báo tốt hơn.
"""
import argparse
import csv
import sys
from statistics import pstdev

TREND_WIN, VOL_WIN, VOL_HIST, VOL_MIN_HIST, EVENT_LOOKBACK = 60, 20, 250, 120, 3
TREND_Z, VOL_HIGH, VOL_LOW, EVENT_SIGMA = 0.5, 0.8, 0.2, 3.0


def label(closes):
    """closes: danh sách giá đóng cửa theo thứ tự thời gian. Trả về danh sách dict, mỗi phiên một nhãn."""
    rets = [None] + [closes[i] / closes[i - 1] - 1 for i in range(1, len(closes))]
    rv = [None] * len(closes)
    out = []
    for i in range(len(closes)):
        if i >= VOL_WIN:
            rv[i] = pstdev(rets[i - VOL_WIN + 1:i + 1])
        trend = vol = "CHUA_RO"
        event = 0
        if i >= TREND_WIN:
            sd = pstdev(rets[i - TREND_WIN + 1:i + 1]) * TREND_WIN ** 0.5
            z = (closes[i] / closes[i - TREND_WIN] - 1) / sd if sd > 0 else 0.0
            trend = "TANG" if z > TREND_Z else "GIAM" if z < -TREND_Z else "DI_NGANG"
        hist = [x for x in rv[max(0, i - VOL_HIST):i] if x is not None]         # chỉ các phiên TRƯỚC phiên i
        if rv[i] is not None and len(hist) >= VOL_MIN_HIST:
            rank = sum(x <= rv[i] for x in hist) / len(hist)
            vol = "CAO" if rank >= VOL_HIGH else "THAP" if rank <= VOL_LOW else "THUONG"
        for j in range(max(TREND_WIN + 1, i - EVENT_LOOKBACK + 1), i + 1):
            sd = pstdev(rets[j - TREND_WIN:j])                                  # 60 phiên trước phiên j, không gồm j
            if sd > 0 and abs(rets[j]) > EVENT_SIGMA * sd:
                event = 1
        known = trend != "CHUA_RO" and vol != "CHUA_RO"
        out.append({"trend": trend, "vol": vol, "event": event,
                    "regime": (f"{trend}/{vol}" + ("/SUKIEN" if event else "")) if known else "CHUA_RO"})
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("csv")
    ap.add_argument("--out")
    a = ap.parse_args()
    with open(a.csv, encoding="utf-8-sig", newline="") as f:
        rows = [r for r in csv.DictReader(f) if (r.get("close") or "").strip()]
    if not rows or "date" not in rows[0]:
        sys.exit("File cần hai cột: date, close")
    dates, closes = [r["date"][:10] for r in rows], [float(r["close"]) for r in rows]
    if dates != sorted(dates) or len(set(dates)) != len(dates) or min(closes) <= 0:
        sys.exit("Ngày phải tăng dần, không trùng, và giá phải dương")
    labels = label(closes)
    f = open(a.out, "w", newline="", encoding="utf-8") if a.out else sys.stdout
    w = csv.writer(f)
    w.writerow(["date", "regime", "trend", "vol", "event"])
    for d, x in zip(dates, labels):
        w.writerow([d, x["regime"], x["trend"], x["vol"], x["event"]])
    if a.out:
        f.close()
        count = {}
        for x in labels:
            count[x["regime"]] = count.get(x["regime"], 0) + 1
        print(f"Đã ghi {a.out}: {len(labels)} phiên. " + ", ".join(f"{k} {v}" for k, v in sorted(count.items(), key=lambda t: -t[1])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
