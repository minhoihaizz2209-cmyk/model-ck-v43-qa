# MODEL-CK V4.3.0: báo cáo phát hành

Ngày 25/12/2026. Môi trường: STAGING (máy cá nhân, chỉ nghe ở `127.0.0.1`). Nhánh `v4.3`, worktree `C:\Users\Hi\Projects\model-ck-v43`.

Mọi con số dưới đây lấy từ lệnh đã chạy thật trên máy này trong ngày phát hành. Chỗ nào chưa kiểm chứng được thì ghi rõ là chưa.

## 1. Kết luận

V4.3.0 chạy được tại `http://127.0.0.1:8768`, đủ 10 phân hệ, và qua toàn bộ kiểm tra ở mục 3. Đợt QA đối kháng của Gemini kết luận bản 285831e **chưa đủ điều kiện phát hành** (2 lỗi nghiêm trọng, 11 lỗi mức cao, 8 lỗi mức vừa); cả 13 lỗi nghiêm trọng và mức cao đã được sửa kèm test tái hiện trước khi nâng số phiên bản.

Ba điều người dùng cần biết trước khi dùng:

- **Không có giá thời gian thực.** Giá mới nhất là phiên 01/08/2025 (cũ 511 ngày). Trang nào cũng có băng cảnh báo này.
- **Danh mục là sổ mô phỏng** do người dùng tự ghi. Hệ thống không nối tài khoản và không có mã đặt lệnh.
- **Mô hình dự báo chưa chứng minh được lợi thế.** T+5 ngoài mẫu đúng hướng 5.102/9.680 = 52,7%, không hơn mốc so sánh. Không có tuyên bố nào về win rate.

## 2. Mốc và checkpoint Git

| Mốc | Nội dung | Checkpoint |
|---|---|---|
| Trước V4.3 | V4.2.1 | tag `checkpoint-pre-v43` (a318979) |
| M0–M3 | Kiến trúc, phong bì nguồn dữ liệu, sổ mô phỏng, bảng giá, tin tức, ngân sách, lớp SSI chỉ đọc, giao diện 10 phân hệ | commit 285831e |
| QA | Báo cáo của Gemini trên nhánh `v4.3-qa` | commit 31ac896, merge vào `v4.3` |
| M4–M6 | Sửa theo QA, kiểm thử, tài liệu, phát hành | commit của báo cáo này |

Số build trên trang (`672d5f9.4` lúc kiểm tra cuối) đọc từ `.git` tại thời điểm máy chủ khởi động, nên sau commit phát hành nó sẽ đổi; số phiên bản `4.3.0` thì cố định trong `config/version.json`.

## 3. Lệnh đã chạy và kết quả

Python 3.13, `PYTHONUTF8=1`, thư mục làm việc là gốc worktree.

| # | Lệnh | Kết quả |
|---|---|---|
| 1 | `python -m unittest tests.test_v43_qa tests.test_v43.Web` trên mã **trước khi sửa** | 27 test: 14 không đạt, 9 lỗi, 4 đạt. Cả 23 test mới đều hỏng đúng ở lỗi Gemini mô tả. `test_writes` cũng hỏng vì phụ thuộc worker thật đang chạy (đã sửa test, xem mục 5) |
| 2 | `python -W error::ResourceWarning -m unittest tests.test_v43_qa tests.test_v43` sau khi sửa | 43 test, OK |
| 3 | `python -W error::ResourceWarning -m v41.repair check` (số phiên bản đã là 4.3.0) | 34/34 nhóm ĐẠT, mã thoát 0 (14 unit, 11 integration, 9 regression; gồm toàn bộ test V4, V4.1, V4.2) |
| 4 | Trình duyệt thật (Chrome headless) trên **bản sao** CSDL, cổng 8778, có luồng thao tác | 24/24 trang và thẻ đạt; không nút nào thiếu hành động; không tràn ngang ở 1100 px và 390 px; luồng nạp tiền, từ chối lô lẻ và giá ngoài khoảng, mua, chờ T+2, watchlist, tìm, sắp xếp, kế hoạch và cảnh báo R:R, ghi chú, ba kịch bản ngân sách, đổi phí, đổi nền: đạt; lỗi console 0 |
| 5 | `STOP_V43.ps1` rồi `START_V43.ps1 -NoBrowser` | mã thoát 0 cả hai; backend, database, worker ONLINE; `MODEL-CK V4.3.0, build 672d5f9.4, STAGING` |
| 6 | `python scripts/check_v43.py` trên máy chủ thật (8768) | 22/22 ĐẠT, mã thoát 0. Tính lại độc lập bằng SQL: NAV 628.950.000 đ, tiền mặt 0 đ, vốn góp ròng 605.090.000 đ, lợi nhuận lũy kế +3,94% từ 04/07/2025 |
| 7 | `python scripts/ui_check_v43.py --base http://127.0.0.1:8768 --attach` trên máy chủ thật | 24/24 trang và thẻ đạt, hai bề rộng đạt, lỗi 0; trang hiện `MODEL-CK V4.3.0 · build 672d5f9.4 \| STAGING` |
| 8 | Log máy chủ sau các bước trên | 0 dòng 5xx, 0 traceback |
| 9 | Đếm dòng CSDL thật sau kiểm thử | ledger 0, kế hoạch 0, ghi chú 0, vị thế 10, dự báo 134.334: kiểm thử không ghi gì vào dữ liệu thật (luồng ghi chỉ chạy trên bản sao) |
| 10 | `python -m v43.ssi status` và `check` | `status` mã thoát 0; `check` mã thoát 1 với `NOT_CONFIGURED … Không gọi ra ngoài` (đúng thiết kế khi chưa có khóa) |

