# model-ck (stock-analyst)

Bản cục bộ dựng ngày 25/12/2026 từ thư mục Google Drive "Antigravity ck"
(https://drive.google.com/drive/folders/1tf2f2DKX731dQ5qDyN30ryiUgpEMGNr9).

## Trạng thái: CHƯA CHẠY ĐƯỢC

Drive chỉ có tài liệu, công cụ kiểm định, skill và kho tri thức. Theo `docs/mission/MISSION.md`,
phần lõi nằm trong máy ảo Antigravity tại `/home/antigravity/stock-analyst` và chưa có ở đây:

- `runner.py`, `server.py`, `engine/`
- `data/platform.db` (lịch sử dự báo)
- `knowledge_base_v4/`, `reports/`, `logs/`
- `requirements.txt` (có được nhắc tới, chưa xác nhận là tồn tại)

Khi lấy được phần lõi, đặt vào đúng các đường dẫn trên. Không tạo file thay thế.

## Cấu trúc

| Đường dẫn | Nội dung |
|---|---|
| `cloud_original/` | Bản gốc tải từ Drive, kèm `MANIFEST.csv` (SHA-256). Không sửa |
| `tools/quant/` | Công cụ dự báo, hiệu chuẩn, kiểm toán; `kb/` là kho tri thức D2 đến D6 |
| `.agents/skills/` | 6 skill của dự án |
| `docs/mission/` | Nhiệm vụ W00 đến W16 và tiến độ |
| `docs/prompts/` | Các prompt và tài liệu yêu cầu |
| `automation_guard.py`, `automation.json` | Bộ chạy lịch, cần `runner.py` |
| `config/github-workflows/` | Workflow GitHub, cố ý để ngoài `.github/` nên chưa kích hoạt |
| `apps_script/` | Google Apps Script phân loại tài liệu trên Drive |
| `scripts/` | `token_diag.py` |

## Đồng bộ

Đây là bản tải một lần, chưa tự đồng bộ. Hướng phù hợp là một repo GitHub private chứa dự án trong máy ảo.
