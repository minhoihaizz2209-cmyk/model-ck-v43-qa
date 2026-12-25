# Hướng dẫn mở preview (dành cho AI agent trên Antigravity Cloud)

Khi người dùng nhắn **"host cho tôi xem"** hoặc yêu cầu mở preview, **không cần đọc cả repo**. Làm đúng ba bước:

```bash
pip install -r requirements.txt      # chỉ có PyYAML; bỏ qua nếu đã cài
python host_demo.py                  # chạy ở tiền cảnh, đừng thêm tham số
```

Sau đó mở cổng preview **8000** (hoặc cổng in ở dòng `PREVIEW READY -> http://0.0.0.0:<cổng>/`) và gửi liên kết cho người dùng.

## Điều cần biết

- **Không cần `.env`, không cần API key.** Đừng tạo `.env`, đừng hỏi người dùng xin khóa. `host_demo.py` luôn chạy ở chế độ `PAPER_DEMO`: không gọi mô hình AI, không gửi cảnh báo, không đụng Drive, không có lệnh thật.
- **Không cần chuẩn bị dữ liệu.** Nếu chưa có `data/research.db`, script tự giải nén từ `demo_seed_data/` (mất vài giây).
- **Cổng:** đọc biến `PORT`, mặc định `8000`, nghe trên `0.0.0.0`. Nếu cổng bận, script tự lấy cổng kế tiếp và in ra.
- **Python:** đã kiểm thử trên Python 3.13. Nếu máy có nhiều bản, dùng bản mới nhất (`python3.13 host_demo.py`).
- **Kiểm tra nhanh:** `curl http://127.0.0.1:8000/healthz` trả `{"ok": true, "mode": "PAPER_DEMO"}`.
- **Dừng:** Ctrl+C.

## Người dùng sẽ thấy gì

- `/` là trang demo cho điện thoại, có nút **"Chạy Demo mới từ dữ liệu cũ"**. Mỗi lần bấm, hệ thống phát lại thêm một tuần giao dịch giấy trên giá lịch sử (chừng nửa phút) rồi hiện NAV, dự báo và các báo cáo tiếng Việt.
- `/terminal` là terminal V4.3 đầy đủ, ở chế độ chỉ đọc.

## Nếu có lỗi

Script được viết để không dừng khi thiếu một phần: trang `/` sẽ ghi rõ phần nào chưa dùng được và lý do. Đọc các dòng `- Dữ liệu cũ`, `- Chạy demo mới`, `- Terminal V4.3` in ra lúc khởi động trước khi sửa bất cứ thứ gì. Đừng sửa `trading/safety.py`.
