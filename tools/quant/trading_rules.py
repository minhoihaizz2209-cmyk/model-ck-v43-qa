#!/usr/bin/env python3
"""trading_rules.py - luật giá theo SÀN và theo NGÀY (chỉ dùng thư viện chuẩn).

Vì sao cần: từ 28/12/2026 toàn bộ cổ phiếu NIÊM YẾT trên HNX chuyển sang HOSE.
Biên độ đổi từ 10% sang 7%, bước giá đổi, HNX-Index và HNX30 ngừng tính.
Cổ phiếu UPCoM không chuyển. Backtest trước ngày này vẫn phải dùng luật cũ,
nên mọi hàm đều nhận tham số ngày.

  python3 trading_rules.py scan .       # tìm chỗ gắn cứng luật cũ trong code
  python3 trading_rules.py show HNX 20000 2026-12-28
"""
import datetime as dt
import re
import sys
from pathlib import Path

HNX_TO_HOSE = dt.date(2026, 12, 28)
HNX_LAST_SESSION = dt.date(2026, 12, 23)          # giá tham chiếu phiên 28/12 lấy từ phiên này
BAND_PERCENT = {"HOSE": 7, "HNX": 10, "UPCOM": 15}
FIRST_DAY_MAX_ORDER = 500_000


def _day(day):
    return dt.date.fromisoformat(day) if isinstance(day, str) else day


def exchange_on(exchange, day):
    """Sàn thật của mã vào ngày 'day'. 'exchange' là sàn đang ghi trong dữ liệu của bạn."""
    ex = exchange.strip().upper().replace("HSX", "HOSE")
    if ex not in BAND_PERCENT:
        raise ValueError(f"Không biết sàn {exchange!r}")
    return "HOSE" if ex == "HNX" and _day(day) >= HNX_TO_HOSE else ex


def is_suspended(exchange, day):
    """Cổ phiếu niêm yết HNX nghỉ giao dịch 24 và 25/12/2026 để chuyển dữ liệu."""
    return exchange.strip().upper() == "HNX" and HNX_LAST_SESSION < _day(day) < HNX_TO_HOSE


def tick_size(price, exchange, day):
    if exchange_on(exchange, day) != "HOSE":
        return 100
    return 10 if price < 10_000 else 50 if price < 50_000 else 100


def price_limits(reference, exchange, day):
    """(giá sàn, giá trần) tính bằng đồng cho phiên thường. Không dùng cho ngày niêm yết đầu tiên
    của mã mới, ngày giao dịch không hưởng quyền đặc biệt, hay mã bị hạn chế."""
    ref = int(reference)
    band = BAND_PERCENT[exchange_on(exchange, day)]
    raw_ceil, raw_floor = ref * (100 + band), ref * (100 - band)      # nhân 100 để không dùng số thực
    t = tick_size(raw_ceil / 100, exchange, day)
    ceil = raw_ceil // (100 * t) * t
    t = tick_size(raw_floor / 100, exchange, day)
    floor = -(-raw_floor // (100 * t)) * t
    t = tick_size(ref, exchange, day)
    return (floor if floor < ref else ref - t), (ceil if ceil > ref else ref + t)


def max_lot_quantity(cash, price, lot=100):
    """Số cổ phiếu lô chẵn mua được, chưa trừ phí."""
    return int(cash // (price * lot)) * lot


PATTERNS = {
    "chỉ số ngừng tính từ 28/12": r"HNX[-_ ]?INDEX|HNX30|HNXINDEX|VNX[-_ ]?ALL",
    "sàn HNX gắn cứng": r"['\"]HNX['\"]",
    "biên độ gắn cứng": r"(band|limit|bien_do|biên độ|ceil|floor|tran|san).{0,40}(0\.0?7|0\.10?|1\.07|1\.10?|0\.93|0\.90?)\b",
}


def scan(root, limit=60):
    hits = 0
    for path in sorted(Path(root).rglob("*")):
        if path.suffix not in {".py", ".json", ".yaml", ".yml", ".js", ".html", ".sql", ".toml"}:
            continue
        if path.name == Path(__file__).name or {"venv", ".venv", "node_modules", "reports", "logs", ".git", "anti_mission"} & set(path.parts) \
                or "tools/quant/" in path.as_posix():
            continue
        if path.stat().st_size > 1_000_000 or any(p.startswith("backup_") for p in path.parts):
            continue
        for n, line in enumerate(path.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            for name, pat in PATTERNS.items():
                if re.search(pat, line, re.I):
                    hits += 1
                    if hits <= limit:
                        print(f"{path}:{n} [{name}] {line.strip()[:110]}")
                    break
    print(f"Tổng: {hits} chỗ cần xem" + (f" (chỉ in {limit} chỗ đầu)" if hits > limit else ""))


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "scan":
        scan(sys.argv[2])
    elif len(sys.argv) == 5 and sys.argv[1] == "show":
        _, _, ex, ref, day = sys.argv
        lo, hi = price_limits(ref, ex, day)
        print(f"{ex} ngày {day}: thuộc {exchange_on(ex, day)}, tham chiếu {int(ref):,}, sàn {lo:,}, trần {hi:,}, "
              f"{'NGHỈ GIAO DỊCH' if is_suspended(ex, day) else 'giao dịch bình thường'}")
    else:
        print(__doc__)
        sys.exit(0 if sys.argv[1:] in (["-h"], ["--help"]) else 2)
