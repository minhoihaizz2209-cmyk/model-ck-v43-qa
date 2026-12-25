# MODEL-CK V4.3: nghiên cứu thiết kế

Ngày nghiên cứu: 2026-12-25.

## 1. Cách làm và giới hạn

Các trang công khai được tải về dưới dạng văn bản; HTML và CSS được tải rồi tìm trong đó; trang trợ giúp chính thức và hai văn bản quy định giao dịch được đọc trực tiếp. **Không có giao diện nào của các sản phẩm này được xem ở dạng đã dựng trên màn hình.** Vì vậy:

- Đã quan sát: cấu trúc điều hướng, tên mục, giá trị màu trong CSS, cỡ chữ, mô tả trong trang trợ giúp.
- Không quan sát được: bố cục thật của SSI iBoard, DStock/DBOARD (trang DStock bị tường lửa chặn khi tải HTML thô), FireAnt Terminal, TradingView Supercharts, ứng dụng Koyfin; thứ tự cột bảng giá; hành vi ở màn hình hẹp.
- Màu "VNDIRECT" bên dưới lấy từ CSS của bảng giá `trade.vndirect.com.vn`, không phải từ `dstock.vndirect.com.vn`. Màu FireAnt lấy từ trang giới thiệu, có thể khác bản Terminal.

## 2. So sánh sản phẩm

| Sản phẩm | Điều quan sát được | Nguồn |
|---|---|---|
| DStock (VNDIRECT) | Trang đầu dẫn bằng thị trường: định giá (P/E, P/B), độ rộng, thanh khoản, khối ngoại, mã kéo/đẩy chỉ số | https://dstock.vndirect.com.vn/ |
| SSI iBoard | Không gian làm việc gồm các widget (Bảng giá, Giao dịch, Tài sản, Top cổ phiếu, Toàn cảnh thị trường); ba theme; chữ Roboto; ô bảng giá 11–12 px; ô nháy màu khi giá đổi | https://www.ssi.com.vn/khach-hang-ca-nhan/bang-gia-web và CSS của iboard.ssi.com.vn |
| TradingView | Watchlist: bấm tiêu đề để sắp xếp, nhóm theo ngành, ghi chú riêng từng mã, bảng chi tiết mở ngay dưới danh sách. Trang mã: nút khoảng thời gian kèm % thay đổi | https://www.tradingview.com/support/solutions/43000745825-mastering-the-tradingview-watchlists/ , https://www.tradingview.com/symbols/HOSE-FPT/ |
| Koyfin | Danh mục là bảng có ô nhập (số lượng, giá vốn, ngày mua) được đánh dấu riêng; mọi thứ khác là số tính ra. Không có sổ giao dịch, không có tiền mặt. Hai theme sáng/tối | https://www.koyfin.com/help/portfolio-tools-functionality/ |
| FireAnt | Token màu lưu dạng bộ ba RGB; có cả bộ sáng và tối | CSS của fireant.vn |
| Simplize | Trang mã: lưới chỉ số chính, ba nhãn đánh giá (cơ bản, rủi ro, định giá), ghi chú cá nhân, tin, lịch cổ tức | https://simplize.vn/co-phieu/FPT |
| WiChart (nay là WiData) | "AI Market Signals" có lọc theo mức tác động; mục nổi bật 24 giờ | https://widata.vn/ |

## 3. Áp dụng vào V4.3

