# MODEL-CK V4.3: báo cáo tích hợp SSI FastConnect

Ngày: 2026-12-25. Kết luận ngắn: **chưa có lần gọi nào tới máy chủ SSI.** Máy này không có khóa FastConnect, nên toàn bộ lớp SSI mới được đối chiếu với tài liệu chính thức và thử với máy chủ giả trong test. Mọi giá trên giao diện vẫn là dữ liệu cục bộ, mang nhãn DỮ LIỆU LƯU và DỮ LIỆU CŨ.

## 1. Trạng thái từng module

| Module | File | Trạng thái | Mức kiểm chứng |
|---|---|---|---|
| A. Xác thực Data | `v43/ssi/auth.py` | viết xong, chưa chạy với khóa thật | DOCS_VERIFIED |
| B. Dữ liệu thị trường (REST) | `v43/ssi/market_data.py` | viết xong, chưa chạy với khóa thật | DOCS_VERIFIED |
| C. Streaming | `v43/ssi/streaming.py` | **khóa**: `connect()` luôn báo LOCKED; chỉ có hàm dựng tên kênh và lịch kết nối lại | `STATUS: UNVERIFIED_OR_OFFLINE` |
| D. Tài khoản, danh mục (chỉ đọc) | `v43/ssi/account_portfolio.py` | viết xong, chưa chạy; chưa nối vào giao diện | DOCS_VERIFIED |
| E. Đặt lệnh | `v43/ssi/trading.py` | **khóa**: không có mã gửi, sửa, hủy lệnh; `place_order()` luôn báo LOCKED kể cả khi bật công tắc | `STATUS: UNVERIFIED_OR_OFFLINE` |

Lệnh kiểm tra đã chạy:

```
> py -3.13 -m v43.ssi status      (thoát 0)
NOT_CONFIGURED   DOCS_VERIFIED          SSI FastConnect Data (giá, OHLC, chỉ số)
NOT_IMPLEMENTED  UNVERIFIED_OR_OFFLINE  SSI streaming giá thời gian thực
NOT_CONFIGURED   DOCS_VERIFIED          SSI tài khoản (số dư, vị thế, sổ lệnh: chỉ đọc)
LOCKED           UNVERIFIED_OR_OFFLINE  SSI đặt lệnh
> py -3.13 -m v43.ssi check       (thoát 1)
NOT_CONFIGURED: chưa khai SSI_DATA_CONSUMER_ID và SSI_DATA_CONSUMER_SECRET trong .env. Không gọi ra ngoài.
```

## 2. Điều đã đối chiếu với tài liệu chính thức

Nguồn: https://guide.ssi.com.vn/ssi-products/fastconnect-data/api-specs , mã nguồn gói chính thức https://github.com/SSI-Securities-Corporation/python-fcdata , và cổng https://developers.ssi.com.vn/ .

**Data V2** (đang dùng trong mã):

| Mục | Giá trị |
|---|---|
| Địa chỉ gốc | `https://fc-data.ssi.com.vn/` |
| Xin token | `POST api/v2/Market/AccessToken`, thân `{"consumerID", "consumerSecret"}`; token ở `data.accessToken`; gửi kèm `Authorization: Bearer <token>` |
| Endpoint GET | `api/v2/Market/` + `Securities` (`market`), `SecuritiesDetails` (`market`, `symbol`), `IndexList` (`exchange`), `IndexComponents` (`indexCode`), `DailyOhlc` và `IntradayOhlc` (`symbol`, `fromDate`, `toDate`, `ascending`), `DailyIndex` (`indexId`, `fromDate`, `toDate`), `DailyStockPrice` (`symbol`, `fromDate`, `toDate`, `market`) |
| Phân trang | `pageIndex` 1–10, `pageSize` là một trong 10, 20, 50, 100, 1000 (mã từ chối giá trị khác) |
| Ngày | `dd/mm/yyyy` |
| OHLC | `Open`, `High`, `Low`, `Close`, `Volume`, `Value` là chuỗi; mã đổi sang số, chuỗi rỗng thành thiếu |

**Trading V2** (chỉ phần đọc có trong mã): gốc `https://fc-tradeapi.ssi.com.vn`; `POST api/v2/Trading/AccessToken` (consumerID, consumerSecret, twoFactorType, code, isSave); GET `cashAcctBal`, `stockPosition`, `orderHistory`, `orderBook` với tham số `account`. Mã luôn gửi `isSave: false` và không lưu PIN/OTP.

Gói PyPI chính thức tên là `ssi-fc-data` và `ssi-fctrading` (không phải `ssi-fc-trading`). V4.3 **không cài** gói nào: lớp gọi HTTP viết bằng thư viện chuẩn theo đúng tài liệu, để không thêm phụ thuộc khi chưa có khóa để thử.

## 3. Điều CHƯA kiểm chứng

