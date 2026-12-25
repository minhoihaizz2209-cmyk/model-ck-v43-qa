---
name: knowledge-evolution
description: Đưa tài liệu mới vào kho tri thức có kiểm soát (kho chờ, phân hạng nguồn, tìm mâu thuẫn, kiểm tra trước khi thay). Dùng khi có tài liệu mới hoặc khi rà soát kho tri thức.
---

# Tiến hóa tri thức

## Quy trình
1. Tài liệu mới vào `knowledge_base_v4/staging/`, kèm nguồn, phiên bản, ngày, hạng nguồn: chính thống, học thuật, ngành, báo chí, diễn đàn.
2. `py -3.13 archive/legacy-kb-tools/kb_audit.py knowledge_base_v4 --out docs/mission/evidence/kb_audit.md` để tìm trùng, lỗi thời, mâu thuẫn.
3. Chạy bộ câu hỏi kiểm tra (`eval_runner.py`) trước và sau khi thêm.
4. Chỉ chuyển từ kho chờ sang kho chính khi kết quả kiểm tra không kém đi. Lưu phiên bản và lệnh hoàn tác.

## Quy tắc
- Tài liệu mới hơn không tự động đúng hơn. Khi mâu thuẫn với bản cũ: giữ cả hai trong kho chờ, ghi lý do chọn, ưu tiên hạng nguồn cao hơn và văn bản còn hiệu lực.
- Không ghi là đã đọc tài liệu khi chưa truy cập được. Chỉ nạp nguồn có quyền dùng cho phép.
- Thêm tài liệu không được coi là cải thiện hiệu suất dự báo. Hiệu suất chỉ đo bằng sổ dự báo.
