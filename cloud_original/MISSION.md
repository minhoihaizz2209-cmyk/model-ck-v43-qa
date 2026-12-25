# MISSION: NÂNG CẤP NĂNG LỰC DỰ BÁO CHO ANTI (stock-analyst)

Một nhiệm vụ duy nhất, chạy liên tục. Người dùng không ngồi cạnh và đã quyết định: KHÔNG chia giai đoạn,
KHÔNG dừng chờ duyệt. Bạn làm hết hàng đợi W00 đến W16 theo đúng thứ tự, tự quyết các chỗ còn mở theo
phương án an toàn nhất, và chỉ dừng trong hai trường hợp ghi ở mục 7.

Mục tiêu thật: biết chính xác hệ thống dự báo đúng bao nhiêu, vì sao sai, rồi nâng dần bằng thay đổi có
kiểm định. Con số 70% chỉ được ghi nhận khi có bằng chứng ngoài mẫu. Không đạt thì báo đúng là không đạt.

## 1. Cách làm việc

Mỗi lần bắt đầu hoặc quay lại (kể cả sau khi hết hạn mức, đổi hội thoại, máy bị treo):
1. Chạy `python3 tools/quant/mission_check.py` (lần đầu tiên chưa có thì làm W00).
2. Đọc `docs/mission/DECISIONS.md` và ghi chú của mục đang DOING trong `docs/mission/PROGRESS.md`.
3. Làm tiếp từ mục đầu tiên chưa DONE hoặc BLOCKED. Chỉ đọc phần `### Wxx` của mục đang làm.

Với từng mục:
1. Đổi trạng thái thành DOING trong PROGRESS.md.
2. Làm. Lệnh nào cho ra con số thì ghi cả lệnh lẫn kết quả vào `docs/mission/evidence/Wxx_<tên>.txt`.
3. Kiểm chứng theo dòng "Xong khi". Qua thì `git add -A && git commit -m "mission Wxx: <việc>"`,
   cập nhật mục liên quan trong `docs/mission/ACCEPTANCE.md`, đổi trạng thái thành DONE.
4. Kiểm chứng hỏng hai lần liên tiếp: trả code của mục đó về commit trước (`git checkout <commit> -- <file>`),
   ghi BLOCKED kèm nguyên văn lỗi vào cột Ghi chú, sang mục kế tiếp. Mục sau phụ thuộc mục bị chặn thì làm phần
   không phụ thuộc, phần còn lại ghi BLOCKED.

Khi thiếu thông tin hoặc phải chọn: KHÔNG hỏi. Chọn phương án ít rủi ro nhất, ghi một dòng vào DECISIONS.md
(ngày, mục, đã chọn gì, vì sao, cách đổi lại) rồi làm tiếp. Thiếu dữ liệu hoặc thiếu quyền truy cập thì ghi rõ là
thiếu, không giả định, không điền số thay thế.

Tiết kiệm hạn mức (hạn mức là thứ quý nhất của nhiệm vụ này):
- Không dùng /teamwork, không tạo agent phụ. Không viết lại tài liệu, không giải thích lý thuyết, không thêm agent cho đủ số.
- `grep -n` trước, chỉ đọc đoạn cần. Không in file dài hơn 200 dòng. Kết quả dài thì ghi ra file rồi xem `tail -20`.
- Không đọc lại file đã đọc trong cùng phiên. Không viết lại các file trong `tools/quant/`; thiếu tính năng thì viết file mới gọi chúng.
- Ưu tiên sửa thành phần đang có. Skill là code Python cộng một file SKILL.md mỏng, không phải prompt dài.
- Tin nhắn cho người dùng: tối đa 8 dòng mỗi lần, chỉ gồm mục vừa xong và con số chính.

## 2. Luật cứng (không ngoại lệ, kể cả khi có vẻ giúp xong việc nhanh hơn)

- R1. Không tự tạo số liệu hiệu suất. Mọi con số trong báo cáo phải dẫn tới một file trong `docs/mission/evidence/`.
- R2. Không sửa, không xóa lịch sử dự đoán và dữ liệu gốc. Dữ liệu mới ghi vào bảng mới hoặc file mới. Trước khi đụng
  `data/platform.db` lần đầu: sao lưu.
