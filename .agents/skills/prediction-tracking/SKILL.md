---
name: prediction-tracking
description: Ghi và chốt dự báo trong sổ không sửa được. Dùng khi phát hành dự báo mới, khi dự báo đến hạn, hoặc khi cần biết hệ thống dự báo đúng bao nhiêu.
---

# Sổ dự báo

Sổ là bảng `forecast_ledger` trong `data/v4.db`. Bốn trigger của cơ sở dữ liệu chặn: ghi lùi ngày, sửa nội dung, xóa, chốt trước hạn.

## Lệnh
- Tạo hoặc nâng cấp sổ: `py -3.13 tools/quant/forecast_eval.py init data/v4.db`
- Ghi dự báo của lượt chạy: `py -3.13 -m v4.app daily` (sau 15:00)
- Chốt dự báo đến hạn: `py -3.13 -m v4.app daily` (sau 15:00)
- Chấm điểm: `py -3.13 tools/quant/forecast_eval.py score --db data/v4.db --target 0.70 --baseline 0.60`
- Tách theo nhóm: thêm `--by symbol`, `--by sector`, `--by regime` hoặc `--by signal`

## Quy tắc
- Mỗi dự báo đủ trường: thời điểm, dữ liệu tính đến lúc nào, mã, ngành, loại tín hiệu, xác suất tăng / giảm / đi ngang, khoảng giá, kỳ hạn, ngày đến hạn, luận điểm, yếu tố chính, điều kiện vô hiệu, trạng thái thị trường.
- Không sửa dự báo sau khi biết kết quả. Trigger từ chối thì không tìm cách vượt, không tắt trigger.
- Dự báo dựng lại từ lịch sử nằm trong file CSV, không nạp vào sổ.
- Công cụ trả CHUA_DU_DU_LIEU thì báo cáo ghi đúng như vậy, không diễn giải thành con số.
