# Checkpoint, 25/12/2026

## Đang có
- Host V4 chạy với dữ liệu giả: `py -3.13 -m v4.app serve --demo`, http://127.0.0.1:8765. Host dừng khi đóng phiên Claude Code hoặc tắt máy; chạy lại bằng đúng lệnh đó.
- `data/v4.db` (dữ liệu thật) đã tạo nhưng trống.
- Kết quả test, lỗi và cách hoàn tác: `REPORT.md`. Việc còn lại: `BACKLOG.md`.

## Chờ người dùng
1. Nguồn giá thật. Đã khảo sát, chưa kết nối nguồn nào:
   - SSI FastConnect Data: API chính thức của công ty chứng khoán, cần tài khoản và đăng ký. Có `DailyOhlc`, tối đa 30 ngày mỗi lần gọi. Chưa tìm thấy điều khoản dùng dữ liệu, cần xem hợp đồng khi đăng ký.
   - vnstock: miễn phí cho cá nhân, không phải nguồn mở, không dùng thương mại; vẫn phải theo điều khoản của nguồn gốc. Trang của họ ghi bản 4.x ngừng xác thực từ 10/11/2026.
   - CSV người dùng tự xuất từ công ty chứng khoán: dùng được ngay.
2. Sao lưu ra USB hoặc cloud trước khi chia lại ổ đĩa. Không xóa phân vùng nào khi chưa có xác nhận và duyệt riêng.
3. Đăng nhập tiện ích Claude Code trong Antigravity IDE.

## Có hạn
- Lịch nghỉ Tết Nguyên đán 2027 chưa có trong `config/calendar.json` vì chưa tìm thấy thông báo của HOSE. Cần bổ sung trước 07/01/2027: từ ngày đó, dự báo 20 phiên bắt đầu chạm Tết và ngày đến hạn sẽ sai, mà sổ không cho sửa.

## Bước tiếp theo khi có giá thật
1. Nhập CSV, chạy `replay`, đọc kết quả theo từng kỳ hạn.
2. Lưu sàn của từng mã, dùng `tools/quant/trading_rules.py` để phát hiện giá vượt biên độ (hoàn tất W01).
3. Khóa tập kiểm định 30% trước khi thử bất kỳ mô hình nào (W05).
4. Bật lịch chạy hằng ngày.
