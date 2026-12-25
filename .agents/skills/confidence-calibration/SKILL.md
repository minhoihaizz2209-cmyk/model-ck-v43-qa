---
name: confidence-calibration
description: Hiệu chỉnh và kiểm tra độ tin cậy của xác suất dự báo (Brier, log loss, đường hiệu chuẩn). Dùng trước khi hiển thị xác suất cho người dùng và trong rà soát hằng tuần.
---

# Hiệu chỉnh độ tự tin

## Lệnh
- Kiểm tra trên lịch sử: `python3 tools/quant/calibrate.py walkforward --csv <file> --model <model> --horizon H --out <file_cal>`
  rồi `python3 tools/quant/forecast_eval.py compare --csv <file_cal> --old <model> --new <model>+cal --horizon H`
- Học bảng hiệu chỉnh từ sổ thật: `python3 tools/quant/calibrate.py fit --db data/platform.db --model <model> --horizon H --asof <hôm nay> --out data/calibration/<model>_hH.json`
- Áp dụng: `python3 tools/quant/calibrate.py apply --map <json> --p-up .. --p-down .. --p-flat ..`
- Đo: `forecast_eval.py score` in Brier, log loss, ECE và bảng độ tự tin so với tỷ lệ đúng thực tế.

## Quy tắc
- Chỉ dùng bản hiệu chỉnh khi `compare` trả MOI_TOT_HON. Kết luận khác: xác suất hiển thị bị chặn ở 60% và ghi "chưa hiệu chỉnh".
- Không tự nâng độ tự tin. Mức tự tin cao hơn mọi mức đã có kết quả thì dùng tỷ lệ của mức cao nhất đã quan sát.
- Bảng hiệu chỉnh chỉ học từ dự báo đã đến hạn trước ngày áp dụng.