| Bài học | Áp dụng | Chưa áp dụng |
|---|---|---|
| Trang đầu trả lời "tôi đang có gì" trước, thị trường sau | Hàng đầu của TỔNG QUAN: NAV, tiền khả dụng, vốn đang đầu tư, lãi/lỗ đã và chưa thực hiện, lợi nhuận lũy kế. Thị trường, tin, AI, cảnh báo ở dưới | |
| Danh mục cần sổ giao dịch để thấy trạng thái T+2 (Koyfin thiếu điểm này) | Sổ `ledger`; cột "Bán được (chờ …)"; tiền khả dụng tách khỏi tiền chờ về | |
| Ô người dùng nhập phải khác số tính ra | Ba cột ở trang vị thế: Số liệu (viền xanh dương), Đánh giá của AI (tím), Kế hoạch của bạn (xanh lơ, nhãn "BẠN NHẬP") | |
| Bảng dày, số thẳng cột | Chữ 13 px, tiêu đề 11 px, `tabular-nums`, tiêu đề dính, bấm tiêu đề để sắp xếp, ô tìm kiếm | Chọn cột, lưu bộ cột, nháy màu khi giá đổi (chưa có giá trực tuyến để nháy) |
| Nút khoảng thời gian trên biểu đồ | 1T, 3T, 6T, 1N, 3N; bật tắt MA20, MA50; đường giá vốn | % thay đổi trên từng nút |
| Mỗi theme định nghĩa lại cả năm màu giá | Bộ tối và bộ sáng riêng (mục 4) | Theme OLED |
| Thanh lệnh gõ "/" (Koyfin), widget liên kết màu (iBoard) | | Chưa làm; ghi lại cho bản sau |

## 4. Token thiết kế

Năm trạng thái giá, tính từ giá tham chiếu và biên độ của sàn (không tính từ dấu của thay đổi):

| Trạng thái | Nền tối | Nền sáng | Ghi chú |
|---|---|---|---|
| Trần | `#A855F7` | `#A800A8` | theo chỉ thị V4.3 |
| Tăng | `#22C55E` | `#07804D` | |
| Tham chiếu | `#EAB308` | `#B06A00` | nền sáng phải dùng hổ phách: vàng tươi không đọc được trên trắng (iBoard và FireAnt cũng làm vậy) |
| Giảm | `#EF4444` | `#D1121F` | |
| Sàn | `#06B6D4` | `#087A9E` | |

Để so sánh, giá trị thật tìm thấy trong CSS công khai ngày 2026-12-25:

| | iBoard tối | iBoard sáng | VNDIRECT tối | FireAnt tối |
|---|---|---|---|---|
| Trần | `#f23aff` | `#be00be` | `#ff25ff` | `#C06BFF` |
| Tăng | `#0bdf39` | `#078c54` | `#00ff00` | `#1FCB7F` |
| Tham chiếu | `#fdff12` | `#e78b03` | `#ffd900` | `#F2B53A` |
| Giảm | `#ff0017` | `#ff0017` | `#ff3737` | `#F4475A` |
| Sàn | `#00c9ff` | `#088db7` | `#1eeeee` | `#27C2E8` |

Token khác: nền `#0b0e13`, mặt nổi `#12161d`, chữ `#e6e9ee`, chữ phụ `#8a93a2`, đường kẻ `#232a35`; hổ phách `#f59e0b` cho cảnh báo và dữ liệu cũ; xanh dương `#5b9cf5` cho nút và liên kết. Chữ: Segoe UI / Roboto của hệ thống (CSP không cho tải font từ ngoài). Nền tối là mặc định; nút "Nền" đổi sang sáng và nhớ lựa chọn.

Nhãn trạng thái dữ liệu: TRỰC TUYẾN (xanh lá), TRỄ và DỮ LIỆU LƯU (xanh dương), MÔ PHỎNG và DEMO (hổ phách), DỰ BÁO (tím), DỮ LIỆU CŨ (hổ phách, nền đậm), BẠN NHẬP (xanh lơ).

## 5. Cơ chế thị trường đã đối chiếu

