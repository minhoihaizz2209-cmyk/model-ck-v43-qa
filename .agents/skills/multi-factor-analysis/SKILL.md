---
name: multi-factor-analysis
description: Đánh giá cổ phiếu theo nhiều nhóm yếu tố với trọng số dựa trên bằng chứng ngoài mẫu. Dùng khi chấm điểm mã, thêm yếu tố mới, hoặc xem lại trọng số.
---

# Phân tích đa yếu tố

Mười nhóm: cơ bản, định giá, tăng trưởng, dòng tiền, kỹ thuật, tin tức, vĩ mô, ngành, thanh khoản, tâm lý thị trường.

## Cách kiểm định một yếu tố
1. Ghi giả thuyết vào `docs/mission/trials.csv` trước khi chạy.
2. Thêm yếu tố vào `raw_factors` trong `v41/agents.py` rồi chạy `py -3.13 -m v41.experiment dev`. Muốn chấm riêng thì xuất CSV với `model_version = factor_<tên>`, `raw_score` là giá trị yếu tố tại từng ngày (chỉ dùng dữ liệu đã công bố đến ngày đó).
3. `py -3.13 tools/quant/forecast_eval.py score --csv <file>` và đọc dòng IC.

## Quy tắc
- Chỉ yếu tố có IC kết luận CO_XEP_HANG mới có trọng số dương. Trọng số tỷ lệ với IC, tính lại theo thời gian từ dữ liệu quá khứ.
- Nhóm không có dữ liệu: ghi THIẾU DỮ LIỆU, trọng số 0. Không dựng số, không để mô hình ngôn ngữ ước lượng.
- Không chia đều trọng số cho đủ mười nhóm. Không chỉnh trọng số để kết quả lịch sử đẹp hơn.
- Bộ trọng số mới là một challenger: chỉ thay bản đang dùng qua cổng thăng hạng (W11 trong MISSION.md).
