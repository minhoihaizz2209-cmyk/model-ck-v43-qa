# MODEL-CK V4.3: báo cáo phân bổ vốn (Quản lý ngân sách)

Ngày: 2026-12-25. Mã: `v43/budget.py`. Trang: QUẢN LÝ NGÂN SÁCH.

Phòng thử này so sánh ba cách chia vốn. Nó **không dự báo lợi nhuận và không đặt lệnh.** Mọi con số rủi ro và lợi nhuận là số quá khứ của chính các mã đang xét.

## 1. Đầu vào

| Đầu vào | Mặc định | Giới hạn |
|---|---|---|
| Ngân sách thêm (đồng) | 0 | 0 đến 10.000 tỷ |
| Tỷ lệ dành cho ngắn hạn | 30% | 0–100% |
| Mức sụt giảm tối đa chấp nhận | 20% | 1–100% |
| Mức chịu rủi ro | Vừa | Thấp, Vừa, Cao |
| Thời hạn đầu tư | 36 tháng | 1–600 |
| Trần một mã | 20% tổng vốn | 1–100% |
| Dự trữ tiền tối thiểu | 10% | 0–100% |
| Lợi nhuận năm tự giả định | để trống | −100% đến 200% |

Tự lấy từ sổ mô phỏng: NAV, tiền mặt, vị thế, watchlist, nhóm ngắn hạn/dài hạn của từng mã, phí môi giới. Sai đầu vào thì trả lỗi 400 kèm tên trường.

## 2. Cách tính

1. Phạm vi: các mã đang nắm giữ cộng watchlist. Cần ít nhất 120 phiên giá chung.
2. Tổng vốn = NAV hiện tại + ngân sách thêm.
3. Tỷ trọng thô của mỗi mã tỷ lệ nghịch với độ lệch chuẩn lợi suất ngày của nó. **Dự báo của mô hình không được dùng**, vì backtest ngoài mẫu cho thấy mô hình chưa hơn mốc so sánh.
4. Áp trần một mã và trần ngành; phần vượt trần được chia lại cho các mã còn chỗ; nếu không còn chỗ thì để tiền mặt.
5. Chặn sụt giảm: nếu (phần cổ phiếu × sụt giảm lớn nhất lịch sử của rổ) vượt mức bạn chấp nhận, phần cổ phiếu bị thu nhỏ cho vừa.
6. Số cổ làm tròn **xuống** lô 100. Phí mua, phí bán và thuế bán 0,1% được ước tính cho từng lệnh cần đặt và trừ vào tiền dự trữ.
7. Cờ thanh khoản: lệnh lớn hơn 10% giá trị giao dịch bình quân 20 phiên của mã.

| Kịch bản | Dự trữ tiền | Trần một mã | Trần ngành |
|---|---|---|---|
| Thận trọng | 40% | 10% | 25% |
| Cân bằng | 20% | 15% | 35% |
| Tăng trưởng | 5% | 25% | 50% |

Dự trữ thực tế là mức lớn hơn giữa kịch bản và mức tối thiểu bạn nhập; trần một mã là mức nhỏ hơn giữa kịch bản và mức bạn nhập.

## 3. Ba loại số liệu, không trộn

| Nhãn | Ý nghĩa | Có trong kết quả |
|---|---|---|
| `HISTORICAL` | biến động năm, sụt giảm lớn nhất, 20 phiên tệ nhất, VaR 95% 20 phiên, lợi nhuận năm của rổ trong quá khứ | có; kèm khoảng ngày và cảnh báo thiên lệch sống sót |
| `MODEL_FORECAST` | lợi nhuận kỳ vọng theo mô hình | **luôn trống**, kèm lý do: mô hình `v42_baseline` chưa hơn mốc so sánh ngoài mẫu |
| `HYPOTHETICAL_ASSUMPTION` | giá trị sau N tháng nếu cổ phiếu sinh lời đúng mức bạn tự nhập | chỉ khi bạn nhập giả định |

## 4. Kết quả chạy trên sổ mô phỏng hiện tại

Lệnh: `budget.plan(con, {"extra_budget": 0})` trên `data/research.db`, giá phiên 2025-08-01 (cũ 511 ngày), tổng vốn 628.950.000 đ, 10 mã, tiền mặt 0. Số lịch sử tính trên 2022-08-01 đến 2025-08-01.

