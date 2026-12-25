# model-ck V4.2

Nền tảng theo dõi danh mục mô phỏng và kiểm định dự báo cổ phiếu VN30, chạy trên máy cá nhân.
Chỉ cần Python 3.13, không có thư viện ngoài (`requirements.txt`).

**Không có giá thời gian thực** (giá dừng ở 01/08/2025). **Mô hình dự báo chưa có lợi thế** so với mốc so sánh; không phải khuyến nghị mua bán.
Chi tiết: `V42_RELEASE_REPORT.md`.

## Chạy

Một điểm khởi động duy nhất:

```powershell
cd C:\Users\Hi\Projects\model-ck-v42
powershell -ExecutionPolicy Bypass -File START_V42.ps1     # bật backend + worker, mở http://127.0.0.1:8767
powershell -ExecutionPolicy Bypass -File STOP_V42.ps1      # chỉ dừng tiến trình của V4.2
```

Máy chủ chỉ nghe trên 127.0.0.1. `START_V42.ps1` không bật trùng nếu hệ thống đã chạy.

## Giao diện

| Khu vực | Trang |
|---|---|
| OVERVIEW | Market Overview, Portfolio Summary, System Status, Daily Performance |
| INVESTMENT | Portfolio, Short-term Investment, Long-term Investment, Watchlist, Transaction History |
| INTELLIGENCE | Quant, Fundamental, Macro, News Intelligence, AI Predictions |
| AI CONTROL ROOM | Agent Monitor, Agent Activity, Model Performance, Error Analysis, Backtesting Lab |
| SYSTEM | Data Management, Database Status, System Logs, Settings, Version Information |

Mỗi vị thế tách ba loại thông tin: **dữ liệu thực tế** (sổ vị thế và giá), **nhận định AI** (output của agent), **ghi chú của bạn** (kế hoạch và ghi chú do bạn nhập).
Chức năng chưa có được ghi NOT IMPLEMENTED ngay trên trang.

## Lệnh thường dùng

```powershell
py -3.13 -m v41.repair check                      # toàn bộ test (V4, V4.1, V4.2)
py -3.13 scripts/check_v42.py                     # tính lại độc lập bằng SQL, so với API đang chạy
py -3.13 scripts/ui_check.py                      # mở từng trang bằng Chrome ẩn, bắt lỗi giao diện
py -3.13 -m v42.ingest news FILE.csv              # nạp tin tức (bắt buộc có giờ công bố)
py -3.13 -m v42.ingest fundamentals FILE.csv      # nạp chỉ số tài chính (bắt buộc có ngày công bố)
py -3.13 -m v42.backtest --rescore                # lập lại báo cáo backtest từ sổ dự báo đã khóa
```

## Cấu trúc

| Đường dẫn | Nội dung |
|---|---|
| `START_V42.ps1`, `STOP_V42.ps1` | Điểm khởi động và dừng chính thức |
| `v42/` | Bản đang dùng: agent, điều phối, worker, backtest, danh mục, máy chủ, giao diện |
| `v41/`, `v4/` | Thư viện nền mà `v42` dùng lại (kho dữ liệu, lịch giao dịch, sổ dự báo, vòng sửa lỗi). Không còn là điểm khởi động |
| `tools/quant/` | Chấm điểm dự báo, hiệu chỉnh, trạng thái thị trường, cổng chiến lược, luật giao dịch |
| `tests/`, `scripts/` | Test tự động; hai công cụ kiểm tra hệ thống đang chạy |
| `config/calendar.json` | Ngày nghỉ giao dịch, cập nhật tay |
| `models/registry.json`, `reports/` | Lịch sử phiên bản mô hình; kết quả backtest và thí nghiệm |
| `docs/v4.2/` | Kiến trúc, kết quả dọn dẹp, QA của Gemini, ảnh chụp |
| `docs/v4/`, `docs/v4.1/`, `docs/mission/`, `docs/prompts/` | Tài liệu các bản trước và yêu cầu gốc |
| `archive/` | Bản cũ không còn dùng, xếp theo loại (`docs/v4.2/CLEANUP.md`) |
| `cloud_original/` | Bản gốc từ Google Drive. Không sửa |
| `data/`, `logs/` | CSDL, sổ dự báo, log. Không đưa vào Git, không xóa |

Kiến trúc: `docs/v4.2/ARCHITECTURE.md`. Hoàn tác về trước lần dọn dẹp: `git checkout pre-cleanup-v4.2`.