| Mục | HOSE | HNX (đến 23/12/2026) | UPCoM | Nguồn |
|---|---|---|---|---|
| Biên độ ngày | ±7% | ±10% | ±15% | Quy định giao dịch HOSE (26/04/2025); quy định HNX (bản 09/2025) |
| Ngày đầu / giao dịch lại sau 25 phiên | ±20% | ±30% | ±40% (riêng trường hợp ngày đầu chỉ có nguồn thứ cấp) | như trên |
| Lô chẵn / lô lẻ | 100 / 1–99 | 100 / 1–99 | 100 / 1–99 | như trên |
| Bước giá | dưới 10.000: 10 đ; đến 49.950: 50 đ; từ 50.000: 100 đ | 100 đ | 100 đ | như trên |
| Phiên | ATO 9:00–9:15; liên tục 9:15–11:30, 13:00–14:30; ATC 14:30–14:45 | liên tục 9:00–11:30, 13:00–14:30; ATC; PLO 14:45–15:00 | liên tục 9:00–11:30, 13:00–15:00 | như trên |
| Trần/sàn | trần làm tròn xuống, sàn làm tròn lên theo bước giá | | | như trên |
| Thanh toán | T+2; cổ và tiền về khoảng 13:00 ngày T+2 (cách gọi "T+2,5") | | | nguồn thứ cấp: https://aas.com.vn/t2-chung-khoan-la-gi/ |
| Thuế bán | 0,1% giá trị bán, không phụ thuộc lãi lỗ | | | nguồn thứ cấp: https://vietnambiz.vn/luat-thue-tncn-moi-them-uu-dai-cho-quy-dau-tu-giu-nguyen-thue-01-voi-giao-dich-co-phieu-202512101414578.htm |
| Phí môi giới | tùy công ty; SSI 0,15% khi tự đặt lệnh trực tuyến; VNDIRECT "từ 0,10%" | | | https://www.ssi.com.vn/khach-hang-ca-nhan/bieu-gia-dich-vu-ap-dung-cho-tkgd-chung-khoan-co-so-giao-dich-chung-khoan-qua-san |

Văn bản đã đọc: https://file.fpts.com.vn/FileStore2/File/2025/04/29/20250429_Quy_dinh_giao_dich_dang_website_HOSE_(Tieng_Viet).pdf và https://www.vbse.vn/wp-content/uploads/2025/09/2.Quy-dinh-giao-dich-chung-khoan-tai-HNX-1.pdf (bản do công ty chứng khoán đăng lại; trang của sở không tải được).

**Thay đổi sắp tới:** theo báo chí, ngày 28/12/2026 toàn bộ 299 mã niêm yết HNX chuyển sang HOSE và áp dụng quy tắc HOSE (±7%); phiên HNX cuối là 23/12/2026; UPCoM không đổi. Các bài viết vẫn dùng chữ "dự kiến"; cần xác nhận lại sau ngày 28/12. Nguồn: https://vneconomy.vn/nhung-luu-y-voi-co-phieu-hnx-chuyen-san-sang-hose.htm . Ảnh hưởng tới V4.3: không có, vì cả 30 mã trong dữ liệu đều là HOSE; `rules.exchange()` là nơi duy nhất quyết định sàn của một mã, nên khi mở rộng dữ liệu chỉ cần sửa ở đó.

Cách V4.3 dùng các quy tắc này: `v43/rules.py` (biên độ, bước giá, làm tròn trần/sàn, lô, T+2, thuế, phí mặc định 0,15% và người dùng đổi được). Trần/sàn trên giao diện ghi rõ là **ước tính**, vì dữ liệu là giá đã điều chỉnh.

Chưa chắc chắn: giờ chính xác tài sản về ngày T+2 (tùy công ty, 11:30–13:00); số hiệu thông tư thuế (các nguồn nêu khác nhau, mức 0,1% thì thống nhất); thuế với cổ tức cổ phiếu chưa được tìm hiểu.

## 6. Thư viện biểu đồ

Lightweight Charts 5.4.0 (Apache-2.0, 199.981 byte, phải ghi công TradingView, tạo một thẻ `<style>` lúc chạy). Không dùng trong V4.3; lý do ở `V43_ARCHITECTURE.md` mục 2.

## 7. Phản biện của Gemini

Xem mục "Gemini" trong `V43_RELEASE_REPORT.md`: bản rà soát đối kháng của Gemini trên worktree `model-ck-v43-qa`, các điểm đồng ý, không đồng ý và cách xử lý.
