# Giao thức thí nghiệm V4.1

Chốt ngày 25/12/2026, TRƯỚC khi chạy bất kỳ mô hình nào trên giá thật. Đổi giao thức sau khi xem kết quả thì phải ghi thành một lần thử mới.

## Dữ liệu
- 30 mã VN30, 03/08/2020 đến 01/08/2025: Kaggle `bolongv/stock-prices-vn30-index-vietnam-82025`, giấy phép MIT.
- VN-Index đến 12/12/2025 và USD/VND đến 09/12/2024: Kaggle `keithvo/vnstockdata`, giấy phép ODbL/DbCL.

Xếp loại: **GIỚI HẠN**, không phải tái dựng thông tin hoàn hảo, vì:
- Danh sách mã là VN30 của năm 2025, nên có thiên lệch sống sót.
- Giá đã điều chỉnh cổ tức về sau, không phải giá thấy trên bảng ngày đó. Lợi nhuận thì dùng được, mức giá thì không.
- Không có tin tức và báo cáo tài chính theo thời điểm công bố. Hai agent này phải trả THIEU_DU_LIEU.
- Dữ liệu dừng ở 01/08/2025, nên không làm được bài thử cho 7 ngày gần đây của tháng 12/2026.

## Cách dự báo
- Ngày đánh giá E: phiên cuối của mỗi tuần. Ngày dự báo P:
  - CAL7 (chính): phiên cuối cùng có ngày <= E trừ 7 ngày lịch.
  - SES7 (phụ): đúng 7 phiên trước E.
- Phiên giao dịch lấy từ ngày có giá thật, nên nghỉ lễ được tính đúng.
- Dự báo tại P chỉ thấy dữ liệu đến hết phiên P (sau 15:00). Tỷ giá lùi thêm một ngày vì giờ chốt khác.
- Dự báo được ghi và khóa trước, kết quả ghi vào bảng khác sau đó.

## Chia theo thời gian
120 phiên đầu làm đệm. Các tuần còn lại: 40% huấn luyện, 30% kiểm định, 30% cuối là tập khóa. Tập khóa chỉ được chấm một lần.

## Giả thuyết (tối đa 8, chạy đúng thứ tự, chỉ xem tập kiểm định)
Bắt đầu từ `v4_baseline`. Giữ thay đổi khi cận trên của khoảng 99% của chênh Brier (mới trừ cũ) nhỏ hơn 0; còn lại thì bỏ.

| Mã | Thay đổi |
|---|---|
| H1 | `pool`: thay tần suất riêng từng mã bằng trung bình 30 mã trong ngày |
| H2 | `mom`: nghiêng theo động lượng 60 phiên, bỏ 5 phiên gần nhất |
| H3 | `rev`: nghiêng ngược với lợi nhuận 5 phiên |
| H4 | `lowvol`: nghiêng về mã biến động thấp |
| H5 | `sector`: nghiêng theo động lượng 20 phiên của ngành |
| H6 | `regime`: cộng 5 điểm khi VN-Index có xu hướng tăng, trừ 5 điểm khi giảm |
| H7 | `ens`: đa agent, trọng số theo IC quá khứ, chỉ nhận yếu tố có t >= 2,58 trên ít nhất 40 tuần |
| H8 | `cal`: hiệu chỉnh độ tự tin từ các dự báo đã đến hạn |

Nghiêng theo quy ước ở MISSION W05: p_up cộng 0,10 x (hạng phần trăm - 0,5), p_down trừ đúng lượng đó.

## Bốn giai đoạn chấm trên tập khóa
`v4_baseline`; `v41_repair` = baseline + các giả thuyết H1 đến H6 được giữ; `v41_agents` = v41_repair + `ens`; `v41_learn` = v41_agents + `cal`.
Cả bốn đều được báo cáo, kể cả khi H7, H8 bị bỏ. Mục tiêu 70% chỉ được công nhận khi cận dưới khoảng 99% đạt 70%.
