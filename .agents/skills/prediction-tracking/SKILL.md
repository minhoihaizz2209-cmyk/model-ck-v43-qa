---
name: prediction-tracking
description: Ghi và chốt dự báo trong sổ không sửa được. Dùng khi phát hành dự báo mới, khi dự báo đến hạn, hoặc khi cần biết hệ thống dự báo đúng bao nhiêu.
---

# Sổ dự báo

Sổ là bảng `forecast_ledger` trong `data/platform.db`. Bốn trigger của cơ sở dữ liệu chặn: ghi lùi ngày, sửa nội dung, xóa, chốt trước hạn.

## Lệnh
- Tạo hoặc nâng cấp sổ: `python3 tools/quant/forecast_eval.py init data/platform.db`
- Ghi dự báo của lượt chạy: (điền lệnh thật sau khi làm W04)
- Chốt dự báo đến hạn: (điền lệnh thật sau khi làm W04)
- Chấm điểm: `python3 tools/quant/forecast_eval.py score --db data/platform.db --target 0.70 --baseline 0.60`
- Tách theo nhóm: thêm `--by symbol`, `--by sector`, `--by regime` hoặc `--by signal`

## Quy tắc
- Mỗi dự báo đủ trường: thời điểm, dữ liệu tính đến lúc nào, mã, ngành, loại tín hiệu, xác suất tăng / giảm / đi ngang, khoảng giá, kỳ hạn, ngày đến hạn, luận điểm, yếu tố chính, điều kiện vô hiệu, trạng thái thị trường.
- Không sửa dự báo sau khi biết kết quả. Trigger từ chối thì không tìm cách vượt, không tắt trigger.
- Dự báo dựng lại từ lịch sử nằm trong file CSV, không nạp vào sổ.
- Công cụ trả CHUA_DU_DU_LIEU thì báo cáo ghi đúng như vậy, không diễn giải thành con số.
