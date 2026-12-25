"""Cấu hình SSI FastConnect: chỉ đọc từ biến môi trường hoặc file .env ở thư mục gốc (file này không vào Git).

Khóa Market Data và khóa Trading là hai bộ biến riêng. Giá trị bí mật không bao giờ được trả ra API, ghi log hay đưa xuống giao diện:
status() chỉ nói "đã khai" hay "chưa khai".

Mức kiểm chứng (xem SSI_INTEGRATION_REPORT.md):
  DOCS_VERIFIED        đường dẫn và tên trường đã đối chiếu với tài liệu và mã nguồn SDK chính thức của SSI; CHƯA chạy với khóa thật
  UNVERIFIED_OR_OFFLINE chưa đối chiếu được hoặc chưa làm; mã bị khóa, không gọi ra ngoài
"""
import os

from v4 import core

ENV_FILE = core.ROOT / ".env"
DATA_BASE = "https://fc-data.ssi.com.vn/"                    # FastConnect Data V2 (guide.ssi.com.vn, SSI python-fcdata)
TRADE_BASE = "https://fc-tradeapi.ssi.com.vn/"               # FastConnect Trading V2 (SSI python-fctrading)
STREAM_URL = "https://fc-datahub.ssi.com.vn/"                # SignalR V2, hub FcMarketDataV2Hub
V2_SUNSET = "2027-06-30"                                     # SSI công bố tắt V2 sau ngày này; V3 (api.ssi.com.vn) chạy từ 20/04/2026
_file = None


def _dotenv():
    global _file
    if _file is None:
        _file = {}
        if ENV_FILE.exists():
            for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    _file[k.strip()] = v.strip().strip('"').strip("'")
    return _file


def get(name, default=None):
    return os.environ.get(name) or _dotenv().get(name) or default


def reload():
    global _file
    _file = None


def data_credentials():
    cid, secret = get("SSI_DATA_CONSUMER_ID"), get("SSI_DATA_CONSUMER_SECRET")
    return (cid, secret) if cid and secret else None


def trading_credentials():
    cid, secret = get("SSI_TRADING_CONSUMER_ID"), get("SSI_TRADING_CONSUMER_SECRET")
    return (cid, secret) if cid and secret else None


def execution_enabled():
    """Công tắc đặt lệnh. Mặc định tắt. Kể cả khi bật, V4.3 vẫn không có mã đặt lệnh (xem trading.py)."""
    return str(get("SSI_TRADING_EXECUTION_ENABLED", "false")).lower() == "true"


def status():
    """Trạng thái tích hợp để hiển thị ở Cài đặt hệ thống. Không chứa giá trị bí mật nào."""
    data, trade = data_credentials() is not None, trading_credentials() is not None
    return [
        {"key": "ssi_data", "name": "SSI FastConnect Data (giá, OHLC, chỉ số)", "configured": data, "state": "CONFIGURED_NOT_TESTED" if data else "NOT_CONFIGURED",
         "verification": "DOCS_VERIFIED", "env": ["SSI_DATA_CONSUMER_ID", "SSI_DATA_CONSUMER_SECRET"], "base_url": DATA_BASE,
         "detail": "Đã khai khóa. Chạy  py -3.13 -m v43.ssi check  để thử kết nối." if data else "Chưa khai khóa trong .env. Mọi giá trên giao diện là dữ liệu cục bộ, không phải giá trực tuyến.",
         "note": f"Dùng API V2; SSI sẽ tắt V2 sau {V2_SUNSET}. Chuyển sang V3 là việc của bản sau."},
        {"key": "ssi_stream", "name": "SSI streaming giá thời gian thực", "configured": False, "state": "NOT_IMPLEMENTED", "verification": "UNVERIFIED_OR_OFFLINE", "env": [], "base_url": STREAM_URL,
         "detail": "Chưa có kết nối SignalR/WebSocket: thư viện chuẩn của Python không có sẵn và chưa kiểm chứng được với khóa thật.", "note": "Tên hub và kênh đã đối chiếu tài liệu; phần truyền tải chưa làm."},
        {"key": "ssi_account", "name": "SSI tài khoản (số dư, vị thế, sổ lệnh: chỉ đọc)", "configured": trade, "state": "CONFIGURED_NOT_TESTED" if trade else "NOT_CONFIGURED",
         "verification": "DOCS_VERIFIED", "env": ["SSI_TRADING_CONSUMER_ID", "SSI_TRADING_CONSUMER_SECRET", "SSI_TRADING_ACCOUNT"], "base_url": TRADE_BASE,
         "detail": "Đọc tài khoản cần mã PIN hoặc OTP của SSI cho mỗi phiên. Hệ thống không lưu và không tự hỏi mã này." if trade else "Chưa khai khóa Trading. Danh mục đang hiển thị là sổ mô phỏng.",
         "note": "Khóa Trading tách khỏi khóa Data."},
        {"key": "ssi_orders", "name": "SSI đặt lệnh", "configured": False, "state": "LOCKED", "verification": "UNVERIFIED_OR_OFFLINE", "env": ["SSI_TRADING_EXECUTION_ENABLED"], "base_url": TRADE_BASE,
         "detail": "Không có mã đặt lệnh trong V4.3. SSI_TRADING_EXECUTION_ENABLED=" + ("true (bị bỏ qua)" if execution_enabled() else "false"),
         "note": "SSI không công bố môi trường thử cho V2. Ký lệnh cần RSA, không có trong thư viện chuẩn."},
        {"key": "news", "name": "Nguồn tin RSS do người dùng khai", "configured": (core.ROOT / "config" / "news_feeds.json").exists(), "state": "MANUAL", "verification": "LOCAL", "env": [],
         "base_url": None, "detail": "Chỉ chạy khi bạn gọi  py -3.13 -m v43.news fetch.", "note": "Không có nguồn mặc định."},
        {"key": "llm", "name": "Mô hình ngôn ngữ (tóm tắt tin, đánh giá tác động)", "configured": False, "state": "NOT_IMPLEMENTED", "verification": "LOCAL", "env": [], "base_url": None,
         "detail": "Không có mô hình ngôn ngữ chạy nền.", "note": ""},
    ]
