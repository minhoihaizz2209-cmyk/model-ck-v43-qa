"""B. Dữ liệu thị trường SSI FastConnect Data V2 qua REST (chỉ đọc).

Đã đối chiếu với tài liệu và mã nguồn python-fcdata của SSI (DOCS_VERIFIED, chưa chạy với khóa thật):
  GET api/v2/Market/{Securities, SecuritiesDetails, IndexList, IndexComponents, DailyOhlc, IntradayOhlc, DailyIndex, DailyStockPrice}
  tham số pageIndex (1-10), pageSize (một trong 10, 20, 50, 100, 1000), fromDate/toDate dạng dd/mm/yyyy; OHLC trả Open, High, Low, Close, Volume, Value dưới dạng chuỗi.
Mỗi kết quả đi kèm phong bì nguồn dữ liệu với data_source = SSI_FC_DATA.
Điều khoản của SSI: dữ liệu chỉ dùng cho việc giao dịch của chính chủ tài khoản, không chuyển cho bên thứ ba.
"""
import datetime as dt

from v4 import core

from ..provenance import stamp
from .auth import DataAuth
from .http import SSIError

ENDPOINTS = {"securities": "Securities", "securities_details": "SecuritiesDetails", "index_list": "IndexList", "index_components": "IndexComponents",
             "daily_ohlc": "DailyOhlc", "intraday_ohlc": "IntradayOhlc", "daily_index": "DailyIndex", "daily_stock_price": "DailyStockPrice"}
PAGE_SIZES = (10, 20, 50, 100, 1000)
TTL = {"securities": 86400, "securities_details": 86400, "index_list": 86400, "index_components": 86400, "daily_ohlc": 300, "intraday_ohlc": 15, "daily_index": 300, "daily_stock_price": 300}


def ddmmyyyy(day):
    return dt.date.fromisoformat(str(day)).strftime("%d/%m/%Y")


def iso(day):
    """dd/mm/yyyy của SSI -> yyyy-mm-dd; không đọc được thì giữ nguyên."""
    try:
        return dt.datetime.strptime(str(day), "%d/%m/%Y").date().isoformat()
    except ValueError:
        return day


def number(v):
    """SSI trả số dưới dạng chuỗi; chuỗi rỗng là thiếu."""
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


class MarketData:
    def __init__(self, auth=None):
        self.auth = auth or DataAuth()
        self.client = self.auth.client

    def call(self, name, **params):
        """Gọi một endpoint đã đối chiếu. Hết hạn token thì xin lại đúng một lần."""
        if name not in ENDPOINTS:
            raise SSIError("LOCKED", f"Endpoint {name} chưa được đối chiếu với tài liệu SSI nên không được gọi")
        params = {k: v for k, v in params.items() if v is not None}
        if not 1 <= int(params.get("pageIndex", 1)) <= 10 or int(params.get("pageSize", 100)) not in PAGE_SIZES:
            raise ValueError("pageIndex phải từ 1 đến 10; pageSize phải là 10, 20, 50, 100 hoặc 1000 (theo tài liệu SSI)")
        for retry in (False, True):
            try:
                out, src = self.client.request("GET", "api/v2/Market/" + ENDPOINTS[name], params=params, token=self.auth.token(force=retry), ttl=TTL[name],
                                               valid=lambda o: isinstance(o, dict) and o.get("data") is not None)      # phản hồi 200 nhưng thiếu data thì không lưu đệm
                break
            except SSIError as e:
                if e.kind != "AUTH" or retry:
                    raise
        rows = out.get("data") if isinstance(out, dict) else None
        if rows is None:
            raise SSIError("BAD_RESPONSE", f"SSI {name}: " + str((out or {}).get("message", "thiếu trường data"))[:160])
        got = stamp(core.now_ict() - dt.timedelta(seconds=src["age_seconds"]))      # thời điểm thật sự lấy từ SSI, kể cả khi trả từ bộ đệm (G43-11)
        return {"meta": {"data_source": "SSI_FC_DATA", "data_status": "CACHED" if src["cached"] else ("LIVE" if name == "intraday_ohlc" else "DELAYED"), "as_of_timestamp": got,
                         "fetched_at": got, "is_stale": False, "stale_reason": None, "endpoint": src["url"], "cache_age_seconds": src["age_seconds"]}, "data": rows}

    def daily_ohlc(self, symbol, start, end, page=1, size=100):
        r = self.call("daily_ohlc", symbol=symbol, fromDate=ddmmyyyy(start), toDate=ddmmyyyy(end), pageIndex=page, pageSize=size, ascending="true")
        r["meta"]["price_unit"] = "VND"                      # theo tài liệu SSI trả đồng; CSDL của MODEL-CK dùng nghìn đồng: phải chia 1000 trước khi nạp (G43-11)
        r["data"] = [{"symbol": x.get("Symbol"), "date": iso(x.get("TradingDate")), "open": number(x.get("Open")), "high": number(x.get("High")), "low": number(x.get("Low")),
                      "close": number(x.get("Close")), "volume": number(x.get("Volume")), "value": number(x.get("Value"))} for x in r["data"]]
        return r

    def securities(self, market="HOSE", page=1, size=1000):
        return self.call("securities", market=market, pageIndex=page, pageSize=size)

    def index_components(self, index="VN30", page=1, size=1000):
        return self.call("index_components", indexCode=index, pageIndex=page, pageSize=size)

    def daily_index(self, index, start, end, page=1, size=100):
        return self.call("daily_index", indexId=index, fromDate=ddmmyyyy(start), toDate=ddmmyyyy(end), pageIndex=page, pageSize=size, ascending="true")
