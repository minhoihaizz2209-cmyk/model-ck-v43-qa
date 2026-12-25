"""Kiểm tra giao diện bằng Chrome headless qua DevTools (chỉ thư viện chuẩn).

Mở từng trang, chờ dựng xong, rồi báo: trang không tải được, lỗi JavaScript, chữ rác (undefined, NaN, null), trang rỗng.
  py -3.13 scripts/ui_check.py [--base http://127.0.0.1:8767] [--shots THU_MUC] [--form MA] [--attach]
--form MA: lưu thử một kế hoạch và một ghi chú cho mã đó. CHỈ dùng với máy chủ chạy trên CSDL tạm, vì ghi chú không xóa được.
"""
import argparse
import base64
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

CHROME = [p for p in (os.environ.get("CHROME"), r"C:\Program Files\Google\Chrome\Application\chrome.exe", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe") if p and Path(p).exists()]
PAGES = ("market portfolio-summary system-status daily portfolio short long watchlist transactions quant fundamental macro news predictions "
         "agents activity model errors backtest data database logs settings version symbol/FPT position/FPT").split()
PROBE = """(() => { const v = document.getElementById('view'), t = v.innerText;
  return JSON.stringify({ title: document.getElementById('title').innerText, text: t.length, tables: v.querySelectorAll('table').length,
    fail: (t.match(/Không tải được trang này[^\\n]*/) || [null])[0], junk: (t.match(/.{0,50}(undefined|NaN|\\[object|\\bnull\\b).{0,20}/g) || []).slice(0, 3),
    current: (document.querySelector('#side a[aria-current=page]') || {}).innerText || null, loading: document.getElementById('state').innerText,
    overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth, banner: document.getElementById('banner').innerText,
    chips: document.querySelectorAll('#chips .chip').length, links: document.querySelectorAll('#side a').length }); })()"""


class Tab:
    """Một kết nối WebSocket tối giản tới một tab của Chrome."""

    def __init__(self, url):
        host, rest = url[5:].split("/", 1)
        name, port = host.split(":")
        self.s = socket.create_connection((name, int(port)), timeout=30)
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall(f"GET /{rest} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            buf += self.s.recv(4096)
        if b" 101 " not in buf.split(b"\r\n", 1)[0]:
            raise RuntimeError("Chrome từ chối kết nối DevTools")
        self.buf, self.n, self.events = buf.split(b"\r\n\r\n", 1)[1], 0, []

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.s.recv(65536)
            if not chunk:
                raise RuntimeError("Chrome đóng kết nối")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def _message(self):
        data = b""
        while True:
            a, b = self._read(2)
            n = b & 127
            n = struct.unpack(">H", self._read(2))[0] if n == 126 else struct.unpack(">Q", self._read(8))[0] if n == 127 else n
            data += self._read(n)
            if a & 0x80:
                return json.loads(data) if a & 15 in (0, 1) or data[:1] == b"{" else {}

    def call(self, method, **params):
        self.n += 1
        raw, mask = json.dumps({"id": self.n, "method": method, "params": params}).encode(), os.urandom(4)
        head = bytes([0x81]) + (bytes([0x80 | len(raw)]) if len(raw) < 126 else bytes([0x80 | 126]) + struct.pack(">H", len(raw)) if len(raw) < 65536 else bytes([0x80 | 127]) + struct.pack(">Q", len(raw)))
        self.s.sendall(head + mask + bytes(c ^ mask[i % 4] for i, c in enumerate(raw)))
        while True:
            m = self._message()
            if m.get("id") == self.n:
                if "error" in m:
                    raise RuntimeError(f"{method}: {m['error']}")
                return m.get("result", {})
            if m.get("method"):
                self.events.append(m)

    def js(self, code):
        r = self.call("Runtime.evaluate", expression=code, awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in r:
            raise RuntimeError(r["exceptionDetails"].get("exception", {}).get("description") or str(r["exceptionDetails"]))
        return r["result"].get("value")

    def errors(self):
        out = []
        for e in self.events:
            p = e["params"]
            if e["method"] == "Runtime.exceptionThrown":
                out.append(p["exceptionDetails"].get("exception", {}).get("description", "")[:300] or p["exceptionDetails"].get("text", ""))
            elif e["method"] == "Runtime.consoleAPICalled" and p["type"] == "error":
                out.append(" ".join(str(a.get("value", a.get("description", ""))) for a in p["args"])[:300])
            elif e["method"] == "Log.entryAdded" and p["entry"]["level"] == "error" and "favicon" not in p["entry"].get("url", ""):
                out.append(f"{p['entry']['text']} {p['entry'].get('url', '')}"[:300])
        self.events = []
        return out


def settle(tab, hash_, wait=20):
    tab.js(f"location.hash = {json.dumps('#' + hash_)}")
    end, d = time.time() + wait, {}
    while time.time() < end:
        time.sleep(0.4)
        d = json.loads(tab.js(PROBE))
        if not d["loading"] and d["text"] > 0 and d["chips"] == 4:
            time.sleep(0.5)
            return json.loads(tab.js(PROBE))
    return d | {"fail": d.get("fail") or "không dựng xong trong thời gian chờ"}


def shot(tab, path, width=1440, height=1000, dark=False):
    tab.call("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=False)
    tab.call("Emulation.setEmulatedMedia", features=[{"name": "prefers-color-scheme", "value": "dark" if dark else "light"}])
    time.sleep(0.6)
    Path(path).write_bytes(base64.b64decode(tab.call("Page.captureScreenshot", format="png")["data"]))


def form(tab, symbol):
    """Lưu một kế hoạch ngắn hạn và một ghi chú qua chính các ô nhập trên trang, rồi kiểm tra trang hiển thị lại đúng."""
    bad = []
    settle(tab, "position/" + symbol)
    tab.js("""(() => { const c = document.querySelector('.card.k-user'); const set = (e, v) => { e.value = v; e.dispatchEvent(new Event('change')); };
      set(c.querySelector('select'), 'SHORT'); const c2 = document.querySelector('.card.k-user'); const t = c2.querySelectorAll('textarea'), n = c2.querySelectorAll('input[type=number]');
      t[0].value = 'Luận điểm thử <b>x</b>'; n[0].value = '999.5'; n[1].value = '1.25'; [...c2.querySelectorAll('button')].find(b => b.innerText === 'Lưu kế hoạch').click(); })()""")
    time.sleep(1.5)
    d = settle(tab, "short")
    text = tab.js("document.getElementById('view').innerText")
    if symbol not in text or "Luận điểm thử <b>x</b>" not in text or "999,50" not in text:
        bad.append("kế hoạch đã lưu không hiện ở trang Short-term Investment")
    if tab.js("document.querySelectorAll('#view b').length") and "<b>x</b>" not in text:
        bad.append("nội dung người dùng bị dựng thành HTML")
    settle(tab, "position/" + symbol)
    tab.js("""(() => { const cards = document.querySelectorAll('.card.k-user'), c = cards[cards.length - 1]; c.querySelector('textarea').value = 'Ghi chú thử nghiệm của người dùng';
      [...c.querySelectorAll('button')].find(b => b.innerText === 'Thêm ghi chú').click(); })()""")
    time.sleep(1.5)
    settle(tab, "position/" + symbol)
    if "Ghi chú thử nghiệm của người dùng" not in tab.js("document.getElementById('view').innerText"):
        bad.append("ghi chú đã lưu không hiện lại")
    tab.js("""(() => { const c = document.querySelector('.card.k-user'); c.querySelectorAll('input[type=number]')[0].value = '-5'; [...c.querySelectorAll('button')].find(b => b.innerText === 'Lưu kế hoạch').click(); })()""")
    time.sleep(1.2)
    if "Không lưu được" not in tab.js("document.querySelector('.card.k-user').innerText"):
        bad.append("giá mục tiêu âm không bị từ chối trên trang")
    tab.events = []                                        # lỗi 400 của lần lưu sai ở trên là điều mong đợi
    return bad, d


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8767")
    ap.add_argument("--shots")
    ap.add_argument("--form")
    ap.add_argument("--port", type=int, default=9377)
    ap.add_argument("--attach", action="store_true", help="dùng Chrome đã chạy sẵn với --remote-debugging-port, không tự mở")
    a = ap.parse_args()
    if not CHROME:
        sys.exit("Không tìm thấy Chrome hoặc Edge")
    prof = tempfile.mkdtemp(prefix="modelck-ui-")
    proc = None if a.attach else subprocess.Popen([CHROME[0], "--headless", "--disable-gpu", "--no-first-run", f"--user-data-dir={prof}", f"--remote-debugging-port={a.port}", "--window-size=1440,1000", "about:blank"],
                                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    bad = 0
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
        tab.call("Page.navigate", url=a.base + "/")
        time.sleep(2)
        tab.events = []                                    # bỏ các dòng log cũ của tab trước khi bắt đầu
        for p in PAGES:
            d, errs = settle(tab, p), tab.errors()
            ok = not d.get("fail") and not d.get("junk") and not errs and d.get("text", 0) > 80 and d.get("links") == 24 and d.get("chips") == 4 and d.get("overflow", 0) <= 0
            bad += not ok
            print(f"{p:18} {'ok ' if ok else 'BAD'} chữ {d.get('text', 0):6} bảng {d.get('tables', 0):2} mục chọn: {d.get('current')}" + (f"  tràn ngang {d['overflow']}px" if d.get("overflow", 0) > 0 else ""))
            for x in [d.get("fail")] + d.get("junk", []) + errs:
                if x:
                    print("      ->", x)
            if a.shots:
                Path(a.shots).mkdir(parents=True, exist_ok=True)
                shot(tab, Path(a.shots) / f"{p.replace('/', '_')}.png")
        if a.shots:
            for p in ("market", "position/FPT"):
                settle(tab, p)
                shot(tab, Path(a.shots) / f"{p.replace('/', '_')}_dark.png", dark=True)
            settle(tab, "portfolio")
            shot(tab, Path(a.shots) / "portfolio_1100.png", width=1100, height=800)
            print("tràn ngang ở 1100px:", json.loads(tab.js(PROBE))["overflow"])
        if a.form:
            problems, _ = form(tab, a.form)
            problems += tab.errors()
            bad += len(problems)
            print("form:", "ok" if not problems else problems)
        print("banner:", json.loads(tab.js(PROBE))["banner"])
    finally:
        if proc:
            proc.terminate()
    print("SỐ LỖI:", bad)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
