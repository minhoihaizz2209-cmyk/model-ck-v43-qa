# Sửa đổi giao thức, ghi TRƯỚC khi mở tập khóa (25/12/2026)

Agent kiểm định độc lập trả BAC_BO cho lần chuẩn bị đầu tiên. Không thấy rò rỉ dữ liệu. Các sửa đổi, đều quyết định khi chỉ mới thấy tập kiểm định:

1. H8 bị hủy vì học trên xác suất đã hiệu chỉnh của chính nó. Chạy lại thành H8b. Tổng số lần thử khai báo là 9.
2. Chiến lược mô phỏng: mua ở giá đóng cửa phiên kế tiếp (dự báo phát hành sau 15:00 nên không mua được ở giá ngày P); hòa điểm thì chia đều; danh mục đối chứng chịu cùng chi phí.
3. SES7 không báo cáo lãi mô phỏng vì các cửa sổ 7 phiên chồng lên nhau.
4. Báo cáo kèm số dự báo thật sự nghiêng hướng.
5. Nếu lệnh chấm hỏng giữa chừng trước khi in ra con số nào thì hoàn tác toàn bộ và được chạy lại; mỗi lần hỏng đều ghi vào `holdout_attempts.jsonl`. Phải diễn tập đạt trước.

Lưu ý khi đọc kết quả:
- Không giả thuyết nào được giữ, nên `v41_repair` trùng với `v4_baseline`. `v41_agents` chỉ khác khi có yếu tố đạt t >= 2,58.
- 70 tuần chia khối 5 tuần chỉ còn khoảng 14 khối, nên khoảng tin cậy là gần đúng.
- Mốc tích lũy trong `score_group` khởi động lại ở đầu mỗi tập. So sánh trực tiếp với V4 (`gap_vs_v4`) không bị ảnh hưởng.
