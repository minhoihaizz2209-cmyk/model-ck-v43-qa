"""  python -m v43.ssi status   # các tích hợp đã khai chưa (không in bí mật)
  python -m v43.ssi check    # nếu đã khai khóa Data: xin token và đọc thử tối đa 10 phiên OHLC của một mã. Chỉ đọc.
"""
import datetime as dt
import sys

from . import config
from .http import SSIError
from .market_data import MarketData


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8")
    a = argv or sys.argv[1:]
    if a[:1] == ["status"]:
        for s in config.status():
            print(f"{s['state']:22} {s['verification']:22} {s['name']}\n{'':22} {s['detail']}")
        return 0
    if a[:1] == ["check"]:
        if not config.data_credentials():
            print("NOT_CONFIGURED: chưa khai SSI_DATA_CONSUMER_ID và SSI_DATA_CONSUMER_SECRET trong .env. Không gọi ra ngoài.")
            return 1
        try:
            end = dt.date.today()
            r = MarketData().daily_ohlc(a[1] if len(a) > 1 else "SSI", end - dt.timedelta(days=10), end, size=10)
        except SSIError as e:
            print(f"KHÔNG ĐẠT [{e.kind}]: {e}")
            return 1
        print("ĐẠT: token hợp lệ,", len(r["data"]), "dòng OHLC;", r["meta"]["data_status"], r["meta"]["endpoint"])
        for x in r["data"]:
            print("  ", x)
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