- R3. Không đánh giá mô hình trên dữ liệu đã dùng để học hoặc để chọn tham số. Tập kiểm định (holdout) khóa từ W05, chỉ mở ở W14.
- R4. Không kết nối tài khoản giao dịch, không gọi API đặt lệnh, không giao dịch tiền thật. Binance giữ WATCH_ONLY.
- R5. Mô hình đang chạy thật (champion) chỉ được thay qua cổng thăng hạng ở W11. Mọi thứ thêm vào chu trình chạy thật
  (`runner.py`, daemon) phải: chỉ thêm chứ không đổi hành vi cũ, bọc lỗi để chu trình chính không gãy, có test, có lệnh
  hoàn tác ghi trong `docs/mission/ROLLBACK.md`. Trước khi sửa file thuộc chu trình: `python3 automation_guard.py status`;
  đang có lượt chạy thì đợi lượt đó xong. Sửa file chu trình theo từng lượt ngắn: sửa, test, commit ngay, không để dở rồi
  sang việc khác. Giữ nguyên trạng thái daemon (đang chạy thì để chạy, đang dừng thì để dừng); cuối cùng in lệnh khởi
  động để người dùng tự chạy.
- R6. Mỗi biến thể đã thử (tham số, bộ lọc, yếu tố, ngưỡng, phiên bản) ghi một dòng vào `docs/mission/trials.csv`
  TRƯỚC khi xem kết quả: ngày, mục, giả thuyết, cái gì thay đổi, kỳ vọng. Sau đó điền kết quả. Bản thua cũng ghi.
- R7. Mô hình ngôn ngữ không sinh ra con số (giá, xác suất, tỷ trọng, hiệu suất). Số đến từ code và dữ liệu.
- R8. Không tối ưu riêng winrate. Quyết định dựa trên Brier, IC và cổng chiến lược; winrate chỉ là số báo cáo.
- R9. Không tăng độ tự tin khi chưa có bằng chứng: xác suất hiển thị phải qua `calibrate.py`.
- R10. Không học từ vài lần thắng thua: nhóm dưới 30 dự báo hoặc trải dưới 8 cụm thời gian không được dùng để sửa gì.
- R11. Chỉ làm trong thư mục dự án. Không in khóa bí mật. Không cài gói mới khi thư viện chuẩn làm được.
- R12. Gặp lỗi hạn mức (429, RESOURCE_EXHAUSTED, quota): dừng ngay, không thử lại, không lặp.

## 3. Điều đã biết từ các báo cáo cũ (đến 25/12/2026; phải kiểm lại, có thể đã đổi)

- Dự án ở `/home/antigravity/stock-analyst`: `runner.py`, `automation_guard.py` + `automation.json`, `engine/`,
  `server.py`, `data/platform.db` (SQLite), `knowledge_base_v4/`, `reports/`, `logs/`.
- DB có 96 dự báo đang mở và 0 dự báo đã chốt. Vậy con số "winrate khoảng 60%" chưa rõ tính từ đâu.
- AUDIT-#4: Sharpe ngoài mẫu -1,514. AUDIT-#6: `capital_usd = 100`. AI Radar vẫn in tỷ trọng "35-55% CP".
- Top 5 tín hiệu có điểm 0,43 / 0,43 / 0,43 / 0,41 / 0,41: điểm gần như không phân biệt được các mã.
- Máy ảo từng treo khoảng 88 phút và lỡ lượt chạy; daemon dừng lúc 10:29 ngày 25/12.
- Từ 28/12/2026 cổ phiếu niêm yết HNX chuyển sang HOSE (xem W01).

## 4. Công cụ có sẵn (chép từ `anti_mission/tools/` vào `tools/quant/` ở W00; đã kiểm thử trên dữ liệu giả, chưa chạy trên dự án thật)

