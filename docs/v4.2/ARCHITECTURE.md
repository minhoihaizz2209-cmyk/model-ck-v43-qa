# Kiến trúc model-ck V4.2

## Thành phần đang chạy
| Thành phần | Công nghệ | Tiến trình |
|---|---|---|
| Backend API | Python `http.server` (`v42/server.py`), cổng 8767, chỉ 127.0.0.1 | `python -m v42.server`, có tiến trình giám sát tự khởi động lại |
| Frontend | Một file HTML tĩnh (`v42/dashboard.html`), JavaScript thuần, không framework, không tải gì từ Internet | Do backend phục vụ |
| Database | SQLite `data/research.db` | Không có tiến trình riêng |
| AI worker | `v42/worker.py`: chạy chuỗi 8 agent khi dữ liệu đổi hoặc khi giao diện yêu cầu | `python -m v42.worker` |
| Lịch tự chạy | Chưa đăng ký với Windows Task Scheduler | OFFLINE |

`START_V42.ps1` bật backend và worker, mỗi cái trong một cửa sổ riêng. `STOP_V42.ps1` dừng đúng hai tiến trình đó.

## Luồng dữ liệu
1. Dữ liệu vào CSDL qua dòng lệnh (`v41.fetch` cho giá, `v42.ingest` cho tin và chỉ số tài chính). Mỗi dòng có nguồn và thời điểm công bố.
2. Worker thấy dữ liệu đổi thì chạy `v42.orchestrator.run`: Quant, Fundamental, Macro, News, Mô hình, Risk, Portfolio, Validation. Agent chỉ thấy dữ liệu trước 15:00 của ngày tính.
3. Chỉ khi Validation đạt, dự báo T+1, T+5, T+10 mới được khóa vào `replay_forecast`. Khi đến hạn, kết quả ghi vào `replay_outcome`.
4. Backend đọc CSDL (chỉ đọc) và trả JSON; giao diện dựng trang bằng `textContent`.

## Ba loại thông tin của danh mục (`v42/portfolio.py`)
| Loại | Nguồn | Bảng |
|---|---|---|
| Dữ liệu thực tế | Sổ vị thế mô phỏng và giá đóng cửa | `positions`, `prices` |
| Nhận định AI | Output của agent ở lượt chạy đạt kiểm định gần nhất | `agent_outputs` |
| Ghi chú của người dùng | Kế hoạch (ngắn hạn hoặc dài hạn) và ghi chú do người dùng nhập | `investment_plan`, `investment_note` |

Hệ thống không tự phân loại và không tự điền kế hoạch. Mỗi lần lưu kế hoạch là một phiên bản mới; ghi chú chỉ ghi thêm.

## Bảng chỉ ghi thêm (có trigger chặn UPDATE và DELETE)
`replay_forecast`, `replay_outcome`, `memory`, `investment_plan`, `investment_note`. `/health` báo lỗi nếu thiếu trigger nào.

## API
| Đường dẫn | Nội dung |
|---|---|
| `GET /health` | Sức khỏe, tuổi dữ liệu, khóa chống sửa |
| `GET /api/overview`, `/api/symbol?s=`, `/api/history?h=` | Thị trường, một mã, dự báo so với thực tế |
| `GET /api/portfolio`, `/api/position?s=` | Danh mục, một vị thế |
| `GET /api/agent?a=`, `/api/agents`, `/api/live` | Output một agent, các lượt chạy, trạng thái live |
| `GET /api/backtest`, `/api/memory` | Kết quả backtest, trí nhớ lỗi |
| `GET /api/system`, `/api/info` | Tiến trình, CPU, RAM, log; phiên bản, bảng CSDL, nguồn dữ liệu |
| `POST /api/run` | Xin worker chạy lại chuỗi agent |
| `POST /api/plan`, `/api/note`, `/api/lot` | Lưu kế hoạch, thêm ghi chú, thêm lô mua mô phỏng |

Mọi POST cần header `X-Requested-With: model-ck` và Host cục bộ, nên trang web khác không gọi được. Dữ liệu sai trả 400 và không ghi gì.

## Phụ thuộc giữa các gói
`v42` dùng `v41.store` (kho giá, ngành), `v41.repair` (bộ chạy test), `v4.core` (lịch giao dịch, sổ vị thế), `v4.app` (lớp máy chủ nền) và `tools/quant`.
Vì vậy `v4/` và `v41/` được giữ nguyên tại chỗ dù không còn là điểm khởi động.
