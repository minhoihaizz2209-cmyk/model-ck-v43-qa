---
name: market-regime
description: Gắn nhãn trạng thái thị trường (tăng, giảm, đi ngang, biến động cao hoặc thấp, sự kiện) cho từng phiên mà không nhìn trước. Dùng trước khi phát hành dự báo và khi tách hiệu suất theo trạng thái.
---

# Trạng thái thị trường

## Lệnh
- `python3 tools/quant/regime.py data/vnindex.csv --out data/regimes.csv` (file vào có cột date, close)
- Hiệu suất theo trạng thái: `python3 tools/quant/forecast_eval.py score --db data/platform.db --by regime`

## Quy tắc
- Nhãn của phiên D chỉ dùng dữ liệu đến hết phiên D. Ghi nhãn vào trường regime lúc phát hành dự báo, không điền lại về sau.
- Nhãn mô tả quãng vừa qua, không dự báo tương lai. Chỉ dùng nhãn để đổi hành vi (bỏ tín hiệu, đổi trọng số) sau khi `compare` trên dữ liệu ngoài mẫu trả MOI_TOT_HON.
- Đổi ngưỡng trong regime.py là một lần thử: ghi `docs/mission/trials.csv` trước khi xem kết quả.
- Sự kiện đã lên lịch (họp chính sách, mùa báo cáo) lấy từ dữ liệu lịch của dự án. Không có thì ghi "chưa có dữ liệu sự kiện".
