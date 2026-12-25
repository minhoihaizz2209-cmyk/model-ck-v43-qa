"""Quy tắc thị trường cổ phiếu Việt Nam dùng chung cho mọi phép tính của V4.3.

Nguồn và ngày kiểm chứng của từng con số: DESIGN_RESEARCH_V43.md, mục "Cơ chế thị trường".
Giá trong CSDL là giá ĐÃ ĐIỀU CHỈNH, đơn vị nghìn đồng. Vì vậy trần/sàn ở đây là ƯỚC TÍNH: tỷ lệ thay đổi trong ngày đúng,
nhưng không khôi phục được bước giá của giá gốc.
"""
import math

BAND = {"HOSE": 0.07, "HNX": 0.10, "UPCOM": 0.15}          # biên độ dao động giá trong ngày
LOT = 100                                                   # lô chẵn
SETTLE_SESSIONS = 2                                         # T+2: tiền bán và cổ phiếu mua về tài khoản sau 2 phiên
SELL_TAX = 0.001                                            # thuế TNCN 0,1% trên giá trị bán
DEFAULT_FEE = 0.0015                                        # phí môi giới mặc định 0,15%, chỉnh được trong Cài đặt
MIN_RR = 1.5                                                # tỷ lệ lợi nhuận/rủi ro tối thiểu trước khi cảnh báo
COLORS = ("CEILING", "UP", "REF", "DOWN", "FLOOR")          # tím, xanh lá, vàng, đỏ, xanh lơ


def exchange(symbol):
    """30 mã trong CSDL đều là VN30 nên đều niêm yết HOSE. Khi có danh mục mã từ SSI, hàm này đọc từ đó."""
    return "HOSE"


def tick(price, ex="HOSE"):
    """Bước giá (nghìn đồng)."""
    if ex != "HOSE":
        return 0.1
    return 0.01 if price < 10 else 0.05 if price < 50 else 0.1


def limits(ref, ex="HOSE"):
    """(sàn, trần) của phiên kế tiếp tính từ giá tham chiếu."""
    b, t_hi, t_lo = BAND[ex], tick(ref * (1 + BAND[ex]), ex), tick(ref * (1 - BAND[ex]), ex)
    lo, hi = round(math.ceil(ref * (1 - b) / t_lo - 1e-9) * t_lo, 2), round(math.floor(ref * (1 + b) / t_hi + 1e-9) * t_hi, 2)
    if hi <= ref:                                           # giá rất thấp: biên độ nhỏ hơn một bước giá thì trần cách tham chiếu một bước giá
        hi = round(ref + tick(ref, ex), 2)
    if lo >= ref:
        lo = round(max(tick(ref, ex), ref - tick(ref, ex)), 2)
    return lo, hi


def color(close, ref, ex="HOSE"):
    """Mã màu 5 mức. Trần/sàn chỉ được nhận khi giá cách mức trần/sàn tính được dưới nửa bước giá (G43-07); vẫn là ước tính vì giá đã điều chỉnh."""
    if not ref or close is None:
        return "REF"
    ch, half = close / ref - 1, tick(ref, ex) / 2
    lo, hi = limits(ref, ex)
    if ch > 1e-9 and close > hi - half:
        return "CEILING"
    if ch < -1e-9 and close < lo + half:
        return "FLOOR"
    return "UP" if ch > 1e-9 else "DOWN" if ch < -1e-9 else "REF"


def round_lot(shares):
    return int(shares // LOT) * LOT


def sell_costs(value_vnd, fee_rate=DEFAULT_FEE):
    """(phí, thuế) khi bán, đơn vị đồng."""
    return round(value_vnd * fee_rate), round(value_vnd * SELL_TAX)


def risk_reward(entry, target, stop):
    """Tỷ lệ lợi nhuận/rủi ro của kế hoạch ngắn hạn; None nếu thiếu số hoặc số không hợp lệ."""
    if not entry or not target or not stop or stop >= entry or target <= entry:
        return None
    return (target - entry) / (entry - stop)