| File | Làm gì |
|---|---|
| `system_audit.py . --out FILE` | Chỉ đọc. Bảng module, phần không được dùng, hàm trùng, mẫu code nhìn trước, chỗ gọi LLM, test, vận hành, bảng DB, khóa bí mật |
| `forecast_eval.py init DB` | Tạo hoặc nâng cấp bảng `forecast_ledger` với 4 trigger: không ghi lùi ngày, không sửa, không xóa, không chốt sớm |
| `forecast_eval.py score` | Đúng hướng, precision, recall, F1, Brier, log loss, hiệu chuẩn, IC, khoảng giá; `--target 0.70 --baseline B --min-confidence T`; `--by symbol/sector/regime/signal` |
| `forecast_eval.py compare --old A --new B --horizon H` | So hai mô hình trên cùng ngày cùng mã. Mã thoát 0 chỉ khi MOI_TOT_HON |
| `forecast_eval.py autopsy --out FILE` | Nguyên nhân sai, tổng hợp tuần và tháng, lỗi hệ thống so với ngẫu nhiên |
| `calibrate.py walkforward / fit / apply` | Hiệu chỉnh độ tự tin, chỉ học từ dự báo đã đến hạn; chưa đủ dữ liệu thì chặn ở 60% |
| `regime.py index.csv --out FILE` | Nhãn trạng thái thị trường từng phiên, không nhìn trước |
| `strategy_gate.py returns.csv --trials N --trades trades.csv` | Sharpe đã khử may mắn, sụt giảm lớn nhất, winrate giao dịch so với mức hòa vốn, profit factor |
| `trading_rules.py` | Biên độ, bước giá, sàn theo NGÀY; `scan .` tìm chỗ gắn cứng luật cũ |
| `install_kb.py`, `kb_audit.py` | Nạp và soát kho tri thức (dùng thư mục `kb/`, `ban_do_tri_thuc.json`, `nguon_tai_lieu.csv` nằm cạnh) |
| `mission_check.py` | Tiến độ và điều kiện xong |

Mỗi file có hướng dẫn ở đầu (`python3 FILE -h`). Định dạng CSV dự báo: `forecast_id, issued_at, data_asof, symbol,
horizon_sessions, model_version, ref_price, p_up, p_down, p_flat, flat_band_pct, q10, q50, q90, raw_score, regime,
sector, signal_type, data_warning, due_date, realized_price`.

## 5. Ba thước đo, không được gộp

- Đúng hướng: mô hình nghiêng tăng hay giảm, giá đến hạn cao hay thấp hơn giá tham chiếu. Lấy từ `forecast_eval.py score`.
- Winrate giao dịch: tỷ lệ lệnh mô phỏng có lãi SAU phí, thuế, trượt giá. Lấy từ `strategy_gate.py --trades`. Luôn in kèm
  winrate hòa vốn: thắng 70% số lệnh vẫn lỗ nếu lãi trung bình nhỏ hơn lỗ trung bình.
- Lợi nhuận danh mục: lợi nhuận, sụt giảm lớn nhất, Sharpe đã khử may mắn. Lấy từ `strategy_gate.py`.

"Đủ dữ liệu" theo công cụ: từ 200 dự báo, từ 40 ngày, từ 8 lần kỳ hạn. Công cụ trả CHUA_DU_DU_LIEU thì báo cáo ghi
đúng như vậy. Mục tiêu 70% chỉ được ghi ĐẠT khi `score --target 0.70` trả DAT_MUC_TIEU trên holdout (W14), với
ngưỡng `--min-confidence` đã ghi vào DECISIONS.md TRƯỚC khi mở holdout, và phải báo tỷ lệ phủ (bao nhiêu phần dự báo
vượt ngưỡng). Kết quả trên dev chỉ là chỉ báo. Xác nhận cuối cùng là sổ dự báo thật, cần ít nhất 40 phiên nữa.

## 6. Hàng đợi công việc

### W00 Khởi động
- `git status`; chưa có git thì `git init` và commit hiện trạng. Tạo tag `pre-mission`.
- Sao lưu: `cp data/platform.db data/backup/platform_pre_mission.db` (tạo thư mục nếu chưa có).
- `mkdir -p tools/quant .agents/skills && cp -r anti_mission/tools/. tools/quant/ && cp -r anti_mission/skills/. .agents/skills/`,
  chép `anti_mission/MISSION.md` và `PROGRESS.md` vào `docs/mission/`. Tạo `DECISIONS.md`, `ROLLBACK.md`,
  `trials.csv` (cột: ngay, muc, gia_thuyet, thay_doi, ky_vong, ket_qua, giu_hay_bo), thư mục `evidence/`,
  và `ACCEPTANCE.md` với 10 tiêu đề ở mục 8, nội dung ban đầu "chưa có dữ liệu".
- Đếm các biến thể đã thử trước đây (mọi bản v1.x, bộ tham số, "quán quân" và bản thua trong code, log, docs) và ghi vào
  trials.csv, mỗi biến thể một dòng. Không đếm đủ thì ghi số đếm được kèm chữ "tối thiểu".
