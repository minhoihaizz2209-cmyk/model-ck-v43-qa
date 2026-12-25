# Nối kho tri thức với Google Drive

Kho tri thức luôn được ghi vào `data/vault_mirror/` trước. Việc đưa lên Drive đi qua hàng đợi `pending_sync_queue`; mất mạng hoặc chưa cấu hình thì hàng đợi chỉ dài thêm, không mất gì.

Trên Drive chỉ có **một** thư mục được đụng tới: `AI_Quant_Brain/`. Hệ thống không có thao tác xóa; file bị thay thế được chuyển vào `_archive/`.

## Cách 1 (đơn giản nhất): Google Drive cho máy tính

1. Cài Google Drive for desktop, tạo thư mục `AI_Quant_Brain` trong Drive.
2. Trong `.env`:
   ```
   DRIVE_SYNC_MODE=local_folder
   DRIVE_LOCAL_FOLDER=G:\My Drive\AI_Quant_Brain
   ```
3. Tác vụ `drive_sync` chép file sang thư mục đó; ứng dụng Drive lo phần tải lên.

## Cách 2: cầu nối MCP qua một phiên agent

Daemon là Python thuần nên không gọi được công cụ MCP. Thay vào đó nó ghi **phiếu thao tác** ra đĩa, và một phiên agent có công cụ Drive (Antigravity hoặc Claude Code) thực hiện các phiếu đó.

1. Tạo thư mục `AI_Quant_Brain` trên Drive, lấy ID của nó (đoạn cuối trong đường dẫn thư mục).
2. Trong `.env`:
   ```
   DRIVE_SYNC_MODE=mcp_bridge
   DRIVE_ROOT_FOLDER_ID=<ID thư mục>
   ```
3. Tác vụ `drive_sync` ghi phiếu vào `data/drive_bridge/outbox/*.json`:
   ```json
   {"op": "create_file", "root_folder_id": "<ID>", "rel_path": "03_Weekly_Reviews/2025-W30/daily_2025-07-21.md",
    "sha256": "...", "payload": "<đường dẫn file nội dung>", "op_id": "..."}
   ```
   `op` chỉ có ba giá trị: `create_file`, `update_file` (kèm `file_id`), `move_to_archive` (kèm `new_rel_path` nằm trong `_archive/`).
4. Giao cho phiên agent lời nhắc sau (chạy định kỳ hoặc khi cần):

   > Đọc mọi file `data/drive_bridge/outbox/*.json`. Với mỗi phiếu, dùng công cụ Drive để thực hiện đúng `op` **bên trong thư mục có ID `root_folder_id`**, tạo các thư mục con theo `rel_path` nếu chưa có. Không thao tác trên bất kỳ file nào ngoài thư mục đó. Không xóa và không bỏ vào thùng rác bất kỳ file nào. Xong mỗi phiếu, ghi kết quả vào `data/drive_bridge/inbox/ack_<op_id>.json` dạng `{"rel_path": ..., "sha256": ..., "ok": true}` (hoặc `"ok": false, "error": "..."`), rồi cập nhật `data/drive_bridge/inbox/remote_index.json` dạng `{"<rel_path>": {"hash": "<sha256>", "file_id": "<id>"}}`.

5. Lượt `drive_sync` kế tiếp đọc các file `ack_*.json` và đánh dấu `SYNCED`. Phiếu chưa có xác nhận vẫn ở trạng thái `SENT`.

Phần phát hiện xung đột cần `remote_index.json` do agent cập nhật: nếu sha256 trên Drive khác cả bản cục bộ lẫn bản đã đồng bộ lần trước, bản trên Drive được giữ nguyên và bản của máy lưu vào `_archive/conflicts/`.

Hệ thống không gọi thẳng Google Drive REST API: việc đó cần đăng ký OAuth riêng và chưa được kiểm chứng trên máy này.

## Chưa cấu hình gì

`python scripts/control.py status` hiện dòng `Drive sync queue: PENDING n`. Mọi báo cáo vẫn đọc được trong `data/vault_mirror/`.
