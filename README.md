> **Dành cho AI agent (Antigravity Cloud):** khi người dùng nhắn "host cho tôi xem" hoặc yêu cầu mở preview, không cần đọc cả repo. Chỉ cần cài `pip install -r requirements.txt` (nếu thiếu) rồi chạy thẳng `python host_demo.py` và mở cổng preview (mặc định 8000) cho người dùng xem. Không cần `.env` hay API key. Chi tiết: `ANTIGRAVITY_PREVIEW.md`.

# MODEL-CK V4.3

Terminal đầu tư cổ phiếu Việt Nam chạy trên máy cá nhân: sổ danh mục mô phỏng có tiền mặt, phí, thuế và T+2; bảng giá 30 mã VN30; xếp hạng tin; dự báo của mô hình kèm kiểm toán; phòng thử phân bổ vốn.
Chỉ cần Python 3.13, không có thư viện ngoài (`requirements.txt`).

Ba điều cần biết trước khi dùng:

- **Không có giá thời gian thực.** Giá dừng ở 01/08/2025 (dữ liệu Kaggle). Chưa có khóa SSI FastConnect nên chưa có lần gọi nào tới SSI; xem `SSI_INTEGRATION_REPORT.md`.
- **Danh mục là sổ mô phỏng** do bạn tự ghi. Hệ thống không nối tài khoản chứng khoán và không đặt lệnh.
- **Mô hình dự báo chưa hơn mốc so sánh** ngoài mẫu. Không phải khuyến nghị mua bán.

Mỗi số liệu trên giao diện có nhãn nguồn: DỮ LIỆU LƯU, MÔ PHỎNG, DỰ BÁO, DỮ LIỆU CŨ, BẠN NHẬP.

## Chạy

```powershell
cd C:\Users\Hi\Projects\model-ck-v43
powershell -ExecutionPolicy Bypass -File START_V43.ps1     # bật backend + worker, mở http://127.0.0.1:8768
powershell -ExecutionPolicy Bypass -File STOP_V43.ps1      # chỉ dừng tiến trình của V4.3
```

Máy chủ chỉ nghe trên 127.0.0.1. `START_V43.ps1` không bật trùng nếu hệ thống đã chạy.

## Mười mô-đun

| # | Mô-đun | Nội dung |
|---|---|---|
| 1 | TỔNG QUAN | NAV, tiền khả dụng, vốn đang đầu tư, lãi/lỗ đã và chưa thực hiện (sau phí, thuế), lợi nhuận lũy kế; cổ phiếu chính; thị trường; tin; nhận định AI; cảnh báo |
| 2 | DANH MỤC ĐẦU TƯ | Vị thế theo nhóm ngắn hạn / dài hạn, kế hoạch và ghi chú từng mã, cảnh báo R:R; sổ nạp, rút, mua, bán |
| 3 | THỊ TRƯỜNG | Bảng giá 5 màu, trần/sàn ước tính, VN-Index, độ rộng, ngành, watchlist |
| 4 | TIN TỨC | Tin đã nạp, xếp theo mức liên quan tới danh mục, gộp bài trùng, nhãn xác nhận |
| 5 | PHÂN TÍCH CỔ PHIẾU | Biểu đồ cao-thấp-đóng cửa và khối lượng, MA20/MA50, dự báo, đánh giá của agent |
| 6 | AI DỰ BÁO | Xác suất T+1/T+5/T+10, khoảng 80%, sổ dự báo đã khóa |
| 7 | QUẢN LÝ NGÂN SÁCH | Ba kịch bản Thận trọng / Cân bằng / Tăng trưởng, tròn lô 100; xem `CAPITAL_ALLOCATION_REPORT.md` |
| 8 | LỊCH SỬ HIỆU SUẤT | Kiểm toán mô hình: trong mẫu, ngoài mẫu, tiến, mô phỏng, thật tách riêng, có n |
| 9 | AI CONTROL ROOM | Trạng thái 8 agent, lượt chạy, trí nhớ lỗi |
| 10 | CÀI ĐẶT HỆ THỐNG | Giám sát hệ thống, trạng thái tích hợp và khóa API, phí, dữ liệu, phiên bản |

