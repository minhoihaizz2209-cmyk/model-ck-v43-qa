# model-ck V4.2: báo cáo phát hành (25/12/2026)

## Kết luận
V4.2 chạy được ở chế độ live trên máy này: backend, worker điều phối agent và dashboard đều đang hoạt động, 22/22 nhóm test đạt (bản 4.2.1).
Mô hình dự báo **chưa có lợi thế**: đúng hướng ngoài mẫu 51,5% đến 54,2%, không kỳ hạn nào hơn mốc so sánh, mục tiêu 70% không đạt.
Không có giá thời gian thực: dữ liệu giá dừng ở 01/08/2025.

## Khởi động lần sau
```powershell
cd C:\Users\Hi\Projects\model-ck-v42
powershell -ExecutionPolicy Bypass -File START_V42.ps1
powershell -ExecutionPolicy Bypass -File STOP_V42.ps1
```
`START_V42.ps1` kiểm tra CSDL, bật backend (cổng 8767, chỉ localhost) và worker trong hai cửa sổ riêng, không bật trùng, rồi mở trình duyệt vào `http://127.0.0.1:8767/#market`.
`STOP_V42.ps1` chỉ dừng các tiến trình `v42.server` và `v42.worker`.

## Tính năng mới
| Phần | Nội dung |
|---|---|
| 8 agent (`v42/agents.py`) | Quant, Fundamental, Macro, News, Mô hình, Risk, Portfolio, Validation. Một schema output chung, log riêng ở `logs/agents/` |
| Điều phối (`v42/orchestrator.py`) | Chạy theo thứ tự, cô lập lỗi từng agent, chỉ khóa dự báo khi Validation đạt, ghi kết quả thực tế khi dự báo đến hạn |
| Worker (`v42/worker.py`) | Tiến trình nền: chạy lại chuỗi agent khi dữ liệu đổi hoặc khi dashboard yêu cầu; ghi trạng thái thật vào `data/run/worker.json` |
| Backtest (`v42/backtest.py`) | T+1, T+5, T+10 hằng ngày; chia train/val/test theo thời gian; theo ngành và trạng thái thị trường; phân loại sai số; `--rescore` lập lại báo cáo từ sổ đã khóa |
| Vòng phản hồi | Loại sai lặp lại được ghi vào trí nhớ dưới dạng đề xuất. Không tự sửa mô hình |
| Lịch sử phiên bản | `models/registry.json` |
| Nạp dữ liệu (`v42/ingest.py`) | Tin tức và chỉ số tài chính, bắt buộc có thời điểm công bố, đổi múi giờ về giờ Việt Nam |
| Dashboard (`v42/dashboard.html`) | 7 thẻ: Hệ thống (live), Thị trường, Chi tiết mã, Lịch sử dự báo, Backtest, AI Agent (live), Học và phiên bản |
| Giám sát live (`v42/sysinfo.py`, `/api/system`, `/api/live`) | PID, cổng, CPU, RAM, số request, log, trạng thái từng agent. Thành phần chưa có ghi NOT IMPLEMENTED |

## Kết quả backtest (mô hình `v42_baseline`, 30 mã VN30, giá thật trong quá khứ)
Ngoài mẫu: 22/03/2024 đến 31/07/2025.

| Kỳ hạn | Dự báo | Đúng hướng (khoảng 95%) | Luôn đoán tăng | Brier / mốc | So với mốc | Mục tiêu 70% |
|---|---|---|---|---|---|---|
| T+1 | 10.170 | 51,5% (50,0–53,0) | 50,7% | 0,6136 / 0,6062 | Kém mốc | Dưới 60% |
| T+5 | 10.050 | 52,7% (49,5–55,8) | 52,6% | 0,6440 / 0,6461 | Không khác | Dưới 60% |
| T+10 | 9.900 | 54,2% (49,5–59,0) | 54,0% | 0,6542 / 0,6672 | Không khác | Chưa chứng minh |

- Chiến lược mô phỏng hằng tuần (5 mã, phí và trượt giá 0,60% mỗi vòng): +8,3% trong 70 tuần, 52,9% tuần có lãi (khoảng 95%: 41,3–64,1%). Cổng chiến lược: chưa chứng minh, có thể chỉ là may mắn.
- Giai đoạn ngoài mẫu trùng tập khóa V4.1 đã xem một lần. V4.2 không chọn hay chỉnh gì dựa trên nó.
- Giới hạn dữ liệu: danh sách mã là VN30 của năm 2025 (thiên lệch sống sót), giá đã điều chỉnh về sau.

## Test đã chạy
| Kiểm tra | Kết quả |
|---|---|
| `py -3.13 -m v41.repair check` (V4, V4.1, V4.2) | 21/21 nhóm đạt |
| `tests/test_v42.py` | 22 test đạt |
| `scripts/check_v42.py` (tính lại bằng SQL riêng, so với API đang chạy) | 14/14 khớp |
| `--rescore` | cho đúng các số cũ, không ghi thêm dòng nào |
| START, START lần hai (không bật trùng), STOP, START lại | đạt; máy chủ 8765 và 8766 không bị ảnh hưởng |
| Nút "Chạy chuỗi agent ngay" trên hệ thống thật | 202, worker chạy xong sau khoảng 1,4 giây; thiếu header thì 403 |
| Ảnh chụp các thẻ bằng Chrome headless, không có lỗi console | `docs/v4.2/screenshots/` |

