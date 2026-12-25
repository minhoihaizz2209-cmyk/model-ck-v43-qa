# MODEL-CK V4.3: kiến trúc

Ngày viết: 2026-12-25. Nhánh `v4.3`, tách từ `v4.2` tại `a318979` (tag `checkpoint-pre-v43`).

## 1. Kiểm kê trước khi làm (M0)

| Thành phần có sẵn (V4.2.1) | Trạng thái | Quyết định |
|---|---|---|
| `v4/` lõi: kết nối SQLite, luật giá, sổ dự báo, máy chủ `http.server` | chạy tốt, có test | giữ nguyên |
| `v41/` kho nghiên cứu, bộ chạy hồi quy `v41.repair` | chạy tốt | giữ nguyên, thêm nhóm test V4.3 |
| `v42/` 8 agent, điều phối, worker, backtest, kế hoạch và ghi chú danh mục, giám sát hệ thống | chạy tốt | giữ nguyên, V4.3 gọi lại |
| `v42/dashboard.html` 24 trang | chạy tốt nhưng trang đầu là thông tin hệ thống, không có sổ tiền | giữ cho V4.2; V4.3 có trang riêng |
| `data/research.db`: 37.278 dòng giá (30 mã VN30, đến 2025-08-01), 134.334 dự báo đã khóa, 10 lô mô phỏng | nguyên vẹn | sao bằng API backup của SQLite sang worktree mới; bản gốc không đổi |
| Tin tức, báo cáo tài chính | 0 dòng | không bịa; giao diện ghi rõ là chưa có |
| Giá mở cửa, chỉ số VN30/HNX/UPCoM, khối ngoại, sổ lệnh | không có trong dữ liệu | ghi rõ là không có |

Nợ kỹ thuật đã thấy: phiên bản nằm rải trong nhiều file (`VERSION = "4.2.1"` trong mã); API không cho biết số liệu là thật, mô phỏng hay dự báo; không có sổ tiền nên không tính được tiền mặt và lãi/lỗ đã thực hiện.

## 2. Quyết định chính và chi phí chuyển đổi

**Không thêm framework giao diện.** Đã cân nhắc React + Vite:

| | Giữ HTML tĩnh + JS thuần | React + Vite |
|---|---|---|
| Phụ thuộc mới | 0 | Node toolchain, khoảng 200 gói npm |
| Bước build | không | có; thêm một thứ có thể hỏng khi khởi động |
| RAM khi phát triển | không đáng kể | máy chủ dev vài trăm MB; máy này thường chỉ còn 1–1,5 GB trống |
| CSP | `default-src 'none'`, không tải gì từ ngoài | phải nới hoặc cấu hình thêm |
| Viết lại | 0 | toàn bộ 24 trang V4.2 |
| Lợi ích với một người dùng, một máy | đủ | không rõ |

Kết luận: giữ HTML tĩnh. Một file `v43/terminal.html` (khoảng 510 dòng), dựng DOM bằng `textContent`, không dùng `innerHTML`.

**Không nhúng Lightweight Charts.** Thư viện cần giá mở cửa để vẽ nến, mà dữ liệu không có giá mở cửa; nó còn tạo một thẻ `<style>` lúc chạy và thêm 200 kB cùng nghĩa vụ ghi công. Thanh cao-thấp-đóng cửa, khối lượng, MA20/MA50 được vẽ bằng SVG tự viết. Khi có OHLC từ SSI thì xét lại.

**Backend giữ thư viện chuẩn Python.** Không thêm gói nào; `requirements.txt` không đổi.

**V4.3 là gói mới `v43/` đặt trên `v42/`**, không sửa logic của V4.2. V4.2 vẫn chạy được ở cổng 8767; V4.3 dùng cổng 8768.

## 3. Sơ đồ

