"""Kiểm tra giao diện V4.3 trong Chrome thật qua DevTools (chỉ thư viện chuẩn).

  py -3.13 scripts/ui_check_v43.py [--base http://127.0.0.1:8768] [--shots THU_MUC] [--workflow] [--attach]
Mở 10 mô-đun, các thẻ con, trang vị thế và trang mã; báo trang không tải được, lỗi JavaScript, lỗi tải (4xx/5xx), chữ rác (undefined, NaN, null),
tràn ngang ở 1440, 1100 và 390 px, thiếu nhãn nguồn dữ liệu.
--workflow: nạp tiền, mua, watchlist, kế hoạch, ghi chú, ngân sách, phí. CHỈ dùng với máy chủ chạy trên bản sao CSDL (--db), vì sổ không xóa được.
"""
import argparse
import json
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from ui_check import CHROME, Tab  # noqa: E402

MODULES = {"home": "TỔNG QUAN", "portfolio": "DANH MỤC ĐẦU TƯ", "market": "THỊ TRƯỜNG", "news": "TIN TỨC", "stock": "PHÂN TÍCH CỔ PHIẾU", "forecast": "AI DỰ BÁO",
           "budget": "QUẢN LÝ NGÂN SÁCH", "performance": "LỊCH SỬ HIỆU SUẤT", "control": "AI CONTROL ROOM", "settings": "CÀI ĐẶT HỆ THỐNG"}
EXTRA = ("holding/FPT", "stock/VCB")
TABBED = ("portfolio", "news", "settings")
TELEMETRY = ("CPU", "RAM", "PID", "Backend API", "worker", "Request")          # không được có trên TỔNG QUAN
PROBE = """(() => { const v = document.getElementById('view'), t = v.innerText;
  return JSON.stringify({ title: document.getElementById('title').innerText, text: t.length, tables: v.querySelectorAll('table').length, charts: v.querySelectorAll('svg').length,
    fail: (t.match(/Không tải được trang này[^\\n]*/) || [null])[0], junk: (t.match(/.{0,50}(undefined|NaN|\\[object|\\bnull\\b).{0,20}/g) || []).slice(0, 3),
    current: (document.querySelector('#nav a[aria-current=page]') || {}).innerText || null, loading: document.getElementById('state').innerText,
    overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth, stale: document.getElementById('stale').hidden ? '' : document.getElementById('stale').innerText,
    ver: document.getElementById('ver').innerText, env: document.getElementById('env').innerText, links: [...document.querySelectorAll('#nav a')].map(a => a.innerText.replace(/^\\d+\\s*/, '').trim()),
    badge: document.getElementById('pbadge').innerText, badges: v.querySelectorAll('.badge').length, tabs: [...v.querySelectorAll('[role=tab]')].map(b => b.innerText) }); })()"""


def settle(tab, hash_=None, wait=25):
    if hash_ is not None:
        tab.js(f"location.hash = {json.dumps('#' + hash_)}")
    end, d = time.time() + wait, {}
    while time.time() < end:
        time.sleep(0.4)
        d = json.loads(tab.js(PROBE))
        if not d["loading"] and d["text"] > 0 and "V4.3" in d["ver"]:
            time.sleep(0.5)
            return json.loads(tab.js(PROBE))
    return d | {"fail": d.get("fail") or "không dựng xong trong thời gian chờ"}