## Gemini QA (`docs/v4.2/QA_GEMINI.md`, nhánh `gemini-swarm`)
Gemini chạy qua `agy` ở chế độ chỉ đọc (Gemini CLI chưa đăng nhập). Nó nêu 19 phát hiện, chỉ đọc code, không chạy test.
Tôi viết test tái hiện trước: 8/8 test hỏng trước khi sửa, đạt sau khi sửa (`tests/test_v42.py`, lớp `GeminiQA`).

| ID | Phát hiện | Xử lý |
|---|---|---|
| QA-01 | Mức lỗ 5 phiên của Risk bằng 0 khi chuỗi dưới 505 phiên | Đã sửa |
| QA-02 | Bỏ múi giờ và cắt giây khi nạp tin: tin sau giờ đóng cửa có thể lọt vào | Đã sửa |
| QA-03 | Chạy lại ngày quá khứ vẫn trích báo cáo lập sau ngày đó | Đã sửa |
| QA-05, 06 | Nhiều lô cùng mã bị ghi đè; biến động danh mục khớp sai ngày | Đã sửa |
| QA-07 | Các ngày chồng lấn bị đếm là cụm độc lập | Đã sửa |
| QA-08 | P/E: thứ tự khi trùng ngày công bố | Đã sửa thứ tự; đơn vị và kỳ báo cáo vẫn chỉ là cảnh báo |
| QA-09, 10 | Hỏng khi USD/VND quá ngắn, CSDL rỗng, ô CSV trống | Đã sửa |
| QA-11 | Dashboard hiển thị output của lượt chạy bị bác bỏ | Đã sửa |
| QA-12 | `/health` không kiểm tra khóa chống sửa sổ dự báo | Đã sửa |
| QA-13, 14, 16, 19 | Thiếu trạng thái thị trường khi khóa; lỗi hiển thị khi thiếu giá; kiểm tra giờ của sự kiện; các trường hợp biên | Đã sửa |
| QA-04 | Không có khoảng đệm giữa train/val/test | Chưa sửa: V4.2 không khớp tham số nào trên train hay val. Bắt buộc thêm trước khi có mô hình được huấn luyện |
| QA-15, 17, 18 | Mốc Brier với mã ngừng giao dịch; `Panel.view` còn giữ chỉ số đầy đủ; RSI trung bình đơn | Chưa sửa; RSI đã ghi rõ trên giao diện |

Gemini chưa xem lại sau khi sửa.

## Lỗi khác đã sửa
- Hai lượt chạy trong cùng một giây bị trùng mã lượt chạy.
- Tham số sai trả 500 kèm traceback; giờ trả 400.
- "Dự báo mới nhất" trên trang hệ thống lấy nhầm dòng của backtest.

## Chưa hoàn thành
| Thành phần | Tình trạng |
|---|---|
| Giá thời gian thực | NOT IMPLEMENTED: chưa có nguồn được phép dùng |
| Agent Fundamental, News | Code và test đã có, chưa có dữ liệu nên trả "Thiếu dữ liệu" |
| Chấm cảm xúc tin tức | NOT IMPLEMENTED |
| Agent LLM chạy nền | NOT IMPLEMENTED: 9 file trong `.claude/agents/` chỉ dùng khi gọi từ Claude Code |
| Portfolio đề xuất tỷ trọng | Cố ý tắt cho tới khi cổng chiến lược đạt |
| Tự khởi động cùng Windows | Chưa đăng ký Task Scheduler |
| Macro: lãi suất, lạm phát, GDP | Chưa có dữ liệu |

## Vấn đề còn tồn tại
- Máy đang dùng khoảng 91% RAM (10,6/11,7 GB). Backend và worker chỉ chiếm khoảng 60 MB.
- Tường lửa Windows đang tắt ở mạng Private và Public. Máy chủ chỉ nghe trên 127.0.0.1.
- Hai máy chủ cũ (8765 V4 dữ liệu giả, 8766 V4.1) chạy trong phiên Claude Code và sẽ dừng khi đóng phiên. V4.2 chạy trong cửa sổ riêng nên không phụ thuộc phiên.
- `SWARM_PLAN.md` và nhánh `gemini-swarm` không tồn tại trước lần chạy này; tôi đã tạo cả hai.

