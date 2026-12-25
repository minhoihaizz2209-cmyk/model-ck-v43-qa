# model-ck V4

Nền tảng theo dõi danh mục và kiểm định dự báo cổ phiếu, chạy trên máy cá nhân. Chỉ cần Python 3.13, không cần thư viện ngoài.

Ngày 25/12/2026 người dùng quyết định bỏ phần lõi cũ (`runner.py`, `engine/`, `data/platform.db`) nằm trong máy ảo Antigravity và dùng V4.
Vì vậy 96 dự báo cũ và mô hình cũ không được mang sang. Các con số cũ như winrate 60% không áp dụng cho V4.

## Chạy

```powershell
cd C:\Users\Hi\Projects\model-ck
py -3.13 -m v4.app serve --demo      # xem thử với dữ liệu GIẢ
py -3.13 -m v4.app serve             # dữ liệu thật, trống cho tới khi nhập giá
```

Mở http://127.0.0.1:8765. Máy khác trong mạng không truy cập được. Dừng bằng Ctrl+C.

## Dùng với dữ liệu thật

```powershell
py -3.13 -m v4.app import-prices gia.csv --source "tên nguồn"   # cột: symbol,date,close
py -3.13 -m v4.app import-positions vithe.csv                     # cột: book,lot_id,symbol,quantity,buy_price,buy_date
py -3.13 -m v4.app daily                                          # sau 15:00: chốt dự báo đến hạn, phát hành dự báo mới
py -3.13 -m v4.app replay                                         # backtest baseline
```

- `date` dạng YYYY-MM-DD, giá theo đồng, `book` là REAL hoặc SIM.
- Giá phải cùng một cơ sở điều chỉnh. V4 không tự xử lý cổ tức hay chia tách.
- Nhập lại giá khác với giá đã lưu sẽ bị báo xung đột, không ghi đè.
- Dự báo cần ít nhất 120 phiên giá mỗi mã (kỳ 5, 10, 20 phiên cũng tính từ mốc này).

## Cấu trúc

| Đường dẫn | Nội dung |
|---|---|
| `v4/` | Lõi, máy chủ và dashboard |
| `tests/`, `scripts/check_host.py` | Test tự động; kiểm tra độc lập host đang chạy |
| `config/calendar.json` | Ngày nghỉ giao dịch, phải cập nhật tay |
| `tools/quant/` | Sổ dự báo, chấm điểm, luật giao dịch; `kb/` là kho tri thức D2 đến D6 |
| `automation_guard.py`, `automation.json` | Bộ chạy lịch, chưa đăng ký chạy cùng Windows |
| `docs/v4/` | Backlog, báo cáo, checkpoint |
| `docs/mission/`, `docs/prompts/` | Tài liệu yêu cầu gốc |
| `cloud_original/` | Bản gốc từ Google Drive kèm SHA-256. Không sửa |
| `data/`, `logs/` | Dữ liệu cục bộ, không đưa vào Git |

## V4.1

Phòng thí nghiệm dự báo ở nhánh `v4.1`: `py -3.13 -m v41.server --supervise`, mở http://127.0.0.1:8766. Kết quả: `docs/v4.1/REPORT.md`. Dữ liệu: VN30 từ bolongv (MIT), chỉ số từ keithvo (ODbL/DbCL), đều trên Kaggle.

## V4.2

Chạy live trên máy: `powershell -ExecutionPolicy Bypass -File START_V42.ps1` (mở http://127.0.0.1:8767), dừng bằng `STOP_V42.ps1`. Xem `V42_RELEASE_REPORT.md`.