```
trình duyệt ── GET/POST 127.0.0.1:8768 ──> v43.server (http.server, một tiến trình)
                                             ├─ provenance.py  phong bì nguồn dữ liệu, phiên bản
                                             ├─ book.py        sổ tiền mô phỏng (ledger), watchlist, phí
                                             ├─ budget.py      ba kịch bản phân bổ
                                             ├─ news.py        xếp hạng, gộp tin trùng, đọc RSS do người dùng khai
                                             ├─ rules.py       biên độ, bước giá, lô, T+2, thuế, mã màu
                                             ├─ ssi/           auth, market_data, account_portfolio, streaming (khóa), trading (khóa)
                                             └─ v42.*          agent, backtest, kế hoạch, ghi chú, giám sát
v43.worker (tiến trình riêng) ── chạy chuỗi 8 agent của v42, ghi nhịp vào data/run/worker.json
data/research.db (SQLite, các bảng sổ chỉ ghi thêm)
config/version.json (nguồn duy nhất của phiên bản)
```

## 4. Hợp đồng API

Mọi phản hồi GET: `{"meta": <phong bì>, "data": ...}`. Phong bì:

```json
{"data_source": "SSI_FC_DATA | LOCAL_DB | MODEL_ENGINE | DEMO_FIXTURE",
 "data_status": "LIVE | DELAYED | CACHED | SIMULATED | PREDICTED | DEMO",
 "as_of_timestamp": "2025-08-01T15:00:00+07:00", "fetched_at": "2026-12-25T20:08:49+07:00",
 "is_stale": true, "stale_reason": "Giá mới nhất là ngày 2025-08-01, cũ 511 ngày; ..."}
```

Một trang thường trộn nhiều loại số, nên từng phần bên trong mang `provenance` riêng: sổ tự ghi là `SIMULATED`, dự báo là `PREDICTED`, giá lịch sử là `CACHED`. Không route nào trả `LIVE` cho giá; `LIVE` chỉ dùng cho trạng thái tiến trình đo tại thời điểm gọi.

| Route | Nội dung | Nguồn / trạng thái |
|---|---|---|
| `GET /health` | sức khỏe CSDL, khóa chống sửa, phiên bản | LOCAL_DB / CACHED |
| `GET /api/system/version` | phiên bản, build, ngày phát hành, môi trường, lịch sử thay đổi | LOCAL_DB / CACHED |
| `GET /api/home` | NAV, tiền, lãi/lỗ, cổ phiếu chính, thị trường, tin, nhận định AI, cảnh báo | theo từng phần |
| `GET /api/book` | danh mục, sổ giao dịch, đường NAV, cảnh báo, trường kế hoạch | LOCAL_DB / SIMULATED |
| `GET /api/position?s=` | một vị thế: số liệu, kế hoạch, ghi chú, đánh giá của agent | SIMULATED + PREDICTED |
| `GET /api/market` | bảng giá 30 mã, VN-Index, độ rộng, ngành, watchlist | LOCAL_DB / CACHED |
| `GET /api/symbol?s=` | thanh giá 750 phiên, phiên gần nhất, dự báo, agent, tin | CACHED + PREDICTED |
| `GET /api/news` | năm góc nhìn tin đã xếp hạng | LOCAL_DB / CACHED |
| `GET /api/forecasts`, `/api/history?h=` | dự báo hiện tại, sổ dự báo | MODEL_ENGINE / PREDICTED |
| `GET /api/performance` | kiểm toán mô hình, tách 5 loại bản ghi | MODEL_ENGINE / SIMULATED |
| `GET /api/live`, `/api/agents`, `/api/memory` | phòng điều khiển agent | LOCAL_DB |
| `GET /api/settings` | giám sát hệ thống, tích hợp, phí, CSDL, phiên bản | LOCAL_DB / LIVE (trạng thái tiến trình) |
| `POST /api/ledger` | nạp, rút, mua, bán mô phỏng | ghi, chỉ thêm |
| `POST /api/plan`, `/api/note`, `/api/watchlist`, `/api/settings` | dữ liệu người dùng nhập | ghi |
| `POST /api/budget` | tính ba kịch bản | chỉ tính, mở CSDL ở chế độ chỉ đọc |
| `POST /api/run` | xin worker chạy lại chuỗi agent | 409 nếu worker không chạy |

