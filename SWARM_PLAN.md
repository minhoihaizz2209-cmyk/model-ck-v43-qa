# SWARM_PLAN: phối hợp Claude Code và Gemini

Tạo ngày 25/12/2026 bởi Claude Code. Trước đó file này KHÔNG tồn tại và nhánh `gemini-swarm` cũng không có trên máy
(đã tìm trong `C:\Users\Hi`, `D:\`, `E:\`). Gemini CLI 0.74.1 đã cài nhưng chưa đăng nhập; `agy` (Antigravity CLI, model Gemini) thì chạy được.
Vì vậy không có công việc nào của Gemini để tích hợp hay có thể bị ghi đè.

## Phân công
| Ai | Nhánh | Thư mục | Được ghi vào |
|---|---|---|---|
| Claude Code (kiến trúc lõi, tích hợp cuối) | `v4.2` | `C:\Users\Hi\Projects\model-ck-v42` | mọi thứ trừ `docs/v4.2/QA_GEMINI.md` |
| Gemini (QA độc lập) | `gemini-swarm` | `C:\Users\Hi\Projects\model-ck-gemini` | chỉ `docs/v4.2/QA_GEMINI.md` |

## Quy tắc
- Hai bên không ghi cùng một file. Gemini chạy ở chế độ chỉ đọc (`agy -p --mode plan`); báo cáo của nó được lưu nguyên văn.
- Không reset --hard, không force push. Điểm khôi phục: tag `pre-v4`, `v4.1-final`.
- Claude chỉ sửa theo phát hiện của Gemini sau khi tự tái hiện được lỗi. Phát hiện không tái hiện được thì ghi lại, không sửa.
- Sau mỗi lần merge: `py -3.13 -m v41.repair check`.

## Nhật ký
| Lúc | Ai | Việc | Kết quả |
|---|---|---|---|
| 25/12 18:2x | Claude | Tag `v4.1-final`, tạo nhánh `v4.2` và `gemini-swarm` từ tag đó | xong |
| 25/12 18:31 | Claude | Giao việc QA: `docs/v4.2/QA_TASK.md` trên commit V4.2 | xong |
| 25/12 18:4x | Gemini | Rà soát chỉ đọc, 19 phát hiện (2 BLOCKER, 12 MAJOR, 5 MINOR), ghi `docs/v4.2/QA_GEMINI.md` trên `gemini-swarm` | xong, không sửa file nào khác |
| 25/12 19:0x | Claude | Viết 8 test tái hiện (8/8 hỏng trước khi sửa), sửa QA-01..03, 05..14, 16, 19; để lại QA-04, 15, 17, 18 kèm lý do trong `V42_RELEASE_REPORT.md` | 21/21 nhóm test đạt |
| 25/12 19:0x | Claude | Merge `gemini-swarm` vào `v4.2` (chỉ thêm `QA_GEMINI.md`, không xung đột) | xong |
| 25/12 19:5x | Claude | Bản 4.2.1: giao diện mới (24 trang), phân loại danh mục ngắn hạn/dài hạn, ghi chú; dọn bản cũ vào `archive/` (tag `pre-cleanup-v4.2`) | test đạt, xem `V42_RELEASE_REPORT.md` |
| 25/12 20:0x | Claude | V4.3: tạo worktree `model-ck-v43` (nhánh `v4.3`, tag `checkpoint-pre-v43`) và `model-ck-v43-qa` (nhánh `v4.3-qa`) cho Gemini; commit 285831e | xong |
| 25/12 20:2x | Gemini | QA đối kháng chỉ đọc trên 285831e: 21 phát hiện (2 P0, 11 P1, 8 P2), ghi `docs/reviews/gemini_v43_qa.md` trên `v4.3-qa` (commit 31ac896) | xong, không sửa file nào khác |
| 25/12 20:5x | Claude | Viết 23 test tái hiện (23/23 hỏng trước khi sửa), sửa G43-01..13 và phần lớn G43-14..20; phần để lại ghi trong `V43_RELEASE_REPORT.md` | 34/34 nhóm test đạt |
| 25/12 21:xx | Claude | Merge `v4.3-qa` vào `v4.3` (chỉ thêm báo cáo của Gemini), phát hành 4.3.0 (STAGING) | xem `V43_RELEASE_REPORT.md` |

## Việc còn mở cho Gemini
- Xem lại các bản sửa G43 của Claude trên nhánh `v4.3` (chưa làm).
- Xem lại các bản sửa của Claude trên nhánh `v4.2` (chưa làm).

## V5.0 checkpoint (2026-12-25, Claude Code, nhánh `v5.0`)

- Đã xong Phase 0-5 của chỉ thị "Autonomous Local AI Quant & Knowledge OS (Paper Demo)": `orchestrator/`, `knowledge/`, `trading/`, `workflows/`, `backtest/`, `alerts/`, `scripts/control.py`, `scripts/e2e_week_simulation.py`.
- Đã kiểm chứng: `python -m pytest -q` 177 đạt; `python scripts/e2e_week_simulation.py` 5/5 kịch bản đạt (bằng chứng: `logs/e2e_last_run.json`).
- V4.x không bị sửa hành vi. Điểm chạm duy nhất: `v41/learn.py` (thêm `knowledge_context`), `v43/server.py` (thêm `/api/v5/status`, `/api/v5/knowledge`, chỉ đọc).
- Chưa kiểm chứng với dịch vụ thật: nguồn giá SSI Data (chưa có khóa), Tier 1 qua `agy`, Telegram/Discord, cầu nối Drive MCP.
- Giá trong `data/research.db` dừng ở 2025-08-01: các tác vụ giao dịch sẽ DEFERRED cho tới khi có nguồn giá hằng ngày.
- Giao dịch thật bị khóa trong `trading/safety.py`. Không agent nào được đổi hai hằng số đó khi chưa có người dùng duyệt.
