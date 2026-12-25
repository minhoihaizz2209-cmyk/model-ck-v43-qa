# Kiểm kê V4.1 và lộ trình V4.2 (25/12/2026)

## Kiểm kê V4.1
| Hạng mục | Tình trạng |
|---|---|
| Đang hoạt động | Kho dữ liệu chỉ ghi thêm (`v41/store.py`), thí nghiệm có đăng ký trước (`v41/experiment.py`), chấm điểm (`tools/quant/forecast_eval.py`), cổng chiến lược, vòng sửa lỗi (`v41/repair.py`), trí nhớ có phiên bản (`v41/learn.py`), máy chủ có giám sát (`v41/server.py`) |
| Chưa hoàn thiện | Agent là các hàm chung một file, không có schema hay log riêng. Không có agent danh mục và kiểm định. Không có đường nạp tin tức hay báo cáo tài chính. Chỉ có dự báo theo tuần, không có T+1, T+5, T+10 hằng ngày. Dashboard không có watchlist, giá mua mô phỏng, chi tiết từng mã |
| Lỗi logic tài chính | Các lỗi V4.1 (giá vào lệnh, hòa điểm, phí của danh mục đối chứng, hiệu chỉnh học trên đầu ra của chính nó) đã sửa ở V4.1. Trong V4.2: P/E chỉ tính được trên giá đã điều chỉnh, nên gắn cảnh báo thay vì coi là số đúng |
| Điểm nghẽn | Backtest hằng ngày một luồng mất khoảng 63 giây. Gắn nhãn trạng thái thị trường mất 0,7 giây mỗi lượt chạy |
| Dữ liệu giả lập | Máy chủ V4 (cổng 8765) dùng dữ liệu TEST giả. Sổ vị thế là mô phỏng. Không có giá thời gian thực: giá thật dừng ở 01/08/2025 |
| Nguy cơ rò rỉ | Danh sách mã là VN30 của năm 2025 (thiên lệch sống sót). Giá đã điều chỉnh về sau. Giai đoạn ngoài mẫu đã được xem một lần ở V4.1, nên V4.2 không được chọn gì dựa trên nó |

## Kiến trúc V4.2
Giữ nguyên V4 và V4.1, thêm gói `v42/`:

| File | Vai trò |
|---|---|
| `v42/agents.py` | 8 thành phần (Quant, Fundamental, Macro, News, Mô hình, Risk, Portfolio, Validation), một schema output chung, log riêng ở `logs/agents/` |
| `v42/orchestrator.py` | Chạy theo thứ tự, cô lập lỗi từng agent, chỉ khóa dự báo khi Validation đạt |
| `v42/backtest.py` | Backtest hằng ngày T+1, T+5, T+10; chia train/val/test theo thời gian; phân loại sai số; vòng phản hồi vào trí nhớ; lịch sử phiên bản mô hình |
| `v42/ingest.py` | Nạp tin tức và chỉ số tài chính, bắt buộc có thời điểm công bố |
| `v42/server.py`, `v42/dashboard.html` | Máy chủ localhost chỉ đọc, tự mở trình duyệt, dashboard 6 thẻ |

Quy tắc: tín hiệu chưa chứng minh thì trọng số 0. Portfolio không đề xuất tỷ trọng khi cổng chiến lược chưa đạt. Vòng phản hồi chỉ ghi đề xuất; thay đổi mô hình phải qua kiểm định ngoài mẫu và `v41.repair`.

## Lộ trình
| Bước | Việc | Trạng thái |
|---|---|---|
| 1 | Agent có schema, log, điều phối, kiểm định | Xong |
| 2 | Lịch sử dự báo T+1/T+5/T+10, backtest, phân loại sai số | Xong |
| 3 | Đường nạp tin tức và báo cáo tài chính theo ngày công bố | Xong phần code, chưa có dữ liệu |
| 4 | Dashboard và khởi chạy tự mở trình duyệt | Xong |
| 5 | Gemini QA độc lập | Xem `QA_GEMINI.md` |
| 6 | Giá sau 01/08/2025, dự báo tiến hằng ngày | Chờ nguồn dữ liệu (V4.3) |
| 7 | Kiểm định yếu tố từ tin tức và báo cáo tài chính trên giai đoạn mới | V4.3 |
