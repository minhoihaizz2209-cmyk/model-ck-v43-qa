# Hướng dẫn cho agent

- Đọc `README.md` trước. Phần lõi (`runner.py`, `engine/`, `data/platform.db`) chưa có trong bản cục bộ này.
  Không tự viết file thay thế và không giả định kết quả của chúng.
- `docs/mission/` và `docs/prompts/` là tài liệu tham khảo. Chỉ thực hiện khi người dùng yêu cầu rõ.
- Không sửa `cloud_original/`.
- Không bịa số liệu hiệu suất, winrate hay nguồn. Mọi con số phải đến từ code đã chạy và dữ liệu có thật.
- Không kết nối tài khoản giao dịch, không đặt lệnh.
- Không in hoặc commit khóa bí mật.
- Không xóa hay sửa lịch sử dự báo; sao lưu `data/platform.db` trước khi đụng tới.