## Lệnh thường dùng

```powershell
py -3.13 -m v41.repair check                      # toàn bộ test (V4 đến V4.3), 34 nhóm; tests/test_v43_qa.py là test tái hiện các phát hiện của Gemini
py -3.13 scripts/check_v43.py                     # tính lại độc lập bằng SQL, so với API đang chạy
py -3.13 scripts/ui_check_v43.py                  # mở 10 mô-đun trong Chrome, bắt lỗi giao diện
py -3.13 -m v43.ssi status                        # trạng thái tích hợp SSI (không in khóa)
py -3.13 -m v43.news load FILE.csv                # nạp tin (cột: symbol, published_at, title, source, ...)
py -3.13 -m v42.ingest fundamentals FILE.csv      # nạp chỉ số tài chính (bắt buộc có ngày công bố)
```

Khóa SSI: sao `.env.example` thành `.env` rồi điền. `.env` không vào Git.

## Cấu trúc

| Đường dẫn | Nội dung |
|---|---|
| `START_V43.ps1`, `STOP_V43.ps1` | Điểm khởi động và dừng chính thức |
| `v43/` | Bản đang dùng: phong bì nguồn dữ liệu, sổ tiền, thị trường, tin, ngân sách, máy chủ, `terminal.html`, `ssi/` |
| `v42/`, `v41/`, `v4/` | Thư viện nền mà `v43` dùng lại (agent, backtest, kế hoạch, kho dữ liệu, sổ dự báo) |
| `config/version.json` | Nguồn duy nhất của phiên bản và lịch sử thay đổi |
| `tests/`, `scripts/` | Test tự động; công cụ kiểm tra hệ thống đang chạy |
| `V43_ARCHITECTURE.md`, `DESIGN_RESEARCH_V43.md`, `SSI_INTEGRATION_REPORT.md`, `CAPITAL_ALLOCATION_REPORT.md`, `V43_RELEASE_REPORT.md` | Tài liệu của bản 4.3 |
| `START_V42.ps1`, `STOP_V42.ps1`, `V42_RELEASE_REPORT.md`, `docs/v4.2/` | Bản 4.2.1 (cổng 8767), giữ lại để hoàn tác |
| `archive/`, `cloud_original/` | Bản cũ và bản gốc. Không sửa |
| `data/`, `logs/` | CSDL, sổ dự báo, log. Không đưa vào Git, không xóa |

Hoàn tác về 4.2.1: `git checkout checkpoint-pre-v43` hoặc chạy worktree `model-ck-v42`. CSDL của hai bản là hai file riêng.

## V5: hệ điều phối tự động, kho tri thức và giao dịch giấy (nhánh `v5.0`, PAPER DEMO)

V5 thêm một daemon không treo, kho tri thức đồng bộ Drive, broker giấy theo luật thị trường Việt Nam và vòng kiểm toán, tiến hóa hằng tuần. Giao dịch thật bị khóa trong mã. Chi tiết: `docs/ARCHITECTURE_UPGRADE.md`.

```powershell
pip install -r requirements-dev.txt   # requirements.txt (PyYAML) để chạy, thêm pytest để kiểm thử
python host_demo.py                   # xem thử trên trình duyệt hoặc điện thoại: PAPER_DEMO, không cần .env
python scripts/control.py start        # chạy daemon (Ctrl+C để dừng)
python scripts/control.py status       # tác vụ, bộ ngắt mạch, token, hàng đợi Drive, bảng điểm sẵn sàng
python -m pytest -q                    # toàn bộ kiểm thử V4.x và V5
python scripts/e2e_week_simulation.py  # mô phỏng một tuần với 5 kịch bản nghiệm thu
```