POST chỉ nhận khi `Host` là `127.0.0.1`/`localhost` và có header `X-Requested-With: model-ck` (trang web khác không gửi được header này nếu không qua CORS, mà máy chủ không bật CORS). Thân tối đa 20 kB. Sai dữ liệu trả 400 kèm lý do.

## 5. CSDL: phần thêm

| Bảng | Mục đích | Bảo vệ |
|---|---|---|
| `ledger` | DEPOSIT, WITHDRAW, BUY, SELL kèm phí, thuế | trigger chặn UPDATE và DELETE |
| `watchlist` | mã theo dõi | |
| `settings` | phí môi giới người dùng đặt | |

Không bảng cũ nào bị sửa hay xóa. Trường kế hoạch mới (điều kiện vào lệnh, chỉ báo chính, bội số định giá, tăng trưởng lợi nhuận, chất lượng dòng tiền, lợi thế cạnh tranh) nằm trong JSON của `investment_plan`, không cần đổi schema.

Quy ước sổ: giá tính bằng nghìn đồng (đã điều chỉnh), tiền tính bằng đồng. Lô mô phỏng có từ trước được coi là vốn góp bằng cổ phiếu, nên tiền mặt bằng 0 cho đến khi người dùng ghi khoản nạp. Bán theo FIFO, chỉ bán được cổ đã qua 2 phiên. Mỗi lần ghi, toàn bộ sổ được chạy lại từ đầu; dòng mới bị từ chối nếu có lúc tiền âm hoặc bán quá số cổ. Đẳng thức được kiểm trong test: NAV − vốn góp ròng = lãi/lỗ đã thực hiện + chưa thực hiện.

## 6. Mười mô-đun giao diện

| # | Mô-đun | Route chính |
|---|---|---|
| 1 | TỔNG QUAN | `/api/home` (không có CPU, RAM, PID, log) |
| 2 | DANH MỤC ĐẦU TƯ | `/api/book`, `/api/position` |
| 3 | THỊ TRƯỜNG | `/api/market` |
| 4 | TIN TỨC | `/api/news` |
| 5 | PHÂN TÍCH CỔ PHIẾU | `/api/symbol` |
| 6 | AI DỰ BÁO | `/api/forecasts`, `/api/history` |
| 7 | QUẢN LÝ NGÂN SÁCH | `/api/budget` |
| 8 | LỊCH SỬ HIỆU SUẤT | `/api/performance` |
| 9 | AI CONTROL ROOM | `/api/live`, `/api/agents`, `/api/memory` |
| 10 | CÀI ĐẶT HỆ THỐNG | `/api/settings` (giám sát, tích hợp, phí, dữ liệu, phiên bản) |

## 7. Phiên bản

`config/version.json` là nguồn duy nhất. `provenance.version()` thêm `build` (7 ký tự commit + số dòng reflog của nhánh) và tên nhánh, đọc thẳng từ `.git`, không gọi tiến trình con. Bản chưa phát hành mang hậu tố `-dev`; test kiểm tra `released` khớp với hậu tố này.

## 8. Phân công hai agent

| | Claude | Gemini (qua `agy`, chế độ plan) |
|---|---|---|
| Worktree | `model-ck-v43`, nhánh `v4.3` | `model-ck-v43-qa`, nhánh `v4.3-qa` |
| Việc | kiến trúc, code, SSI, test, phát hành | phản biện thiết kế, kiểm thử đối kháng |
| Ghi file | mọi thứ trừ `docs/reviews/gemini_*.md` | chỉ `docs/reviews/gemini_*.md` trong worktree của mình |

Hai bên không bao giờ ghi cùng file hay cùng nhánh.

## 9. Những thứ cố ý không làm

- Đặt lệnh thật, streaming giá: bị khóa trong mã, xem `SSI_INTEGRATION_REPORT.md`.
- Tóm tắt tin và chấm chiều tác động bằng mô hình ngôn ngữ: không có mô hình chạy nền; giao diện ghi NOT IMPLEMENTED.
- Dùng dự báo của mô hình để phân bổ vốn: mô hình chưa hơn mốc so sánh ngoài mẫu.
- Chuyển API SSI từ V2 sang V3: để bản sau, khi có khóa thật để thử.