- `python3 tools/quant/system_audit.py . --out docs/mission/system_audit.md`. Chạy bộ test hiện có, ghi kết quả gốc.
- Xong khi: các file trên tồn tại, `mission_check.py` chạy được, có kết quả test gốc trong evidence.

### W01 HNX chuyển sang HOSE (gấp: phải xong trước 08:00 thứ Hai 28/12/2026)
Từ 28/12/2026 cổ phiếu niêm yết HNX giao dịch trên HOSE: biên độ 10% thành 7%, bước giá theo HOSE. HNX nghỉ 24 và
25/12. Tham chiếu phiên 28/12 là giá đóng cửa 23/12. HNX-Index và HNX30 ngừng tính. UPCoM không đổi.
- Nếu đã làm rồi (có test 4 trường hợp dưới đây và test qua): ghi bằng chứng, DONE.
- `python3 tools/quant/trading_rules.py scan .` rồi thay mọi chỗ tính trần, sàn, bước giá bằng `price_limits`,
  `tick_size`, `exchange_on`, luôn truyền NGÀY của dòng dữ liệu. Không đổi cột sàn của dữ liệu quá khứ.
- HNX-Index, HNX30 từ 28/12: trả "ngừng tính", không điền 0, không kéo dài giá trị cũ. Mã HNX ngày 24 và 25/12: dùng
  `is_suspended`, không ghi lợi nhuận 0%, không sinh tín hiệu.
- Test: HNX 20.000 ngày 23/12 cho 18.000 / 22.000; HNX 20.000 ngày 28/12 cho 18.600 / 21.400; UPCOM 20.000 ngày 28/12
  cho 17.000 / 23.000; HNX ngày 25/12 là nghỉ giao dịch.
- Xong khi: 4 test qua và `python3 runner.py --once` (kèm cờ như trong automation.json) thoát mã 0.

### W02 Kiểm toán logic và dữ liệu
Đọc `system_audit.md` rồi xác minh bằng cách đọc đúng dòng code được nêu. Ghi `docs/mission/audit_findings.md`, mỗi phát
hiện một dòng: mã, file:dòng, loại, bằng chứng, mức độ, trạng thái. Phải trả lời đủ:
- Nhìn trước (look-ahead) và rò rỉ dữ liệu: từng dòng công cụ gắn cờ là THẬT hay BÁO NHẦM, vì sao.
- Thời gian: múi giờ, `datetime.now` không múi giờ, dữ liệu của phiên chưa đóng bị dùng như đã đóng, ngày công bố so với ngày kỳ báo cáo.
- Thiên lệch sống sót: danh sách mã lấy theo hôm nay hay theo từng ngày lịch sử.
- Giá: đã điều chỉnh cổ tức, chia tách chưa; giá tham chiếu và giá kết quả có cùng cơ sở không.
- Skill hoặc module trùng lặp, không được gọi, thiếu dữ liệu đầu vào, logic mâu thuẫn nhau, bước suy luận không được kiểm chứng, giả định chưa chứng minh.
- Vì sao 5 mã đứng đầu có điểm gần như bằng nhau.
Lỗi đúng sai rõ ràng (sai đơn vị, sai múi giờ, sai luật sàn, dùng dữ liệu chưa có tại thời điểm đó, lỗi làm gãy chu trình):
sửa ngay, mỗi lỗi một test và một commit, ghi lệnh hoàn tác. Thay đổi còn tranh luận được (cách chấm điểm, trọng số, bộ lọc,
ngưỡng): không sửa trực tiếp, đưa thành giả thuyết cho W11.
- Xong khi: audit_findings.md có đủ 6 nhóm trên, mỗi lỗi đã sửa có test qua.

### W03 Truy nguồn con số winrate 60%
- Tìm trong code, DB, báo cáo chỗ nào tính winrate. Ghi `docs/mission/baseline_60.md`: định nghĩa đang dùng (đúng hướng
  hay lệnh có lãi), số mẫu, khoảng thời gian, trong mẫu hay ngoài mẫu, đã trừ phí chưa, có lọc lại sau khi biết kết quả không.
- Nếu có dự báo cũ kèm kết quả: xuất ra CSV đúng định dạng (chỉ đọc, không sửa bảng cũ) rồi
  `forecast_eval.py score --csv ... --target 0.70 --baseline 0.60`.
- 96 dự báo đang mở: đếm theo trạng thái (có hạn, quá hạn, không có hạn). Dự báo quá hạn có giá đã lưu thì chấm trong
  file CSV xuất ra, không ghi đè bảng cũ. Dự báo không có hạn chỉ liệt kê.