- Mọi hành vi thật của máy chủ SSI: chưa có lần gọi nào.
- Thời hạn token Data: SSI không công bố. Mã dùng 1.500 giây (`SSI_DATA_TOKEN_TTL_SECONDS`) và xin lại đúng một lần khi gặp 401.
- Con số giới hạn tần suất của V2: không tìm thấy. Mã lùi dần theo cấp số nhân (1, 2, 4 giây, tối đa 30, có nhiễu), tôn trọng `Retry-After`, bỏ cuộc sau 4 lần.
- Khóa Data và khóa Trading có phải hai bộ riêng hay không: tài liệu không nói rõ. `.env.example` tách hai bộ biến.
- Môi trường thử: V2 không có; UAT của V3 đã được thông báo nhưng chưa có địa chỉ.
- `DailyIndex`: tài liệu hướng dẫn và mã SDK liệt kê tham số khác nhau (`ascending` so với `orderBy`/`order`). Mã theo tài liệu hướng dẫn.
- Streaming: tài liệu mô tả SignalR tại `https://fc-datahub.ssi.com.vn/`, hub `FcMarketDataV2Hub`, kênh dạng `X-QUOTE:SSI`, `MI:VN30`. Chưa viết kết nối vì thư viện chuẩn Python không có SignalR và không có khóa để thử.

## 4. V2 sắp bị tắt

Theo cổng dành cho nhà phát triển của SSI: API V3 ra mắt 20/04/2026 (`https://api.ssi.com.vn`, `POST /api/v3/auth/token`, dữ liệu dưới `/api/v3/data/`). V2 được sửa lỗi đến 31/12/2026 và tắt sau 30/06/2027. V4.3 dùng V2 vì tài liệu và SDK của V2 đầy đủ hơn tại thời điểm viết. **Việc cần làm ở bản sau:** chuyển `auth.py` và `market_data.py` sang V3 trước 30/06/2027, khi có khóa để thử. Các điểm của V3 chưa rõ: thời hạn token, định dạng ngày, tên tham số phân trang (tài liệu dùng cả `pageIndex` lẫn `pageNumber`), cách truyền token cho WebSocket.

## 5. Xử lý lỗi, giới hạn tần suất, bộ nhớ đệm

| Tình huống | Hành vi | Test |
|---|---|---|
| Chưa khai khóa | `SSIError(NOT_CONFIGURED)`, không gọi mạng | `SSI.test_secrets_and_order_lock` |
| 401/403 | xin token mới một lần rồi thử lại; vẫn lỗi thì `AUTH` | `SSI.test_rate_limit_backoff_and_token_refresh` |
| 429, 500–504 | chờ theo `Retry-After` hoặc lùi dần; tối đa 4 lần; rồi `RATE_LIMIT` / `UPSTREAM` | như trên |
| Mất mạng | thử lại, rồi `NETWORK` | như trên |
| Phản hồi không có `data` | `BAD_RESPONSE` | `SSI.test_errors_are_structured` |
| Endpoint ngoài danh sách đã đối chiếu | `LOCKED`, không gọi | như trên |
| Gọi lặp | giữ kết quả theo thời hạn: danh mục mã 24 giờ, OHLC ngày 5 phút, trong phiên 15 giây; kết quả từ bộ đệm mang nhãn CACHED | `SSI.test_documented_flow` |

Mỗi kết quả của `MarketData.call()` mang phong bì `data_source = SSI_FC_DATA`.

## 6. Bảo mật

| Yêu cầu | Cách đáp ứng | Bằng chứng |
|---|---|---|
| Khóa chỉ nằm trong `.env` | `v43/ssi/config.py` đọc `.env` và biến môi trường; không có khóa nào trong mã | tìm trong mã |
| `.env` không vào Git | `.gitignore` có `.env`, `.env.*`, `*.pem`, `*.key`; `.env.example` được phép | `SSI.test_env_example_and_gitignore` |
| Tách khóa Data và Trading | hai nhóm biến riêng; lớp Data không bao giờ đọc biến Trading | `.env.example` |
| Không xin OTP để thử dữ liệu | `auth.py` chỉ dùng consumerID/secret của Data | mã nguồn |
| Khóa không xuống trình duyệt | `config.status()` chỉ trả tên biến và trạng thái | test đặt khóa giả rồi tìm trong JSON trạng thái |
| Khóa không vào log | log chỉ ghi đường dẫn và mã HTTP | `http.py` |
| `SSI_TRADING_EXECUTION_ENABLED=false` mặc định | đúng; bật lên cũng bị bỏ qua vì không có mã đặt lệnh | test bật công tắc, `place_order` vẫn báo LOCKED |
| Không có chỗ khai PIN, OTP, khóa RSA | đúng | test trên `.env.example` |

Điều khoản của SSI cấm chuyển dữ liệu cho bên thứ ba. Máy chủ V4.3 chỉ nghe trên 127.0.0.1.

## 7. Khi bạn có khóa

1. Sao `.env.example` thành `.env`, điền `SSI_DATA_CONSUMER_ID` và `SSI_DATA_CONSUMER_SECRET` (chỉ bộ Data).
2. Chạy `py -3.13 -m v43.ssi check`: lệnh này xin token và gọi một endpoint chỉ đọc, in kết quả.
3. Báo lại kết quả. Việc nạp giá SSI vào CSDL và hiện nhãn TRỰC TUYẾN/TRỄ trên giao diện **chưa được nối**: phải thấy phản hồi thật trước rồi mới viết phần ghi vào bảng giá.
