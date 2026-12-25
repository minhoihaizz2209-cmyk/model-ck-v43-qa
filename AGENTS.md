# Hướng dẫn cho agent

- Bản đang dùng là `v42/`; đọc `README.md` và `V42_RELEASE_REPORT.md` trước. Điểm khởi động duy nhất: `START_V42.ps1`. `v4/` và `v41/` là thư viện nền; lõi cũ (`runner.py`, `engine/`, `platform.db`) đã bị bỏ theo quyết định của người dùng.
- `docs/mission/` và `docs/prompts/` là tài liệu tham khảo. Chỉ thực hiện khi người dùng yêu cầu rõ.
- Không sửa `cloud_original/`.
- Không bịa số liệu hiệu suất, winrate hay nguồn. Mọi con số phải đến từ code đã chạy và dữ liệu có thật.
- `data/v4.db` chỉ chứa dữ liệu thật (FACT), `data/v4_test.db` chỉ chứa dữ liệu giả (TEST). Không trộn.
- Không xóa hay sửa lịch sử dự báo; sao lưu `data/v4.db` trước khi đổi cấu trúc.
- Không kết nối tài khoản giao dịch, không đặt lệnh, không mở host ra ngoài 127.0.0.1.
- Không in hoặc commit khóa bí mật.
- Trước khi commit: `py -3.13 -m v41.repair check`. Sau khi sửa máy chủ hoặc giao diện: `py -3.13 scripts/check_v42.py` và `py -3.13 scripts/ui_check.py`.
- Kế hoạch và ghi chú của người dùng (`investment_plan`, `investment_note`) chỉ ghi thêm. Không tự điền, không trộn với output của agent.
- File trong `archive/` là bản cũ: không import, không sửa.
- Nhánh `v4.1`: đọc `docs/v4.1/CHECKPOINT.md`. Tập khóa đã dùng, không chấm lại. Sửa lỗi thì đi qua `py -3.13 -m v41.repair try`.
- Nhánh `v4.2`: đọc `V42_RELEASE_REPORT.md` và `SWARM_PLAN.md`. Gemini chỉ ghi `docs/v4.2/QA_GEMINI.md` trên nhánh `gemini-swarm`. Phát hiện của QA phải có test tái hiện trước khi sửa.
