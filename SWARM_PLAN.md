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