def size(tab, width, height=1000):
    tab.call("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=False)
    time.sleep(0.5)


def shot(tab, path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_bytes(__import__("base64").b64decode(tab.call("Page.captureScreenshot", format="png")["data"]))


def click(tab, text, scope="#view"):
    return tab.js(f"(() => {{ const b = [...document.querySelectorAll('{scope} button')].find(b => b.innerText.trim().startsWith({json.dumps(text)})); if (b) b.click(); return !!b; }})()")


def text(tab):
    return tab.js("document.getElementById('view').innerText")


def set_field(tab, label, value):
    """Điền ô nhập có nhãn bắt đầu bằng `label` và phát sự kiện như người dùng gõ."""
    return tab.js(f"""(() => {{ const l = [...document.querySelectorAll('#view label')].find(l => l.innerText.trim().startsWith({json.dumps(label)}) && !l.hidden); if (!l) return false;
      const e = l.querySelector('input, select, textarea'); e.value = {json.dumps(str(value))}; e.dispatchEvent(new Event('input', {{bubbles: true}})); e.dispatchEvent(new Event('change', {{bubbles: true}})); return true; }})()""")


SHOTS = None


def workflow(tab, base):
    bad = []
    need = lambda ok, what: bad.append(what) if not ok else None
    get = lambda p: json.load(urllib.request.urlopen(base + p, timeout=30))
    day = get("/api/book")["data"]["summary"]["price_date"]
    q = get("/api/symbol?s=VCB")["data"]["quote"]
    # 1. nạp tiền
    settle(tab, "portfolio")
    click(tab, "Sổ giao dịch"); settle(tab)
    need(set_field(tab, "Loại", "DEPOSIT") and set_field(tab, "Số tiền", 500000000) and set_field(tab, "Ngày giao dịch", day), "không điền được form nạp tiền")
    click(tab, "Ghi vào sổ mô phỏng"); time.sleep(1.5); settle(tab)
    s = get("/api/book")["data"]["summary"]
    need(s["cash"] == 500000000, f"nạp 500 triệu nhưng tiền mặt là {s['cash']}")
    need("Nạp tiền" in text(tab) and "500.000.000" in text(tab), "khoản nạp không hiện trong sổ")
    # 2. lệnh sai bị từ chối: lô lẻ, rồi giá ngoài khoảng của phiên
    set_field(tab, "Loại", "BUY"); set_field(tab, "Mã", "VCB"); set_field(tab, "Số lượng", 150); set_field(tab, "Giá khớp", q["close"]); set_field(tab, "Ngày giao dịch", day)
    click(tab, "Ghi vào sổ mô phỏng"); time.sleep(1.2)
    need("Không ghi được" in text(tab), "lô lẻ 150 cổ không bị từ chối")
    set_field(tab, "Số lượng", 200); set_field(tab, "Giá khớp", round(q["high"] * 1.2, 2))
    click(tab, "Ghi vào sổ mô phỏng"); time.sleep(1.2)
    need("Không ghi được" in text(tab), "giá cao hơn giá cao nhất phiên không bị từ chối")
    tab.events = []                                        # hai lỗi 400 ở trên là điều mong đợi
    # 3. lệnh mua hợp lệ: tiền giảm đúng giá trị + phí, NAV chỉ giảm đúng phần phí
    set_field(tab, "Giá khớp", q["close"])
    click(tab, "Ghi vào sổ mô phỏng"); time.sleep(1.5); settle(tab)
    s2, value = get("/api/book")["data"]["summary"], round(200 * q["close"] * 1000)
    fee = round(value * s["fee_rate"])
    need(s2["cash"] == 500000000 - value - fee, f"tiền sau mua {s2['cash']}, mong đợi {500000000 - value - fee}")
    need(s2["nav"] == s["nav"] - fee, f"NAV sau mua {s2['nav']}, mong đợi {s['nav'] - fee}")
    need(s2["cash_available"] == s2["cash"], "tiền khả dụng lệch sau lệnh mua")
    h = next(x for x in get("/api/book")["data"]["holdings"] if x["symbol"] == "VCB")
    need(h["pending"] == 200 and h["sellable"] == h["quantity"] - 200, f"cổ vừa mua phải chờ T+2: {h['pending']=}, {h['sellable']=}")
    # 4. watchlist
    settle(tab, "market")
    tab.js("document.querySelector('#view button.star[aria-label*=\"HPG\"]').click()"); time.sleep(1.2); settle(tab)
    need("HPG" in get("/api/market")["data"]["watchlist"], "bấm sao không thêm HPG vào watchlist")
    click(tab, "Watchlist"); settle(tab)
    need(tab.js("document.querySelectorAll('#view .wrap tbody tr').length") >= 1 and "HPG" in text(tab), "thẻ Watchlist không hiện HPG")
    click(tab, "Tất cả"); settle(tab)
    tab.js("(() => { const i = document.querySelector('#view input[type=search]'); i.value = 'FPT'; i.dispatchEvent(new Event('input')); })()"); time.sleep(1.5)
    need(tab.js("document.querySelector('#view .wrap table').tBodies[0].rows.length") == 1, "ô tìm kiếm 'FPT' không lọc còn 1 dòng")
    tab.js("(() => { const i = document.querySelector('#view input[type=search]'); i.value = ''; i.dispatchEvent(new Event('input')); })()"); time.sleep(1)
    tab.js("[...document.querySelectorAll('#view th.sort')].find(t => t.innerText.trim() === '%').click()"); time.sleep(1)
    col = tab.js("[...document.querySelector('#view .wrap table').tBodies[0].rows].map(r => r.cells[7].innerText)")
    vals = [float(c.replace("%", "").replace("+", "").replace(".", "").replace(",", ".").replace("−", "-")) for c in col]
    need(vals == sorted(vals, reverse=True), "bấm tiêu đề cột % không sắp xếp giảm dần")
    # 5. kế hoạch ngắn hạn + cảnh báo R:R + ghi chú (nội dung có thẻ HTML phải hiện nguyên văn)
    settle(tab, "holding/FPT")
    price = get("/api/position?s=FPT")["data"]["position"]["price"]
    set_field(tab, "Nhóm chiến lược", "SHORT"); time.sleep(0.3)
    set_field(tab, "Luận điểm đầu tư", "Luận điểm thử <b>x</b>"); set_field(tab, "Giá mục tiêu", round(price * 1.05, 2)); set_field(tab, "Giá cắt lỗ", round(price * 0.9, 2))
    need("thấp hơn" in text(tab), "R:R 0,5 không có cảnh báo ngay trên form")
    click(tab, "Lưu kế hoạch"); time.sleep(1.5); settle(tab)
    p = get("/api/position?s=FPT")["data"]
    need(p["position"]["strategy"] == "SHORT" and abs(p["position"]["risk_reward"] - 0.5) < 0.01, "kế hoạch không được lưu hoặc R:R sai")
    need(any("lợi nhuận/rủi ro" in a["text"] for a in p["alerts"]), "không có cảnh báo R:R < 1,5 sau khi lưu")
    need(tab.js("[...document.querySelectorAll('#view textarea')].some(t => t.value === 'Luận điểm thử <b>x</b>')"), "luận điểm đã lưu không hiện lại nguyên văn")
    tab.js("(() => { const t = [...document.querySelectorAll('#view textarea')].find(t => t.placeholder); t.value = 'Ghi chú thử <i>y</i>'; })()")
    click(tab, "Thêm ghi chú"); time.sleep(1.5); settle(tab)
    need("Ghi chú thử <i>y</i>" in text(tab), "ghi chú đã lưu không hiện lại nguyên văn")
    settle(tab, "portfolio"); click(tab, "Ngắn hạn"); settle(tab)
    need("FPT" in text(tab), "FPT không vào thẻ Ngắn hạn sau khi phân loại")
    # 6. ngân sách: ba kịch bản cạnh nhau, đủ ba nhãn loại số liệu
    settle(tab, "budget")
    set_field(tab, "Ngân sách thêm", 300000000); set_field(tab, "Lợi nhuận năm", 12)
    click(tab, "So sánh ba kịch bản"); time.sleep(4); settle(tab)
    t = text(tab)
    need(all(k.upper() in t.upper() for k in ("Thận trọng", "Cân bằng", "Tăng trưởng", "HISTORICAL", "MODEL_FORECAST", "HYPOTHETICAL_ASSUMPTION")), "trang ngân sách thiếu kịch bản hoặc nhãn loại số liệu")
    if SHOTS:
        shot(tab, Path(SHOTS) / 'budget_result.png')
    lots = tab.js("[...document.querySelectorAll('#view .g3 table')].flatMap(t => [...t.tBodies[0].rows].map(r => r.cells[3].innerText.replace(/\\./g, '')))")
    need(lots and all(int(x) % 100 == 0 for x in lots), "số cổ mục tiêu không tròn lô 100")
    # 7. phí môi giới
    settle(tab, "settings"); click(tab, "Phí và quy tắc"); settle(tab)
    tab.js("(() => { const i = document.querySelector('#view input[type=number]'); i.value = '0.2'; })()")
    click(tab, "Lưu"); time.sleep(1.5); settle(tab)
    need(abs(get("/api/settings")["data"]["fees"]["fee_rate"] - 0.002) < 1e-9, "đổi phí môi giới không được lưu")
    # 8. đổi nền
    before = tab.js("document.documentElement.getAttribute('data-theme')")
    tab.js("document.getElementById('theme').click()")
    need(tab.js("document.documentElement.getAttribute('data-theme')") != before, "nút đổi nền không đổi nền")
    tab.js("document.getElementById('theme').click()")
    return bad


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8768")
    ap.add_argument("--shots")
    ap.add_argument("--workflow", action="store_true")
    ap.add_argument("--port", type=int, default=9377)
    ap.add_argument("--attach", action="store_true", help="dùng Chrome đã chạy sẵn với --remote-debugging-port, không tự mở")
    a = ap.parse_args()
    global SHOTS
    SHOTS = a.shots
    proc = None if a.attach else subprocess.Popen([CHROME[0], "--headless", "--disable-gpu", "--no-first-run", f"--user-data-dir={tempfile.mkdtemp(prefix='modelck-ui-')}",
                                                   f"--remote-debugging-port={a.port}", "--window-size=1440,1000", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    bad, checked = 0, 0
    try:
        for _ in range(60):
            try:
                target = next(t for t in json.load(urllib.request.urlopen(f"http://127.0.0.1:{a.port}/json/list", timeout=2)) if t["type"] == "page")
                break
            except (OSError, StopIteration):
                time.sleep(0.5)
        else:
            sys.exit("Chrome không mở cổng DevTools")
        tab = Tab(target["webSocketDebuggerUrl"])
        for m in ("Runtime.enable", "Page.enable", "Log.enable"):
            tab.call(m)
        size(tab, 1440)
        tab.call("Page.navigate", url=a.base + "/")
        time.sleep(2.5)
        tab.events = []

        def report(name, d, extra=()):
            nonlocal bad, checked
            errs = tab.errors()
            problems = [x for x in [d.get("fail")] + d.get("junk", []) + errs + list(extra) if x]
            if d.get("text", 0) <= 80:
                problems.append("trang gần như rỗng")
            if d.get("links") != list(MODULES.values()):
                problems.append(f"thanh điều hướng không đúng 10 mô-đun: {d.get('links')}")
            if not d.get("badge"):
                problems.append("thiếu nhãn nguồn dữ liệu của trang")
            if "KHÔNG CÓ GIÁ THỜI GIAN THỰC" not in d.get("stale", ""):
                problems.append("thiếu băng cảnh báo dữ liệu cũ")
            checked += 1
            bad += bool(problems)
            print(f"{name:34} {'ok ' if not problems else 'BAD'} chữ {d.get('text', 0):6} bảng {d.get('tables', 0):2} biểu đồ {d.get('charts', 0)} nhãn {d.get('badges', 0):2}  [{d.get('badge', '')[:40]}]")
            for x in problems:
                print("      ->", x)

        for p, title in MODULES.items():
            d, extra = settle(tab, p), []
            if not d.get("title", "").startswith(title) or d.get("current", "").replace("\n", " ").split(" ", 1)[-1].strip() != title:
                extra.append(f"tiêu đề '{d.get('title')}' hoặc mục đang chọn '{d.get('current')}' không khớp '{title}'")
            if p == "home":
                t = text(tab)
                extra += [f"TỔNG QUAN có thông tin hệ thống: {k}" for k in TELEMETRY if k in t]
                extra += [f"TỔNG QUAN thiếu: {k}" for k in ("GIÁ TRỊ TÀI SẢN RÒNG", "TIỀN MẶT KHẢ DỤNG", "VỐN ĐANG ĐẦU TƯ", "ĐÃ THỰC HIỆN", "CHƯA THỰC HIỆN", "LỢI NHUẬN LŨY KẾ", "VN-Index", "TIN QUAN TRỌNG", "NHẬN ĐỊNH CỦA AI", "CẢNH BÁO")
                          if k.upper() not in t.upper()]
            report(p, d, extra)
            if a.shots:
                shot(tab, Path(a.shots) / f"{p}.png")
            if p in TABBED:
                for name in d["tabs"][1:]:
                    click(tab, name.split(" (")[0])
                    report(f"{p} > {name}", settle(tab))
                    if a.shots and name.startswith(("Sổ giao dịch", "Tích hợp", "Phiên bản")):
                        shot(tab, Path(a.shots) / f"{p}_{name.split(' ')[0]}.png")
                click(tab, d["tabs"][0].split(" (")[0])
        for p in EXTRA:
            report(p, settle(tab, p))
            if a.shots:
                shot(tab, Path(a.shots) / f"{p.replace('/', '_')}.png")
        # nút bấm: mọi nút trên mọi mô-đun phải bấm được hoặc ghi rõ lý do bị khóa
        dead = []
        for p in MODULES:
            settle(tab, p)
            dead += tab.js("[...document.querySelectorAll('#view button, header button')].filter(b => !b.onclick || (b.disabled && !/OFFLINE/.test(document.getElementById('view').innerText))).map(b => b.innerText)")
        print("nút không có hành động:", dead or "không có")
        bad += len(dead)
        for width in (1100, 390):
            size(tab, width, 900)
            over = []
            for p in list(MODULES) + list(EXTRA):
                d = settle(tab, p)
                if d.get("overflow", 0) > 0 or d.get("fail"):
                    over.append(f"{p}: tràn {d.get('overflow')}px {d.get('fail') or ''}")
                if a.shots and p in ("home", "portfolio", "market"):
                    shot(tab, Path(a.shots) / f"{p}_{width}.png")
            errs = tab.errors()
            print(f"chiều rộng {width}px:", "ok, không tràn ngang" if not over and not errs else over + errs)
            bad += len(over) + len(errs)
        size(tab, 1440)
        if a.shots:
            tab.js("document.getElementById('theme').click()")
            for p in ("home", "market", "stock/FPT"):
                settle(tab, p)
                shot(tab, Path(a.shots) / f"{p.replace('/', '_')}_light.png")
            tab.js("document.getElementById('theme').click()")
        if a.workflow:
            problems = workflow(tab, a.base) + tab.errors()
            bad += len(problems)
            print("luồng thao tác (nạp tiền, mua, watchlist, kế hoạch, ghi chú, ngân sách, phí, đổi nền):", "ok" if not problems else problems)
        d = json.loads(tab.js(PROBE))
        print("phiên bản trên trang:", d["ver"], "|", d["env"])
        print("băng cảnh báo:", d["stale"][:160])
    finally:
        if proc:
            proc.terminate()
    print(f"ĐÃ KIỂM {checked} TRANG/THẺ, SỐ LỖI: {bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
