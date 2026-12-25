"""C. Streaming giá thời gian thực của SSI. STATUS: UNVERIFIED_OR_OFFLINE: phần truyền tải chưa làm.

Đã đối chiếu tài liệu (chưa chạy): SignalR tại https://fc-datahub.ssi.com.vn/ + v2.0/signalr, hub FcMarketDataV2Hub, máy chủ gọi "Broadcast", máy khách gọi "SwitchChannels".
Kênh có dạng X:ALL, X-QUOTE:SSI, X-TRADE:ACB, MI:VN30, B:SSI.
Chưa kiểm chứng: nhịp tim và cách nối lại của V2. Python chuẩn không có máy khách SignalR/WebSocket bảo mật sẵn dùng.

Vì vậy file này chỉ có phần đã kiểm thử được mà không cần mạng: dựng tên kênh, lịch nối lại, và phát hiện luồng bị im.
connect() báo rõ là chưa làm thay vì giả vờ có dữ liệu.
"""
import re

from .http import SSIError, backoff

HUB, SERVER_METHOD, CLIENT_METHOD = "FcMarketDataV2Hub", "SwitchChannels", "Broadcast"
KINDS = ("X", "X-QUOTE", "X-TRADE", "MI", "B", "F", "R")
STALE_AFTER = 60.0                                           # không có bản tin nào trong 60 giây giờ giao dịch thì coi là mất luồng


def channel(kind, target="ALL"):
    if kind not in KINDS or not re.fullmatch(r"[A-Z0-9]{1,10}", target):
        raise ValueError("kênh không hợp lệ")
    return f"{kind}:{target}"


def reconnect_delays(n=6):
    """Lịch chờ trước mỗi lần nối lại: 1, 2, 4... tối đa 30 giây (chưa cộng nhiễu)."""
    return [backoff(i, rng=lambda: 1.0) for i in range(1, n + 1)]


def is_silent(last_message_at, now):
    return last_message_at is None or now - last_message_at > STALE_AFTER


def connect(*_, **__):
    raise SSIError("LOCKED", "Streaming SSI chưa được triển khai và chưa kiểm chứng (UNVERIFIED_OR_OFFLINE)")