## File thay đổi so với V4.1 (`git diff --stat v4.1-final`)
- Mới: `v42/` (agents, orchestrator, worker, backtest, ingest, server, sysinfo, db, dashboard), `tests/test_v42.py`, `scripts/check_v42.py`, `START_V42.ps1`, `STOP_V42.ps1`, `start_v42.cmd`, `SWARM_PLAN.md`, `models/registry.json`, `reports/v42/backtest.json`, `docs/v4.2/`.
- Sửa: `v41/repair.py` (thêm nhóm test V4.2), `tests/test_v41_server.py` (test canh gác nhận lớp nền mới), `.gitignore`, `README.md`, `AGENTS.md`.
- Không đổi: V4 và V4.1 còn lại, dữ liệu, các dự báo đã khóa. Hoàn tác: `git checkout v4.1-final`.

## Hướng V4.3
1. Nguồn giá sau 01/08/2025 có quyền sử dụng, rồi cho worker ghi dự báo tiến mỗi ngày và chấm khi đến hạn.
2. Nạp báo cáo tài chính và tin tức có ngày công bố; kiểm định thành yếu tố mới trên giai đoạn chưa ai xem.
3. Thêm khoảng đệm giữa các tập (QA-04) trước khi huấn luyện bất kỳ mô hình nào.
4. Đăng ký tự khởi động cùng Windows nếu muốn chạy thường trực.

## Bản 4.2.1: hoàn thiện giao diện, dọn dẹp, phân loại danh mục (25/12/2026)

### Giao diện mới
- Sidebar 5 khu vực, 24 trang, mỗi trang có đường dẫn riêng (`#market`, `#portfolio`, ...) và hai trang chi tiết (`#symbol/MÃ`, `#position/MÃ`).
- Bốn ô tóm tắt luôn hiện ở đầu trang: hệ thống, tuổi dữ liệu, danh mục mô phỏng, chất lượng mô hình.
- Chế độ sáng, tối hoặc theo hệ điều hành; bảng, bộ lọc và nhãn trạng thái dùng chung một kiểu.
- Trang không có dữ liệu ghi rõ lý do; chức năng chưa làm ghi NOT IMPLEMENTED kèm cách làm thay.

### Phân loại danh mục (`v42/portfolio.py`)
- Mỗi vị thế xếp vào Ngắn hạn hoặc Dài hạn do người dùng chọn; hệ thống không tự xếp.
- Ngắn hạn: luận điểm, thời gian nắm giữ, mức rủi ro, giá mục tiêu, giá cắt lỗ, điều kiện thoát, ngày xem lại.
- Dài hạn: luận điểm, đánh giá cơ bản, chất lượng doanh nghiệp, tiềm năng tăng trưởng, định giá, cổ tức, rủi ro dài hạn, lịch xem lại.
- Ghi chú theo loại: lý do mua, giả thuyết, điều kiện khiến giả thuyết sai, dữ liệu cần theo dõi, kế hoạch mua thêm, kế hoạch thoái vốn.
- Ba loại thông tin tách riêng trên mọi trang: dữ liệu thực tế, nhận định AI, ghi chú của người dùng.
- Kế hoạch lưu theo phiên bản, ghi chú chỉ ghi thêm (trigger chặn sửa và xóa).

### Dọn dẹp
Xem `docs/v4.2/CLEANUP.md`. 23 file bản cũ chuyển vào `archive/` theo 5 nhóm; `start_v42.cmd` bị gỡ để chỉ còn một điểm khởi động. Mốc hoàn tác: tag `pre-cleanup-v4.2`.
Không đụng tới `data/`, `logs/`, sổ dự báo, `cloud_original/` và các worktree khác.

### Test của bản 4.2.1
| Kiểm tra | Kết quả |
|---|---|
| `py -3.13 -m v41.repair check` | 22/22 nhóm đạt (thêm nhóm `Portfolio`, 5 test) |
| `scripts/check_v42.py` | khớp, thoát mã 0 |
| `scripts/ui_check.py` (Chrome ẩn, 26 trang) | không trang nào hỏng, không lỗi JavaScript, không tràn ngang ở 1440 và 1100 px |
| Lưu kế hoạch và ghi chú qua form trong trình duyệt | đạt, chạy trên bản sao CSDL; CSDL thật không bị ghi dữ liệu thử |

### Giới hạn của bản 4.2.1
| Mục | Tình trạng |
|---|---|
| Sổ giao dịch | Chỉ ghi lô mua mô phỏng. Bán, lãi/lỗ đã thực hiện, phí, thuế: NOT IMPLEMENTED |
| Watchlist tự chọn | NOT IMPLEMENTED: watchlist là cả 30 mã có giá |
| Cổ tức, đánh giá cơ bản của vị thế dài hạn | Do người dùng nhập; hệ thống chưa có dữ liệu báo cáo tài chính |
| Daily Performance | Là phiên gần nhất có giá (01/08/2025), không phải hôm nay |
| Nạp dữ liệu, chạy backtest, sao lưu từ giao diện | NOT IMPLEMENTED: dùng dòng lệnh |
| Màn hình hẹp hơn 900 px | Sidebar chuyển lên đầu trang; chưa tối ưu cho điện thoại |
| Gemini | Chưa xem lại bản 4.2.1 |
