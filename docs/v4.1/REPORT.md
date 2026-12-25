# Báo cáo V4.1, 25/12/2026

## Kết luận
Hệ thống đo lường chạy được. Mô hình thì **chưa có lợi thế dự báo**: V4.1 không tốt hơn V4, và cả hai chưa phân biệt được với đoán ngẫu nhiên.

## Kết quả trên tập khóa (chấm một lần, 22/03/2024 đến 01/08/2025, 70 tuần, 2.100 dự báo)

| | V4 gốc | V4.1 sau sửa | V4.1 đa agent | V4.1 sau học |
|---|---|---|---|---|
| Đúng hướng | 51,7% (1.052/2.034) | như V4 | như V4 | 3/7, không đủ để nói gì |
| Khoảng 95% | 47,9% đến 55,5% | | | 20% đến 60% |
| Đúng hướng cân bằng | 50,3% | | | 50,0% |
| Brier (mốc 0,6443) | 0,6449 | | | 0,6444 |
| MAE (mốc giá đứng yên 2,68%) | 2,69% | | | 2,69% |
| RMSE (mốc 3,87%) | 3,87% | | | 3,87% |
| Lãi mô phỏng sau phí | +8,3%, sụt tối đa 13,7% | | | -9,1%, sụt tối đa 19,9% |
| Mua đều 30 mã, cùng phí | -8,1%, sụt tối đa 19,1% | | | |

- Luôn đoán tăng thì đúng 54,0%, cao hơn mô hình.
- Mục tiêu 70%: không đạt. Cận trên của khoảng 99% còn dưới 60%.
- Lãi mô phỏng +8,3% chưa qua cổng chiến lược (CHUA_CHUNG_MINH sau 9 lần thử): có thể chỉ là may mắn.
- Theo 7 phiên thay vì 7 ngày lịch: đúng hướng 52,9% (48,2% đến 57,6%), cùng kết luận.
- "V4.1 sau sửa" và "đa agent" trùng với V4 vì không thay đổi nào vượt được phép kiểm và không yếu tố nào có đủ bằng chứng để nhận trọng số.
- "Sau học" làm mô hình thôi nghiêng về bên nào, vì quá khứ cho thấy độ tự tin của nó không có căn cứ.
- 41% lần sai là nhiễu trong vùng đi ngang, 21% là cả thị trường đi ngược.

## Giới hạn
Xem `PROTOCOL.md` và `AMENDMENTS.md`. Quan trọng nhất: danh sách mã là VN30 của năm 2025 (thiên lệch sống sót), giá đã điều chỉnh về sau, không có tin tức và báo cáo tài chính theo ngày công bố.
Chưa làm được bài thử cho 7 ngày gần đây của tháng 12/2026: dữ liệu có giấy phép rõ ràng dừng ở 01/08/2025.

## Đã kiểm tra
- 14/14 nhóm test đạt. `scripts/check_v41.py` tính lại kết quả từ CSDL bằng code riêng: khớp.
- Agent kiểm định độc lập: chặn lần đầu, không thấy rò rỉ, tìm ra 3 lỗi chặn. Đã sửa trước khi mở tập khóa. Agent chưa xem lại sau khi sửa.
- Vòng sửa lỗi: nhận 3 bản vá thật, từ chối 1 bản vá cố ý gây rò rỉ (`reports/v41/repairs.jsonl`).
- Giết tiến trình máy chủ: tự phục hồi sau 6,2 giây.

## Chưa kiểm tra
- `Dockerfile`: chưa chạy, máy này không có Docker.
- 9 agent trong `.claude/agents/`: chỉ vai kiểm định đã chạy như một agent thật. Phần tính toán của các vai khác chạy bằng code; agent tin tức và cơ bản trả THIEU_DU_LIEU vì không có dữ liệu.
- Vòng sửa lỗi không tự nghĩ ra bản vá: Claude Code viết, công cụ thử và quyết định nhận hay bỏ.
- Đối chiếu giá với nguồn thứ hai.

## Hoàn tác
Mỗi bản vá có lệnh `git revert` trong nhật ký. Bỏ cả V4.1: `git worktree remove ..\model-ck-v41`; V4 ở nhánh `main` không bị đụng tới.
