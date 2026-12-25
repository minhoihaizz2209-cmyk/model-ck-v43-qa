"""E. Đặt lệnh SSI: BỊ KHÓA. STATUS: UNVERIFIED_OR_OFFLINE.

V4.3 không có mã gửi, sửa hay hủy lệnh. Lý do:
- SSI không công bố môi trường thử (sandbox) cho API V2; môi trường UAT của V3 mới được thông báo, chưa có địa chỉ.
- Lệnh phải ký RSA-SHA256 (header X-Signature); thư viện chuẩn của Python không có RSA.
- Chưa có khóa thật để kiểm chứng.
Tên endpoint theo tài liệu SSI (NewOrder, ModifyOrder, CancelOrder) chỉ được ghi trong SSI_INTEGRATION_REPORT.md, không xuất hiện trong mã chạy được.

Thứ làm được ở đây là xem trước một lệnh: kiểm tra lô chẵn, biên độ và ước tính phí, thuế. Kết quả luôn mang nhãn SIMULATED.
"""
from .. import rules
from . import config
from .http import SSIError


def preview(side, symbol, quantity, price, ref, fee_rate=rules.DEFAULT_FEE):
    """Kiểm tra một lệnh định đặt theo quy tắc thị trường. Không gửi đi đâu."""
    ex = rules.exchange(symbol)
    lo, hi = rules.limits(ref, ex)
    problems = []
    if side not in ("BUY", "SELL"):
        problems.append("lệnh phải là BUY hoặc SELL")
    if quantity <= 0 or quantity % rules.LOT:
        problems.append(f"số lượng phải là bội số của {rules.LOT}")
    if not lo <= price <= hi:
        problems.append(f"giá ngoài biên độ {lo:g} đến {hi:g}")
    value = round(quantity * price * 1000)
    fee, tax = rules.sell_costs(value, fee_rate) if side == "SELL" else (round(value * fee_rate), 0)
    return {"data_status": "SIMULATED", "sent": False, "valid": not problems, "problems": problems, "value": value, "fee": fee, "tax": tax,
            "net": value - fee - tax if side == "SELL" else value + fee, "floor": lo, "ceiling": hi, "exchange": ex}


def place_order(*_, **__):
    """Luôn từ chối, kể cả khi SSI_TRADING_EXECUTION_ENABLED=true."""
    raise SSIError("LOCKED", "Đặt lệnh thật không có trong V4.3" + (" (công tắc SSI_TRADING_EXECUTION_ENABLED đang bật nhưng bị bỏ qua)" if config.execution_enabled() else ""))
