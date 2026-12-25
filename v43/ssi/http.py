"""Lớp gọi HTTP dùng chung cho SSI: thử lại có lùi dần, tôn trọng giới hạn tần suất, bộ nhớ đệm có thời hạn, log không chứa bí mật."""
import json
import logging
import random
import time
import urllib.error
import urllib.parse
import urllib.request

log = logging.getLogger("ssi")
RETRY_STATUS = (429, 500, 502, 503, 504)


class SSIError(Exception):
    """Lỗi có cấu trúc: kind là NOT_CONFIGURED, AUTH, RATE_LIMIT, UPSTREAM, NETWORK, BAD_RESPONSE hoặc LOCKED."""

    def __init__(self, kind, message, status=None):
        super().__init__(message)
        self.kind, self.status = kind, status


def backoff(attempt, base=1.0, cap=30.0, retry_after=None, rng=random.random):
    """Thời gian chờ trước lần thử thứ `attempt` (từ 1): lùi dần theo cấp số nhân, có nhiễu; ưu tiên Retry-After của máy chủ."""
    if retry_after is not None:
        try:
            return min(cap, max(0.0, float(retry_after)))
        except (TypeError, ValueError):                     # Retry-After dạng ngày giờ HTTP: bỏ qua, dùng lùi dần (G43-17)
            pass
    return min(cap, base * 2 ** (attempt - 1)) * (0.5 + rng() / 2)


class Client:
    def __init__(self, base, opener=urllib.request.urlopen, sleep=time.sleep, clock=time.monotonic, tries=4, timeout=20):
        self.base, self.opener, self.sleep, self.clock, self.tries, self.timeout = base, opener, sleep, clock, tries, timeout
        self.cache, self.calls = {}, 0

    def request(self, method, path, params=None, body=None, token=None, ttl=0, valid=None):
        """Trả (dữ liệu JSON, thông tin nguồn). ttl > 0 thì kết quả GET được giữ lại chừng đó giây, nhưng chỉ khi valid(kết quả) đúng (G43-11)."""
        url = self.base + path + ("?" + urllib.parse.urlencode(params) if params else "")
        key = (method, url)
        if ttl and key in self.cache and self.clock() - self.cache[key][0] < ttl:
            return self.cache[key][1], {"cached": True, "age_seconds": round(self.clock() - self.cache[key][0], 1), "url": self.base + path}
        headers = {"Accept": "application/json", "User-Agent": "model-ck-local/4.3"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if token:
            headers["Authorization"] = "Bearer " + token
        data = json.dumps(body).encode() if body is not None else None
        for attempt in range(1, self.tries + 1):
            self.calls += 1
            try:
                with self.opener(urllib.request.Request(url, data=data, headers=headers, method=method), timeout=self.timeout) as f:
                    out = json.loads(f.read().decode("utf-8"))
                if ttl and (valid is None or valid(out)):
                    self.cache[key] = (self.clock(), out)
                return out, {"cached": False, "age_seconds": 0, "url": self.base + path}
            except urllib.error.HTTPError as e:
                if e.code in (401, 403):
                    raise SSIError("AUTH", f"SSI từ chối xác thực (HTTP {e.code}) tại {path}", e.code) from None
                if e.code not in RETRY_STATUS or attempt == self.tries:
                    raise SSIError("RATE_LIMIT" if e.code == 429 else "UPSTREAM", f"SSI trả HTTP {e.code} tại {path}", e.code) from None
                wait = backoff(attempt, retry_after=e.headers.get("Retry-After") if e.headers else None)
                log.warning("SSI HTTP %s tại %s, thử lại lần %s sau %.1f giây", e.code, path, attempt + 1, wait)
                self.sleep(wait)
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                if attempt == self.tries:
                    raise SSIError("NETWORK", f"Không kết nối được SSI tại {path}: {type(e).__name__}") from None
                self.sleep(backoff(attempt))
            except (ValueError, UnicodeDecodeError):
                raise SSIError("BAD_RESPONSE", f"SSI trả dữ liệu không phải JSON tại {path}") from None