- Xong khi: baseline_60.md kết luận một trong ba: TÁI LẬP ĐƯỢC (kèm khoảng tin cậy), TÁI LẬP ĐƯỢC NHƯNG KHÁC SỐ, hoặc
  KHÔNG TÁI LẬP ĐƯỢC. Con số này là baseline cho các mục sau; không tái lập được thì baseline là kết quả của W05.

### W04 Skill A: sổ dự báo không sửa được
- `python3 tools/quant/forecast_eval.py init data/platform.db`.
- Viết `engine/forecast_ledger.py`: sau mỗi lượt chấm điểm, ghi một dòng cho mỗi mã, mỗi kỳ hạn hệ thống thật sự dùng,
  cho champion và cho hai mô hình mốc `base_freq` (tần suất nền tích lũy) và `base_momentum` (theo dấu lợi nhuận kỳ trước).
  Đủ trường: thời điểm, dữ liệu tính đến lúc nào, mã, ngành, loại tín hiệu, xác suất ba lớp, khoảng giá, điểm gốc, kỳ hạn,
  ngày đến hạn theo lịch phiên, luận điểm, yếu tố chính, điều kiện vô hiệu, trạng thái thị trường, cảnh báo dữ liệu.
  `flat_band_pct` = 0,5 lần độ lệch chuẩn lợi nhuận của kỳ hạn đó, tính trên 120 phiên trước.
- Viết bộ chốt kết quả: đến hạn thì ghi giá thực tế (cùng cơ sở điều chỉnh) và thời điểm chốt. Mã nghỉ giao dịch thì ghi vô hiệu.
- Sổ chỉ nhận dự báo phát hành hôm nay từ giá mới nhất (trigger sẽ từ chối dòng ghi lùi ngày). Dự báo dựng lại từ lịch
  sử ở W05 nằm trong file CSV, không bao giờ nạp vào sổ.
- Gắn cả hai vào `runner.py` theo R5. Điền lệnh thật vào `.agents/skills/prediction-tracking/SKILL.md`.
- Xong khi: chạy `runner.py --once` sinh dòng mới trong sổ; test chứng minh sửa, xóa, chốt sớm đều bị từ chối;
  `forecast_eval.py score --db data/platform.db` chạy được.

### W05 Chạy lại lịch sử không nhìn trước, khóa tập kiểm định
- Kiểm kê giá lịch sử: số mã, số phiên, ngày đầu và cuối. Dưới 250 phiên thì tải thêm bằng đúng nguồn dự án đang dùng;
  không tải được thì làm với phần đang có và ghi rõ giới hạn.
- Viết `tools/quant/replay.py` (file mới, không sửa bộ chấm điểm): với mỗi phiên D (bỏ 120 phiên đầu làm đệm), gọi đúng
  hàm chấm điểm hiện tại của champion với dữ liệu đã cắt đến hết D, xuất CSV dự báo cho các kỳ hạn đang dùng, kèm
  `base_freq`, `base_momentum` và `base_random` (hạt giống cố định).
  Champion chỉ có điểm mà không có xác suất: `raw_score` là điểm; xác suất thô = tần suất nền tích lũy trước D, nghiêng
  theo hạng điểm trong ngày (p_up cộng 0,10 × (hạng phần trăm − 0,5), p_down trừ đúng lượng đó, kẹp trong [0,02; 0,96],
  rồi chia lại cho tổng bằng 1).
  Ghi quy ước này vào DECISIONS.md; W07 sẽ hiệu chỉnh lại.
  Danh sách mã tại D là các mã có giao dịch tại D. Chỉ có danh sách hôm nay thì ghi "chưa loại được thiên lệch sống sót".
- Kiểm tra không nhìn trước: lấy 5 phiên ngẫu nhiên (hạt giống 7); dự báo tại D khi dữ liệu bị cắt đúng đến D phải giống
  hệt khi có đủ dữ liệu. Khác nhau là có nhìn trước: sửa cho đến khi giống.
- Khóa holdout: 30% số phiên cuối. Ghi ngày ranh giới vào DECISIONS.md. Tách `data/replay/dev.csv` và
  `data/replay/holdout.csv`; bỏ khỏi dev các dự báo đến hạn sau ngày ranh giới. Từ đây đến W14 không chấm, không mở,
  không vẽ holdout.csv.
