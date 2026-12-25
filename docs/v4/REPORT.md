# Báo cáo V4, 25/12/2026

## Kiến trúc

`CSV có ghi nguồn` -> `v4/core.py` (kiểm tra, SQLite) -> sổ dự báo và backtest -> `v4/app.py` (HTTP, chỉ 127.0.0.1, chỉ đọc) -> `v4/dashboard.html`

- Mỗi DB mang một nhãn, FACT hoặc TEST. Mở sai nhãn thì chương trình từ chối.
- Mô hình duy nhất là `baseline_v1`: tần suất lịch sử, dùng làm mốc so sánh. Nó không có tín hiệu và không phải khuyến nghị mua bán.
- Máy chủ mở DB ở chế độ chỉ đọc và không có API ghi.

## Sổ lỗi

| Lỗi | Bằng chứng | Xử lý |
|---|---|---|
| `automation_guard.py` không chạy trên Windows | Dùng `fcntl`, `os.killpg` | Thêm nhánh Windows, giữ nhánh Linux |
| Sổ mới có 1 ngày kết quả làm hỏng dashboard | `NaN` không hợp lệ trong JSON; test tái hiện | Đổi thành `null` |
| Mở hai tab cùng lúc có thể báo "Failed to fetch" | Ảnh chụp; test 40 kết nối bị từ chối | Tăng hàng đợi từ 5 lên 128 |
| `automation.json` gọi `runner.py` không tồn tại | File thiếu | Trỏ sang `v4.app daily` |

## Kết quả kiểm tra

- Đạt: 14/14 test, không test nào bị bỏ qua.
- Đạt: `scripts/check_host.py` trên host đang chạy, lãi/lỗ tính lại bằng SQL riêng.
- Đạt: tắt và bật lại host, dữ liệu còn nguyên.
- Đạt: bộ chạy lịch chạy một lượt `daily` trên DB thật đang trống.
- Backtest trên dữ liệu GIẢ (bước ngẫu nhiên): không kỳ hạn nào hơn mốc; kỳ 20 phiên kém mốc. Kết quả này chỉ kiểm tra công cụ, không nói gì về thị trường.

Chưa chạy:
- Mọi phép đo trên giá thật. Chưa có kết luận nào về độ chính xác.
- Nhánh Linux của `automation_guard.py` sau khi vá.
- `calibrate.py`, `strategy_gate.py`, `regime.py`, `system_audit.py`, `install_kb.py`, `kb_audit.py`, `mission_check.py`: mới biên dịch.
- Tiện ích Claude Code trong IDE: đã cài, chưa đăng nhập, chưa thử tác vụ.

## Thay đổi

- Mới: `v4/`, `tests/`, `scripts/check_host.py`, `config/calendar.json`, `.vscode/tasks.json`, `docs/v4/`.
- Sửa: `automation_guard.py`, `automation.json`, `.gitignore`, `README.md`, `AGENTS.md`.
- Ngoài dự án: cài Python 3.13.17, Git 2.56.1, tiện ích `anthropic.claude-code` 2.1.358 cho Antigravity IDE.
- `agy plugin import claude` đã chạy và trả lời "No claude extensions found", nên không nhập gì.

## Hoàn tác

- Xem bản gốc: `git show pre-v4:automation_guard.py`, hoặc dùng `cloud_original/`.
- Đưa file về bản gốc: `git checkout pre-v4 -- automation_guard.py automation.json`.
- Gỡ tiện ích IDE: `antigravity-ide --uninstall-extension anthropic.claude-code`.
- Bản sao cấu hình agy: `C:\Users\Hi\Projects\_backup_gemini_config_20261225`.
- Dữ liệu trong `data/` không nằm trong Git, cần sao lưu riêng.
