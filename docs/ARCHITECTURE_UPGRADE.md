# MODEL-CK V5: nâng cấp kiến trúc (Giai đoạn 1, PAPER DEMO)

Nhánh `v5.0`, tạo từ `v4.3.0`. Toàn bộ V4.x giữ nguyên và vẫn chạy như cũ; V5 là các gói mới đặt cạnh, dùng lại mã cũ ở những chỗ ghi dưới đây.

## 1. Kiểm kê kho mã trước khi nâng cấp

| Thành phần có sẵn | Vai trò | V5 dùng lại thế nào |
|---|---|---|
| `v4/core.py` | Lịch nghỉ lễ (`config/calendar.json`), giờ Việt Nam, kết nối CSDL | Lịch nghỉ lễ cho luật T+2,5 và lịch chạy |
| `v41/learn.py` | Cập nhật trí nhớ sau thí nghiệm | Thêm `knowledge_context()`: nạp thẻ tri thức V5 làm ngữ cảnh |
| `v41/store.py` | Bảng ngành `SECTOR` | Gắn ngành cho thẻ tri thức |
| `v43/rules.py` | Biên độ, bước giá, lô 100, phí, thuế | Nguồn luật duy nhất; `trading/vn_market_rules.py` nhập lại và thêm giờ thanh toán |
| `v43/news.py` | Bộ đọc RSS an toàn (chỉ https, không theo chuyển hướng, chặn địa chỉ nội bộ), bỏ dấu tiếng Việt | Bộ lấy tin V5 dùng đúng các hàm này |
| `v43/ssi/*` | Client SSI Data (chỉ đọc), khóa đặt lệnh | `workflows/market_feed.py` gọi client Data; không đụng phần giao dịch |
| `v43/server.py` (cổng 8768) | Web terminal | Thêm 2 đường dẫn chỉ đọc: `/api/v5/status`, `/api/v5/knowledge` |
| `data/research.db` | Giá lịch sử 30 mã VN30 (đến 2025-08-01), VN-Index | Chỉ đọc, qua lớp chống nhìn trước |
| `tests/` (unittest, 34 nhóm) | Kiểm thử V4.x | `pytest` chạy chung cả cũ lẫn mới |

V5 không sửa `v4/`, `v42/`, sổ mô phỏng `v43/book.py`, hay bất kỳ dữ liệu nào trong `research.db`.

## 2. Bốn trụ cột

```
orchestrator/   daemon không treo: SQLite trạng thái, preflight, gộp lượt bỏ lỡ, ngắt mạch, worker cô lập
knowledge/      kho tri thức (bản sao cục bộ của AI_Quant_Brain/), hàng đợi đồng bộ Drive, RAG, học tin hằng ngày
trading/        cổng BrokerInterface, VietnamPaperBroker, luật thị trường VN, stub SSI, khóa an toàn
workflows/      lịch tuần: bản tin sáng, đặt lệnh giấy, cuối ngày, kiểm toán thứ Sáu, tiến hóa cuối tuần, bảng điểm
backtest/       walk-forward chống rò rỉ, dùng chính broker giấy
alerts/         Telegram, Discord, file log; HANDOFF.md
scripts/        control.py (vận hành), e2e_week_simulation.py (mô phỏng 5 kịch bản)
```

### Trụ cột 1: bộ điều phối (`orchestrator/`)

- `state_store.py`: `data/system_state.db` (WAL) với `jobs`, `job_runs`, `circuit_breakers`, `circuit_events`, `heartbeats`, `token_ledger`, `pending_sync_queue`, `sync_state`.
- `scheduler.py`: lịch dạng `"mon-fri 08:15"`. Sau khi máy ngủ, mỗi tác vụ chỉ chạy bù **một** lượt mới nhất; lượt quá hạn (`valid_for_min`) bị bỏ, không chạy muộn (bản tin sáng không chạy sau 09:00).
- `daemon.py`: mỗi tác vụ là một tiến trình con riêng, có `timeout_sec`; hết giờ thì diệt cả cây tiến trình. Vòng lặp chỉ thăm dò nên một tác vụ treo không chặn tác vụ khác.
- `preflight.py`: CSDL, heartbeat, đĩa trống, mạng, tác vụ thượng nguồn `DONE`, ngân sách token Tier 1. Không đạt thì `DEFERRED` kèm lý do và thử lại theo backoff có jitter.
- `circuit_breaker.py`: 3 lỗi liên tiếp thì `OPEN` riêng module đó, sinh `HANDOFF.md`, báo `CRITICAL_ESCALATE`; hết thời gian chờ thì `HALF_OPEN` cho chạy thử một lượt.

### Trụ cột 2: tri thức (`knowledge/`)

- `drive_vault.py`: mọi đường dẫn phải nằm trong gốc kho; không có hàm xóa; ghi đè thì bản cũ vào `_archive/`; `lessons_learned.md` chỉ được nối thêm.
- `sync_manager.py`: ghi cục bộ trước, đồng bộ sau qua hàng đợi idempotent. Xung đột xét theo sha256: nếu bản trên Drive bị người khác sửa thì giữ bản đó, bản của máy lưu vào `_archive/conflicts/`.
- `rag_index.py`: FTS5 BM25 kết hợp TF-IDF (hoặc embedding cục bộ nếu cài), lọc theo ngày để không nhìn trước.
- `news_fetcher.py`, `daily_learner.py`: Tier 0 lấy tin, lọc trùng (SHA-256 và SimHash), gom cụm; Tier 1 chưng cất **một lần gọi** mỗi lượt; vượt `MAX_TIER1_TOKENS_PER_RUN` thì đóng gói và chuyển Tier 2.