- Chấm dev: `score --csv data/replay/dev.csv --target 0.70 --baseline <số ở W03>` và thêm `--by regime`, `--by sector`,
  `--by symbol`, `--by signal`. Tách theo kỳ hạn đã có sẵn trong kết quả.
- Xong khi: kiểm tra không nhìn trước qua, có kết quả chấm dev trong evidence, holdout đã khóa.

### W06 Skill B: mổ xẻ dự báo sai
- `forecast_eval.py autopsy --csv data/replay/dev.csv --model <champion> --out reports/autopsy_dev.md`.
- Đọc 15 lần sai tự tin nhất, xếp mỗi lần vào một loại: sai dữ liệu, sai mô hình, sai giả định, sai thời điểm, sai trạng
  thái thị trường, sai quản trị rủi ro (loại cuối lấy từ lệnh mô phỏng ở W08, bổ sung sau). Mỗi dòng dẫn tới bằng chứng.
- Gắn vào chu trình: thứ Sáu chạy bản tuần, phiên cuối tháng chạy bản tháng, trên sổ dự báo thật.
- Nhóm bị công cụ gắn cờ lỗi hệ thống thành giả thuyết cho W11, không sửa thẳng.
- Xong khi: có reports/autopsy_dev.md, bảng phân loại, lịch chạy đã gắn và test qua.

### W07 Skill E: hiệu chỉnh độ tự tin
- `calibrate.py walkforward --csv data/replay/dev.csv --model <champion> --horizon H --out data/replay/dev_cal_H.csv`
  cho từng kỳ hạn, rồi `forecast_eval.py compare --csv ... --old <champion> --new <champion>+cal --horizon H`.
- MOI_TOT_HON: dùng bản hiệu chỉnh. Mỗi tuần chạy `calibrate.py fit` trên sổ thật; lúc ghi sổ dùng `apply`.
  Kết luận khác: không dùng, xác suất hiển thị bị chặn ở 60% và ghi rõ "chưa hiệu chỉnh".
- Báo cáo: Brier, log loss, đường hiệu chuẩn trước và sau.
- Xong khi: có kết quả compare cho từng kỳ hạn và quyết định tương ứng đã ghi vào DECISIONS.md.

### W08 Giao dịch mô phỏng có phí và cổng chiến lược
- Viết `tools/quant/sim_trades.py`: quy tắc cố định ghi vào DECISIONS.md TRƯỚC khi chạy (ví dụ mua 5 mã điểm cao nhất, giữ
  đúng kỳ hạn). Mặc định: vốn mô phỏng 200 triệu đồng, phí 0,15% mỗi chiều, thuế bán 0,1%, trượt giá một bước giá mỗi
  chiều, lô 100, cổ phiếu mua ngày T bán được từ chiều T+2, không mua được ở giá trần, không bán được ở giá sàn
  (`trading_rules.py`), mỗi lệnh không quá 5% khối lượng trung bình 20 phiên.
- Xuất lợi nhuận danh mục từng phiên và lợi nhuận ròng từng lệnh, rồi
  `strategy_gate.py dev_returns.csv --trials <số dòng trials.csv> --trades dev_trades.csv`.
  So với mua giữ VN-Index và danh mục chia đều mọi mã cùng giai đoạn.
- Kết luận khác DAT: mọi chỗ in khuyến nghị và tỷ trọng (Top tín hiệu, AI Radar "35-55% CP") phải in
  "CHỈ THEO DÕI: chưa chứng minh có lợi thế" và không in tỷ trọng. Điểm gốc vẫn lưu.
- Xong khi: có kết quả cổng trong evidence và chỗ in khuyến nghị đã tuân theo cổng, có test.

### W09 Skill C: trạng thái thị trường
- Xuất VN-Index (date, close) rồi `regime.py ... --out data/regimes.csv`. Ghi nhãn vào trường regime của sổ dự báo và của replay.
- Sự kiện đã lên lịch chỉ thêm khi dự án có dữ liệu lịch; không có thì ghi "chưa có dữ liệu sự kiện".
- Kiểm định: `score --by regime` trên dev. Muốn dùng nhãn để đổi hành vi (ví dụ không phát tín hiệu trong GIAM/CAO) thì
  đó là một giả thuyết cho W11.
- Xong khi: regimes.csv có, bảng hiệu suất theo trạng thái có trong evidence.

