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

## Việc còn mở cho Gemini
- Xem lại các bản sửa của Claude trên nhánh `v4.2` (chưa làm).