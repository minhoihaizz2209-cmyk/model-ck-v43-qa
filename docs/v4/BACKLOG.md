# Backlog V4

Nguồn: `docs/mission/MISSION.md`, `docs/prompts/`, và mission "Total System Takeover". Cập nhật 25/12/2026.

| Mã | Việc | Trạng thái | Ghi chú |
|---|---|---|---|
| W00 | Khởi động, sao lưu, kiểm toán | XONG | Git tag `pre-v4`, `REPORT.md` |
| W01 | HNX chuyển sang HOSE 28/12 | MỘT PHẦN | Hàm luật giá đạt 4 trường hợp bắt buộc. V4 chưa lưu sàn của từng mã nên dashboard chưa dùng trần/sàn |
| W02 | Kiểm toán logic và dữ liệu | MỘT PHẦN | Đã kiểm code V4. Lõi cũ: đóng, không còn dùng |
| W03 | Truy nguồn winrate 60% | ĐÓNG | Gắn với lõi cũ. Con số này chưa từng được kiểm chứng |
| W04 | Sổ dự báo không sửa được | XONG | Trigger chặn sửa, xóa; có test |
| W05 | Chạy lại lịch sử không nhìn trước | MỘT PHẦN | Baseline xong, có test. Chưa khóa tập kiểm định 30%, cần giá thật |
| W06-W11 | Mổ xẻ, hiệu chỉnh, giao dịch mô phỏng, trạng thái thị trường, yếu tố, cổng thăng hạng | CHỜ DỮ LIỆU | Công cụ gốc có trong `tools/quant/`, mới biên dịch, chưa chạy với V4 |
| W12 | Điều phối 10 vai trò | CHƯA LÀM | |
| W13 | Tiến hóa tri thức có kiểm soát | CHƯA LÀM | |
| W14-W15 | Nghiệm thu, thử nghiệm mở rộng | CHỜ DỮ LIỆU | |
| W16 | Mở rộng kho tri thức | CHƯA LÀM | |
| V4-1 | Nguồn giá thật | CHỜ NGƯỜI DÙNG | Xem `CHECKPOINT.md` |
| V4-2 | Tin tức, cảnh báo, biểu đồ giá trên dashboard | CHƯA LÀM | Cần nguồn dữ liệu |
| V4-3 | Chạy lịch cùng Windows | CHƯA LÀM | Nên bật sau khi có nguồn giá |
| V4-4 | Chuyển 6 skill trong `.agents/skills/` sang V4 | MỘT PHẦN | Đã đổi đường dẫn DB và lệnh Python. `knowledge-evolution` còn cần `knowledge_base_v4/` và `eval_runner.py`, chưa có |
| V4-5 | Knowledge Router (`apps_script/`) | CHƯA LÀM | Cần người dùng cấp quyền trên Google Drive |