### W10 Skill D: kiểm định từng nhóm yếu tố
Mười nhóm: cơ bản, định giá, tăng trưởng, dòng tiền, kỹ thuật, tin tức, vĩ mô, ngành, thanh khoản, tâm lý thị trường.
- Kiểm kê: nhóm nào dự án thật sự có dữ liệu theo thời điểm. Nhóm không có: ghi THIẾU DỮ LIỆU, trọng số 0, không dựng số.
- Với từng yếu tố có dữ liệu: dùng replay xuất CSV với `model_version = factor_<tên>`, `raw_score` là giá trị yếu tố,
  rồi `score`. Ghi mỗi yếu tố một dòng vào trials.csv trước khi chạy.
- Trọng số theo bằng chứng: chỉ yếu tố có IC kết luận CO_XEP_HANG mới có trọng số dương, tỷ lệ với IC trung bình, tính lại
  theo thời gian chỉ từ dữ liệu trước D. Không yếu tố nào đạt thì nói thẳng là chưa có yếu tố nào được chứng minh.
- Dựng `challenger_mf_v1` từ các yếu tố đạt, chạy replay, để W11 so với champion.
- Xong khi: có bảng 10 nhóm (có dữ liệu hay không, IC, kết luận, trọng số) trong evidence.

### W11 Phiên bản, cổng thăng hạng, vòng thử nghiệm
- `models/registry.json`: mã phiên bản, ngày, phiên bản cha, nội dung thay đổi, chỉ số trước và sau, lệnh hoàn tác.
- Cổng thăng hạng. Challenger chỉ thay champion khi ĐỦ cả bốn: `compare` trên dev trả MOI_TOT_HON ở kỳ hạn chính; cổng
  chiến lược của challenger không kém champion; kiểm tra không nhìn trước qua; đã ghi registry và lệnh hoàn tác.
  Không đủ thì challenger chạy song song: chỉ ghi sổ dự báo, không ảnh hưởng những gì người dùng thấy.
- Vòng thử nghiệm: tối đa 8 giả thuyết, lấy từ W02, W06, W09, W10, mỗi lần đổi đúng một thứ. Với từng giả thuyết: ghi
  trials.csv trước, chạy replay trên dev, `compare`, giữ hoặc bỏ. Không lặp lại một giả thuyết với tham số chỉnh dần.
- Ứng viên tốt nhất (nếu có) chờ xác nhận ở W14. Chưa thăng hạng ở mục này.
- Xong khi: registry có, mỗi giả thuyết có dòng trong trials.csv kèm kết quả.

### W12 Điều phối 10 vai trò
Thu thập dữ liệu, cơ bản, kỹ thuật, vĩ mô, tin tức và tâm lý, rủi ro, danh mục, phản biện, kiểm chứng, học hỏi.
- Lập bảng: vai trò, module hoặc skill đang đảm nhận, đầu vào, đầu ra, ai kiểm. Vai trò chưa có dữ liệu: ghi rõ, không dựng agent rỗng.
- Kiểm chứng là code (`forecast_eval.py`, `strategy_gate.py`), không phải mô hình ngôn ngữ. Không thành phần nào tự xác nhận
  kết quả của chính nó.
- Phản biện: một lượt gọi riêng, nhận gói bằng chứng và kết luận đề xuất, phải trả về danh sách phản đối cụ thể. Ý kiến bất
  đồng được lưu nguyên văn cùng dự báo. Tối đa hai lượt gọi mô hình ngôn ngữ cho mỗi chu kỳ.
- Xong khi: bảng vai trò có trong docs/mission, một chu kỳ chạy thật lưu được ý kiến phản biện, test qua.

### W13 Skill F: tiến hóa tri thức có kiểm soát
- Kho chờ `knowledge_base_v4/staging/`. Tài liệu mới vào kho chờ kèm nguồn, phiên bản, ngày, hạng nguồn (chính thống, học
  thuật, ngành, báo chí, diễn đàn) theo `tools/quant/nguon_tai_lieu.csv`.
- `kb_audit.py` tìm trùng và mâu thuẫn với bản đang dùng. Tài liệu mới không tự thay bản cũ: chỉ thay khi bộ câu hỏi kiểm
  tra (`eval_runner.py`) không kém đi và mâu thuẫn đã được ghi lại lý do chọn. Lưu phiên bản, có lệnh hoàn tác.