Ảnh chụp từ máy chủ thật: `docs/v4.3/screenshots/` (trang đầu nền tối, nền sáng, 390 px; danh mục; thị trường; cổ phiếu; ngân sách; hiệu suất; cài đặt). `budget_result_testdb.png` chụp trên bản sao CSDL sau luồng thao tác.

Chưa kiểm: trình duyệt khác ngoài Chrome; màn hình đọc; chạy liên tục nhiều ngày.

## 4. Đợt QA của Gemini và cách xử lý

Báo cáo nguyên văn: `docs/reviews/gemini_v43_qa.md`. Gemini chỉ đọc mã ở worktree riêng `model-ck-v43-qa`, không sửa file nào của nhánh `v4.3`. Test tái hiện: `tests/test_v43_qa.py` và ba test `test_g13…`, `test_g15…` trong `tests/test_v43.py`.

| Mã | Mức | Vấn đề | Đồng ý? | Xử lý |
|---|---|---|---|---|
| G43-01 | P0 | Ghi sổ không nguyên tử, hai lệnh mua cùng lúc đều qua bước kiểm tra | Đồng ý, tái hiện được cả hai | Kiểm tra và ghi nằm trong một giao dịch `BEGIN IMMEDIATE` có khóa; lô mua và dòng sổ commit cùng nhau; máy chủ ghi tuần tự; giao diện khóa nút trong lúc gửi |
| G43-02 | P0 | Tiền bán chưa về T+2 vẫn rút được, tiền khả dụng âm | Đồng ý | Tiền bán chờ về không rút được; vẫn dùng mua được (sức mua, như thông lệ công ty chứng khoán); tiền khả dụng không âm. Khác đề xuất của Gemini ở chỗ không chặn mua bằng tiền chờ về |
| G43-03 | P1 | Liên kết tin không phải https | Đồng ý | Đã sửa trước khi có báo cáo: `news.load` chỉ lưu https, giao diện chỉ tạo liên kết khi giao thức là https. `v42.ingest.load` giữ nguyên vì V4.3 không dùng đường đó để hiển thị liên kết |
| G43-04 | P1 | Nguồn tin có thể trỏ về địa chỉ nội bộ hoặc chuyển hướng | Đồng ý | Từ chối tên miền phân giải ra địa chỉ không công khai; không theo chuyển hướng. Còn lại: khoảng hở giữa lúc kiểm tra tên miền và lúc kết nối (DNS đổi giữa chừng) chưa chặn |
| G43-05 | P1 | Lợi nhuận đổi dấu hoặc phóng đại khi rút vốn | Đồng ý | Chia cho tổng vốn đã góp (không trừ tiền rút). Chưa làm lợi suất theo thời gian (TWR) như Gemini gợi ý |
| G43-06 | P1 | Mã thiếu giá bị tính như mất trắng; mã ngừng giao dịch cộng lãi phiên cũ; cổ mua hôm nay tính cả biến động từ tham chiếu | Đồng ý | Thiếu giá: ghi theo giá vốn và nêu tên mã; không có giá phiên mới nhất: không có lãi/lỗ phiên; cổ mua trong phiên: tính từ giá mua |
| G43-07 | P1 | Màu trần/sàn sai; trần sàn cổ phiếu giá rất thấp; sàn giao dịch gắn cứng | Đồng ý phần màu và giá thấp | Trần/sàn chỉ khi giá cách mức trần/sàn dưới nửa bước giá. `preview` nhận tham số sàn và kiểm tra bước giá. `exchange()` vẫn trả HOSE: đúng với 30 mã VN30 đang có, sẽ đọc từ danh mục mã khi có dữ liệu SSI |
| G43-08 | P1 | Ngân sách dùng giá cũ khi có mã ngừng giao dịch | Đồng ý | Mã không có giá phiên mới nhất bị để ngoài và nêu trong ghi chú |
| G43-09 | P1 | Khối lượng trống gây lỗi; dự trữ tiền bị phí ăn mất; rủi ro tính trước làm tròn; không xét T+2 | Đồng ý | Sửa cả bốn. Số trong `CAPITAL_ALLOCATION_REPORT.md` đã chạy lại (sụt giảm lịch sử Thận trọng −13,2% thành −14,0%) |
| G43-10 | P1 | `cap()` chia phần dư sai cho mã tỷ trọng 0 | Đồng ý | Chụp tỷ trọng trước khi chia; chặn lần cuối; không lỗi khi không có trần ngành |
| G43-11 | P1 | SSI: lưu đệm phản hồi hỏng, đơn vị giá, giờ của bản lưu, `pageSize` | Đồng ý | Chỉ lưu đệm phản hồi có `data`; ngày ISO; ghi `price_unit: VND`; bản lưu mang giờ lấy thật; chỉ nhận `pageSize` 10/20/50/100/1000. Vẫn chưa kiểm với khóa thật |
| G43-12 | P1 | Agent Portfolio bỏ qua lệnh bán | Đồng ý | Worker V4.3 thay phần đọc vị thế bằng bản chạy lại sổ; lệnh bán làm chuỗi agent chạy lại |
| G43-13 | P1 | Nhãn TRỰC TUYẾN trên trang dữ liệu; CSDL thử không mang nhãn DEMO; backtest thật lẫn vào CSDL thử; POST thiếu `meta` | Đồng ý phần lớn | Trang Dữ liệu dùng nhãn DỮ LIỆU LƯU/CŨ; CSDL `TEST` luôn là `DEMO_FIXTURE`/`DEMO`; backtest chỉ đọc khi CSDL là `RESEARCH`; POST thành công có `meta`. Phản hồi lỗi (4xx, 5xx) không có `meta` vì không mang số liệu nào |
| G43-14 | P2 | Trang Cài đặt thiếu bảng và khóa của V4.3 | Đồng ý | Liệt kê `ledger`, `watchlist`, `settings`; báo thiếu khóa của sổ; log xếp theo giờ. Chưa làm: xoay vòng file log; dòng "Giám sát backend" vẫn là mô tả của V4.2 (hiện OFFLINE, đúng thực tế) |
| G43-15 | P2 | Thống kê theo mã bỏ các ca hòa khỏi sai số | Đồng ý | Sai số và độ phủ tính trên mọi dự báo; khóa bộ đệm gồm cả file CSDL |
| G43-16 | P2 | Lô có ngày ngoài phiên gây lỗi | Đồng ý phần lỗi | Ngày không có phiên được tính như phiên kế tiếp. Quy tắc lô lẻ giữ nguyên (chỉ cho bán hết phần lẻ), ghi ở mục 6 |
| G43-17 | P2 | `Retry-After` dạng ngày giờ; kiểm tra `preview` | Đồng ý | Đã sửa hai điểm này. Chưa sửa: xin token nằm trong vòng thử lại; hạn token của lớp Account (lớp này chưa có khóa để chạy) |
| G43-18 | P2 | Trang tin mượn ngày của giá; ngày RSS không có thứ | Đồng ý | Chưa có tin thì `as_of_timestamp` là null; đọc được cả hai dạng ngày |
| G43-19 | P2 | Lỗi giao diện nhỏ | Đồng ý | Đã sửa: MA tính trên toàn chuỗi, thanh đứng giá màu tham chiếu, ô ngày, `0,0 tỷ` cho giá trị trống, dấu `+`, ô phí giữ 4 chữ số, `aria-selected`. Chưa sửa: nhãn đơn vị trên từng cột, tìm kiếm tải lại bảng, sắp xếp bằng bàn phím, viền KPI ở 820 px, trường hợp CSDL không có mã nào |
| G43-20 | P2 | Script dừng, hiệu năng `/api/home` | Đồng ý một phần | Đã sửa: đường NAV lấy giá gần nhất trước khoảng vẽ. Chưa sửa: `STOP_V43.ps1` dừng mọi tiến trình `v43.server`/`v43.worker` trên máy (hiện chỉ có một bản chạy); dấu nháy trong đường dẫn; `/api/home` chạy lại sổ ba lần (sổ hiện rất nhỏ) |
| G43-21 | P2 | Thiếu test | Đồng ý | Thêm 23 test tái hiện. Chưa có test cho bán nhiều lô chéo nhau và cho lớp Account |

