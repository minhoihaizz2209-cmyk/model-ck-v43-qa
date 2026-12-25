# Checkpoint V4.1, 25/12/2026

Thư mục: `C:\Users\Hi\Projects\model-ck-v41`, nhánh `v4.1`. V4 vẫn ở `C:\Users\Hi\Projects\model-ck`, nhánh `main`.

## Chạy lại
```powershell
cd C:\Users\Hi\Projects\model-ck-v41
py -3.13 -m v41.server --supervise     # http://127.0.0.1:8766
py -3.13 -m v41.repair check           # mọi nhóm test
py -3.13 scripts/check_v41.py          # kiểm tra độc lập, cần máy chủ đang chạy
```
Nhật ký: `logs/v41_server.log`, `logs/v41_supervisor.log`, `reports/v41/repairs.jsonl`.

## Quy tắc phải giữ
- Tập khóa đã dùng (`reports/v41/holdout.lock`). Không xóa khóa để chấm lại. Xác nhận tiếp theo phải là dữ liệu sau 01/08/2025.
- Lần thử mới: ghi giả thuyết vào `PROTOCOL.md` hoặc `AMENDMENTS.md` và commit trước khi chạy. Đã dùng 9 lần thử.

## Chờ người dùng
1. Server thật: máy này không có Docker, WSL đang tắt, chưa có tài khoản cloud nào được cấu hình. Cần một server có SSH.
2. Giá sau 01/08/2025 có quyền sử dụng (SSI FastConnect, vnstock 6 với khóa riêng, hoặc CSV xuất từ công ty chứng khoán).
3. Nguồn tin tức và báo cáo tài chính có ngày công bố.

## Bước tiếp theo
Có giá mới thì chạy bài thử 7 ngày gần đây và ghi dự báo tiến vào sổ. Có tin tức hoặc báo cáo tài chính thì kiểm định thành yếu tố mới; chỉ thêm biến thể từ giá thì khó kỳ vọng khá hơn.
