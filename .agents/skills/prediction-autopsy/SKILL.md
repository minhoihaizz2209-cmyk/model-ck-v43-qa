---
name: prediction-autopsy
description: Phân tích các dự báo sai để tìm nguyên nhân chính và phân biệt lỗi hệ thống với sai ngẫu nhiên. Dùng cuối tuần, cuối tháng, hoặc khi được hỏi vì sao dự báo sai.
---

# Mổ xẻ dự báo sai

## Lệnh
- `python3 tools/quant/forecast_eval.py autopsy --db data/platform.db --model <model> --out reports/autopsy_<ngày>.md`
- Chỉ một giai đoạn: thêm `--since YYYY-MM-DD`

## Cách đọc
Công cụ gắn mỗi lần sai một nguyên nhân: DU_LIEU, BAT_THUONG, THI_TRUONG, THOI_DIEM, QUA_TU_TIN, NHIEU, KHAC.
Với 15 lần sai tự tin nhất, đọc luận điểm và xếp vào: sai dữ liệu, sai mô hình, sai giả định, sai thời điểm, sai trạng thái thị trường, sai quản trị rủi ro.

## Quy tắc
- Không sửa skill hay mô hình vì một nhóm dưới 30 dự báo hoặc vì vài lần thắng thua gần đây.
- Nhóm bị gắn cờ lỗi hệ thống là giả thuyết cần kiểm định (ghi `docs/mission/trials.csv` trước, thử trên dữ liệu dev, so bằng `compare`), không phải lệnh sửa.
- Không có dự báo đã chốt thì báo cáo ghi "không có gì để mổ xẻ". Không suy diễn nguyên nhân.