Những điểm Gemini kiểm và xác nhận đúng: chỉ nghe ở `127.0.0.1` và chặn ghi từ trang khác; không dùng `innerHTML`; SQL có tham số; bí mật không ra giao diện và đặt lệnh bị khóa; hạch toán lãi/lỗ một lô; mô hình được trình bày trung thực; một nguồn duy nhất cho số phiên bản.

Việc còn mở: Gemini chưa xem lại các bản sửa này.

## 5. Điều tôi tự phát hiện trong lúc sửa

- `tests.test_v43.Web.test_writes` gọi `POST /api/run` trong khi worker thật đang ONLINE, nên test vừa hỏng vừa đặt một yêu cầu chạy lại chuỗi agent cho hệ thống thật (vô hại: chỉ chạy lại, không đổi dự báo đã khóa). Test nay giả trạng thái worker OFFLINE, không còn chạm vào tiến trình thật.
- Tiến trình Chrome headless tôi mở để kiểm giao diện không tắt khi dừng theo PID của tiến trình mẹ; đã dừng theo thư mục hồ sơ riêng của nó, không đụng Chrome của người dùng.

## 6. Giới hạn đã biết

| Việc | Trạng thái |
|---|---|
| SSI FastConnect Data | Mã đã viết theo tài liệu, **chưa từng gọi thật** vì máy không có khóa. `STATUS: DOCS_VERIFIED`, xem `SSI_INTEGRATION_REPORT.md` |
| SSI streaming, tài khoản, đặt lệnh | Streaming và đặt lệnh LOCKED; `SSI_TRADING_EXECUTION_ENABLED=false` và kể cả bật cũng bị bỏ qua |
| Giá | Đến 01/08/2025; không có giá mở cửa (vẽ thanh cao-thấp-đóng, không vẽ nến); giá đã điều chỉnh nên trần/sàn là ước tính |
| Chỉ số | Chỉ có VN-Index; VN30, HNX, UPCoM ghi "không có dữ liệu" |
| Tin tức | 0 tin; bộ xếp hạng và gộp trùng đã có test nhưng chưa chạy trên tin thật. Tóm tắt và đánh giá tác động bằng AI: NOT IMPLEMENTED |
| Tài chính doanh nghiệp | 0 dòng |
| Ngành | Phân nhóm thô, nhiều mã thuộc "Khác" |
| Sổ mô phỏng | Chưa có cổ tức, quyền mua, phí lưu ký; lô lẻ chỉ bán được khi bán hết phần lẻ; rút tiền tính thận trọng (mọi khoản bán chờ về đều trừ khỏi số rút được) |
| Mô hình | `v42_baseline`, không đổi trong V4.3; không hơn mốc so sánh ngoài mẫu |
| Triển khai | Chỉ máy cá nhân; không đăng ký tự khởi động cùng Windows |

## 7. Cách chạy

```powershell
powershell -ExecutionPolicy Bypass -File START_V43.ps1    # mở http://127.0.0.1:8768
powershell -ExecutionPolicy Bypass -File STOP_V43.ps1
py -3.13 -m v41.repair check                              # 34 nhóm test
py -3.13 scripts\check_v43.py                             # đối chiếu số trên trang với CSDL (cần máy chủ đang chạy)
```

Quay lại V4.2.1: `STOP_V43.ps1`, rồi `START_V42.ps1` trong worktree `model-ck-v42` (cổng 8767). Hai bản dùng hai file CSDL riêng.

Tài liệu đi kèm: `V43_ARCHITECTURE.md`, `DESIGN_RESEARCH_V43.md`, `SSI_INTEGRATION_REPORT.md`, `CAPITAL_ALLOCATION_REPORT.md`, `README.md`.
