"""D. Tài khoản SSI: số dư tiền, vị thế cổ phiếu, sổ lệnh. CHỈ ĐỌC.

Đã đối chiếu (DOCS_VERIFIED, chưa chạy với khóa thật): GET api/v2/Trading/{cashAcctBal, stockPosition, orderHistory, orderBook} với tham số account.
Token Trading: POST api/v2/Trading/AccessToken cần consumerID, consumerSecret, twoFactorType (0 PIN, 1 OTP), code, isSave; có hạn 8 giờ.

Quy tắc an toàn:
- Hệ thống không lưu PIN/OTP và không tự hỏi. Người dùng phải tự truyền mã cho đúng một lần gọi open_session(code=...); mã không được ghi log.
- isSave luôn là false.
- Lớp này không có hàm nào gửi, sửa hay hủy lệnh.
"""
from . import config
from .http import Client, SSIError

READ_ONLY = {"cash": "cashAcctBal", "positions": "stockPosition", "order_history": "orderHistory", "order_book": "orderBook"}


class Account:
    def __init__(self, client=None, credentials=None, account=None):
        self.client, self._cred = client or Client(config.TRADE_BASE), credentials
        self.account, self._token = account or config.get("SSI_TRADING_ACCOUNT"), None

    def open_session(self, code, two_factor_type=0):
        """Xin token chỉ để đọc. `code` là PIN hoặc OTP do người dùng tự nhập cho lần này."""
        cred = self._cred or config.trading_credentials()
        if not cred:
            raise SSIError("NOT_CONFIGURED", "Chưa khai SSI_TRADING_CONSUMER_ID và SSI_TRADING_CONSUMER_SECRET trong .env")
        if not code:
            raise SSIError("AUTH", "Cần mã PIN hoặc OTP của SSI do bạn tự nhập; hệ thống không lưu mã này")
        out, _ = self.client.request("POST", "api/v2/Trading/AccessToken", body={"consumerID": cred[0], "consumerSecret": cred[1], "twoFactorType": int(two_factor_type), "code": str(code), "isSave": False})
        self._token = (out.get("data") or {}).get("accessToken") if isinstance(out, dict) else None
        if not self._token:
            raise SSIError("AUTH", "SSI không cấp token Trading")
        return True

    def read(self, what, **params):
        if what not in READ_ONLY:
            raise SSIError("LOCKED", f"{what}: chỉ cho phép các lệnh đọc {sorted(READ_ONLY)}")
        if not self._token:
            raise SSIError("AUTH", "Chưa mở phiên đọc tài khoản (open_session)")
        if not self.account:
            raise SSIError("NOT_CONFIGURED", "Chưa khai SSI_TRADING_ACCOUNT")
        out, _ = self.client.request("GET", "api/v2/Trading/" + READ_ONLY[what], params={"account": self.account, **params}, token=self._token, ttl=5)
        return out.get("data") if isinstance(out, dict) else None
