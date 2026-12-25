"""A. Xác thực SSI FastConnect V2: xin token, theo dõi hạn, xin lại khi hết hạn hoặc khi bị từ chối.

Đã đối chiếu (DOCS_VERIFIED): POST api/v2/Market/AccessToken với consumerID, consumerSecret; token nằm ở data.accessToken; gửi kèm dạng "Authorization: Bearer".
Chưa kiểm chứng: thời hạn token Data (SSI không công bố). Vì vậy dùng thời hạn thận trọng SSI_DATA_TOKEN_TTL_SECONDS và xin lại một lần nếu gặp 401.
Token Trading (cần PIN/OTP) KHÔNG được xin ở đây: xem account_portfolio.py.
"""
import time

from . import config
from .http import Client, SSIError

TOKEN_PATH = "api/v2/Market/AccessToken"


class DataAuth:
    def __init__(self, client=None, credentials=None, clock=time.monotonic):
        self.client, self._cred, self.clock = client or Client(config.DATA_BASE), credentials, clock
        self._token, self._at = None, 0.0
        self.ttl = float(config.get("SSI_DATA_TOKEN_TTL_SECONDS", "1500"))

    def token(self, force=False):
        if self._token and not force and self.clock() - self._at < self.ttl:
            return self._token
        cred = self._cred or config.data_credentials()
        if not cred:
            raise SSIError("NOT_CONFIGURED", "Chưa khai SSI_DATA_CONSUMER_ID và SSI_DATA_CONSUMER_SECRET trong .env")
        out, _ = self.client.request("POST", TOKEN_PATH, body={"consumerID": cred[0], "consumerSecret": cred[1]})
        tok = (out.get("data") or {}).get("accessToken") if isinstance(out, dict) else None
        if not tok:
            raise SSIError("AUTH", "SSI không trả accessToken: " + str((out or {}).get("message", "không rõ lý do"))[:120])
        self._token, self._at = tok, self.clock()
        return tok

    def expires_in(self):
        return max(0.0, self.ttl - (self.clock() - self._at)) if self._token else 0.0