| | Thận trọng | Cân bằng | Tăng trưởng |
|---|---|---|---|
| Tiền dự trữ | 271.480.838 đ (43,2%) | 156.914.348 đ (24,9%) | 140.084.917 đ (22,3%) |
| Cổ phiếu | 56,7% | 75,0% | 77,6% |
| Mã lớn nhất | 8,6% | 11,4% | 10,5% |
| Ba mã lớn nhất | 22,7% | 30,6% | 29,7% |
| Biến động năm (lịch sử) | 10,9% | 14,4% | 15,1% |
| Sụt giảm lớn nhất (lịch sử) | −14,0% | −18,1% | −19,3% |
| 20 phiên tệ nhất | −11,4% = −72,0 triệu | −14,7% = −92,7 triệu | −15,2% = −95,5 triệu |
| VaR 95%, 20 phiên | −4,8% | −6,3% | −6,8% |
| Lợi nhuận năm quá khứ của cả danh mục | 6,2% | 8,2% | 8,7% |
| Cần bán / cần mua | 278,1 / 5,9 triệu | 201,7 / 44,2 triệu | 177,7 / 37,2 triệu |
| Phí và thuế ước tính | 704.162 đ | 570.652 đ | 500.083 đ |

Ghi chú về các con số này:

- Bảng này được chạy lại sau đợt QA của Gemini (G43-09). Rủi ro, sụt giảm và lợi nhuận quá khứ nay tính trên tỷ trọng THẬT sau khi làm tròn lô 100 cổ, với tiền mặt giữ tỷ trọng cố định; trước đó chúng được tính trên tỷ trọng lý thuyết rồi nhân tuyến tính với phần cổ phiếu, nên sụt giảm bị ghi nhẹ hơn thật (ví dụ Thận trọng: −13,2% thành −14,0%). Tiền dự trữ, số cổ và phí không đổi.
- Chốt chặn sụt giảm nay lặp lại trên danh mục sau làm tròn cho tới khi không vượt mức người dùng nhập; dự trữ tiền tối thiểu được giữ cả sau khi trừ phí, thuế ước tính.
- Mã không có giá ở phiên mới nhất bị để ngoài kế hoạch (G43-08); mã phải bán nhưng cổ chưa về tài khoản được nêu trong cảnh báo T+2.

- Kịch bản Tăng trưởng bị chặn sụt giảm: phần cổ phiếu chỉ còn 92% mức ban đầu để sụt giảm lịch sử không vượt 20%.
- Cả ba kịch bản đều để nhiều tiền hơn mức dự trữ danh nghĩa, vì với 10 mã, trần một mã và trần ngành không cho dùng hết phần vốn dành cho cổ phiếu. Thêm mã vào watchlist thì rổ rộng hơn.
- Ba kịch bản cho lợi nhuận quá khứ gần nhau (6–9%/năm): khác biệt chủ yếu đến từ tỷ lệ tiền mặt, không phải từ việc chọn mã.
- Lợi nhuận quá khứ có thiên lệch sống sót: 30 mã trong dữ liệu là rổ VN30 của năm 2025, tức là những mã đã thắng.
- Nhóm ngành hiện khá thô (nhiều mã rơi vào "Khác"), nên trần ngành kém ý nghĩa cho các mã đó.

## 5. Kiểm thử

`tests/test_v43.py`, lớp `Budget`: tỷ trọng sau khi áp trần không vượt trần mã, trần ngành và không vượt 100%; số cổ luôn là bội số của 100; tiền dự trữ + giá trị cổ + phí ước tính = tổng vốn; tiền dự trữ không dưới mức tối thiểu; kịch bản thận trọng giữ nhiều tiền nhất; `MODEL_FORECAST` luôn trống; việc tính không ghi gì vào CSDL; đầu vào sai bị từ chối; sổ trống trả thông báo thay vì lỗi. Trong trình duyệt: `scripts/ui_check_v43.py --workflow` nhập ngân sách, bấm so sánh, kiểm ba kịch bản, ba nhãn và lô 100.

## 6. Giới hạn

- Không có ước lượng lợi nhuận tương lai nào đáng tin; đừng đọc cột `HISTORICAL` như dự báo.
- Rủi ro tính từ giá đóng cửa đã điều chỉnh, chưa gồm cổ tức tiền mặt.
- Chưa xét tương quan giữa các mã khi đặt tỷ trọng (chỉ dùng biến động từng mã); sụt giảm của cả rổ thì có tính trên rổ thật.
- Kế hoạch không tự thực hiện. Muốn theo, bạn tự đặt lệnh ở công ty chứng khoán rồi ghi lệnh đã khớp vào Sổ giao dịch.