- Nếu D2 đến D6 chưa nạp: `python3 tools/quant/install_kb.py --target knowledge_base_v4` (chỉ so cấu trúc, chưa ghi), đạt thì thêm `--apply`.
- Xong khi: quy trình chạy được trên ít nhất một tài liệu thật, có kết quả eval_runner trước và sau.

### W14 Chấm tập kiểm định một lần, báo cáo nghiệm thu
- Ghi vào DECISIONS.md: ngưỡng `--min-confidence` sẽ dùng, mô hình nào là ứng viên. Sau đó mới mở holdout.
- Chạy đúng một lần: replay holdout cho champion, ứng viên và các mốc; `score --target 0.70 --baseline <W03>`;
  `compare`; `strategy_gate.py`. Ghi "đã dùng holdout" vào trials.csv.
- Ứng viên chỉ thăng hạng khi trên holdout chênh Brier âm và kết luận không phải MOI_KEM_HON. Ngược lại giữ champion.
  Sau lần này holdout không còn dùng để chọn gì nữa; xác nhận tiếp theo là sổ dự báo thật.
- Hoàn thiện `docs/mission/ACCEPTANCE.md` (mục 8). Ghi trạng thái daemon và lệnh khởi động để người dùng tự chạy.
- Xong khi: ACCEPTANCE.md đủ 10 mục, mỗi con số dẫn tới file bằng chứng.

### W15 Vòng thử nghiệm mở rộng (chỉ khi còn hạn mức)
Thêm tối đa 8 giả thuyết theo đúng cách của W11, chỉ trên dev. Kết quả tốt chạy song song trong sổ thật, không thăng hạng
(holdout đã dùng). Cập nhật ACCEPTANCE.md.

### W16 Mở rộng kho tri thức (chỉ khi còn hạn mức)
Theo `tools/quant/ban_do_tri_thuc.json`, lấy 3 nhánh ưu tiên cao nhất còn thiếu, làm đúng quy trình W13. Chỉ dùng
nguồn có `quyen_dung` cho phép. Không ghi là đã đọc tài liệu khi chưa truy cập được.

## 7. Khi nào dừng

Chỉ hai trường hợp:
1. `python3 tools/quant/mission_check.py` thoát mã 0: báo hoàn thành và dừng.
2. Lỗi hạn mức (R12): dừng ngay.

Ngoài ra không dừng, không hỏi, không xin xác nhận. Chống lặp vô ích: cùng một lệnh hỏng ba lần với cùng một lỗi thì
không thử lần thứ tư; ghi vào DECISIONS.md, đánh dấu mục đang làm BLOCKED và sang mục sau.

## 8. Báo cáo nghiệm thu `docs/mission/ACCEPTANCE.md`

Tạo từ W00, cập nhật sau mỗi mục, để dừng ở đâu người dùng cũng có báo cáo đúng tới lúc đó. Mười tiêu đề, đúng dạng `## 1. ...`:

1. Kiểm toán hệ thống: đã kiểm gì, lỗi tìm thấy theo mức độ
2. Lỗi đã sửa và lỗi còn mở (test, commit, lệnh hoàn tác)
3. Skill mới và skill đã nâng cấp (A đến F), trạng thái từng cái
4. Sổ dự báo: số đã ghi, đang mở, đã chốt
5. Mổ xẻ dự báo sai: nguyên nhân chính, lỗi hệ thống hay ngẫu nhiên
6. Kiểm định ngoài mẫu: đúng hướng, precision, recall, F1, Brier, log loss, IC; theo mã, ngành, trạng thái, kỳ hạn, loại tín hiệu; so với mốc đơn giản
7. Giao dịch mô phỏng: winrate giao dịch so với hòa vốn, profit factor, sụt giảm lớn nhất, lợi nhuận kỳ vọng, Sharpe đã khử may mắn, so với VN-Index
8. Trước và sau: baseline so với hiện tại; phiên bản, thay đổi, lệnh hoàn tác
9. Mục tiêu 70%: ĐẠT, CHƯA CHỨNG MINH hay CHƯA ĐỦ DỮ LIỆU, kèm khoảng tin cậy, tỷ lệ phủ, và cần thêm bao nhiêu dự báo để kết luận
10. Hạn chế, dữ liệu và quyền còn thiếu, việc tiếp theo

Mục chưa có dữ liệu thì ghi đúng "chưa có dữ liệu" và vì sao. Không viết con số nào không có file bằng chứng.
