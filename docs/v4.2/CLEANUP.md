# Dọn dẹp bản cũ (25/12/2026)

Mốc Git trước khi dọn: tag `pre-cleanup-v4.2`. Không file nào bị xóa khỏi lịch sử Git.

## Phân loại
| Nhóm | Thành phần | Xử lý |
|---|---|---|
| Bản chính thức | `v42/`, `START_V42.ps1`, `STOP_V42.ps1` | Giữ |
| Thư viện nền còn được import | `v4/`, `v41/`, `tools/quant/{forecast_eval,calibrate,regime,strategy_gate,trading_rules}.py`, `automation_guard.py`, `automation.json`, `config/calendar.json` | Giữ tại chỗ |
| Bản cũ | `apps_script/` (bảng điều khiển Google Apps Script), `config/github-workflows/market-cycle.yml` | Chuyển vào `archive/legacy-google-apps-script/`, `archive/legacy-github-workflow/` |
| Công cụ của lõi cũ | `tools/quant/{install_kb,kb_audit,mission_check,system_audit}.py`, `kb/`, `ban_do_tri_thuc.json`, `nguon_tai_lieu.csv`, `scripts/token_diag.py` | Chuyển vào `archive/legacy-kb-tools/` |
| Script trùng chức năng | `scripts/check_host.py` (V4), `scripts/check_v41.py` (V4.1): đã có `scripts/check_v42.py` | Chuyển vào `archive/checks-v4-v41/` |
| Thử nghiệm | `Dockerfile`, `.dockerignore` (chưa từng chạy trên máy này) | Chuyển vào `archive/experimental-docker/` |
| Điểm khởi động trùng | `start_v42.cmd` (chỉ gọi lại `START_V42.ps1`) | Xóa khỏi cây làm việc; còn trong Git |
| Thư viện ngoài | Không có: mọi file chỉ import thư viện chuẩn | Thêm `requirements.txt` ghi rõ |

Trước khi chuyển, từng file được tìm tham chiếu trong toàn bộ code, test và cấu hình: không file `.py` nào đang dùng import các file đã chuyển.
Tham chiếu duy nhất trong phần đang dùng (`.agents/skills/knowledge-evolution/SKILL.md`) đã được sửa đường dẫn.

## Cố ý không đụng tới
- `data/` (mọi file CSDL, kể cả `v4.db`, `v4_test.db` của bản cũ), sổ dự báo, `logs/`, `reports/`, `models/registry.json`.
- `cloud_original/`: bản gốc từ Google Drive, giữ để đối chiếu.
- `docs/v4/`, `docs/v4.1/`, `docs/mission/`, `docs/prompts/`: tài liệu và yêu cầu gốc, còn được tham chiếu.
- Các worktree khác (`model-ck`, `model-ck-v41`, `model-ck-gemini`) và các nhánh của chúng.
- Nhánh `gemini-swarm`: không có công việc nào của Gemini chưa tích hợp.

## Chưa làm
- `v4/` và `v41/` vẫn có lệnh chạy máy chủ riêng (cổng 8765, 8766). Chúng không còn là điểm khởi động chính thức nhưng chưa bị gỡ, vì test của hai bản đó dùng chúng.
- Tên thư mục `v4`, `v41`, `v42` giữ nguyên: đổi tên sẽ phải sửa mọi import và làm hỏng khả năng đối chiếu với các nhánh cũ.