Vì daemon là Python thuần nên không tự gọi được công cụ MCP. Có ba cách nối Drive, chọn bằng `DRIVE_SYNC_MODE` (xem `docs/DRIVE_BRIDGE.md`).

### Trụ cột 3: giao dịch giấy (`trading/`, `workflows/`, `backtest/`)

- `safety.py`: `TRADING_MODE = "PAPER_DEMO"`, `LIVE_TRADING_ENABLED = False` là hằng số trong mã, biến môi trường không đổi được.
- `paper_broker.py`: `data/paper_ledger.db`, NAV khởi đầu 100.000.000 đ; biên độ HOSE 7% / HNX 10% / UPCOM 15%; lô 100; cổ phiếu mua ngày T bán được từ 13:00 ngày T+2; tiền bán về T+2; phí 0,15% mỗi chiều, thuế bán 0,1%; trượt giá theo tỷ lệ lệnh so với khối lượng bình quân; giới hạn tỷ trọng 20% NAV, sàn tiền mặt, dừng mua khi sụt giảm ngày vượt ngưỡng, cấm bán khống.
- `ssi_adapter_stub.py`: cùng giao diện, mọi lời gọi đi qua khóa `LiveTradingLockedError`.
- `strategy.py`: luật Tier 0 đọc từ `strategy_playbook.yaml`; dùng chung cho giao dịch giấy và backtest.
- `workflows/forecasts.py`: bảng `predictions`, đăng ký trước 09:00, có trigger cấm sửa và cấm xóa.

### Trụ cột 4: cảnh báo (`alerts/`)

- `notifier.py`: Telegram, Discord, luôn ghi `logs/notifications.log`; chống trùng và giới hạn tần suất.
- `handoff_generator.py`: `HANDOFF.md` ở gốc repo và bản có dấu thời gian trong `04_Escalation_Handoffs/`, đủ 6 mục.

## 3. Ba tầng token

| Tầng | Ai chạy | Việc |
|---|---|---|
| Tier 0 | Python thuần, 0 token | Lấy tin, lọc trùng, SQLite, chỉ báo, khớp lệnh giấy, P&L, backtest, Brier, kiểm tra sức khỏe, cảnh báo |
| Tier 1 | Antigravity (`agy`, chế độ chỉ đọc) | Chưng cất tin, nhận định ngắn, xác nhận luận điểm khi có ứng viên mua, sửa lỗi nhỏ tối đa 3 lần |
| Tier 2 | Anthropic, có người duyệt | Quá tải dữ liệu, lỗi sau 3 lần sửa, hết ngân sách, chiến lược cần làm lại |

Không có `agy` hoặc đặt `AIQ_LLM_PROVIDER=offline` thì hệ thống vẫn chạy đủ: thẻ tri thức là thẻ trích xuất và được ghi rõ như vậy.

## 4. Giới hạn cần biết

1. **Dữ liệu giá đang dừng ở 2025-08-01.** Khi chưa có nguồn giá hằng ngày, các tác vụ giao dịch báo `DEFERRED` chứ không bịa giá. Nguồn có sẵn là SSI Data (cần khóa Data, chỉ đọc); client này viết theo tài liệu SSI và chưa từng chạy với khóa thật.
2. **Khớp lệnh theo nến ngày.** Lệnh LO khớp khi giá thấp nhất (mua) hoặc cao nhất (bán) trong ngày chạm giá đặt. CSDL không có giá mở cửa nên lệnh ATO bị từ chối, không suy đoán giá mở cửa.
3. **Giá trong CSDL là giá đã điều chỉnh**, nên trần/sàn là ước tính.
4. **Chiến lược mặc định là đường cơ sở**, chưa được chứng minh sinh lời. Kết quả backtest và một tuần mô phỏng không đủ để kết luận gì về tỷ lệ thắng.
5. **Phân loại lỗi dự báo là quy tắc cố định** (xem `workflows/forecasts.py`), không phải phân tích nhân quả.
6. **Số token là ước tính** (số ký tự chia 3), vì `agy` không báo lượng dùng.

## 5. Lộ trình nối SSI sau 30 ngày

1. Bảng điểm `data/live_readiness_scorecard.json` phải ghi `READY_FOR_SSI_INTEGRATION: true`.
2. Viết lớp truyền lệnh theo `SSITransport` trong `trading/ssi_adapter_stub.py` (xác thực, ký RSA, HTTP) theo tài liệu SSI tại thời điểm đó, và thử với tài khoản thật ở khối lượng nhỏ nhất.
3. Đổi hai hằng số trong `trading/safety.py`, tạo `config/live_unlock.json` chứa SHA-256 của hai khóa mở, đặt hai khóa đó trong `.env`.
4. Chiến lược, quản trị rủi ro, lịch chạy và báo cáo không phải sửa: chúng chỉ biết `BrokerInterface`.
