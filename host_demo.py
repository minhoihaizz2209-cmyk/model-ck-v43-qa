"""One command to preview MODEL-CK anywhere (local machine or a cloud workspace):

    python host_demo.py

It never needs a .env file or an API key. It always runs in PAPER_DEMO: no language model, no alerts, no Drive, no broker, no real orders.
  1. Installs the one runtime dependency (PyYAML) if it is missing.
  2. If data/research.db does not exist, restores it from demo_seed_data/ (existing data is never overwritten).
  3. Serves the demo page at /, the full V4.3 terminal at /terminal, on HOST:PORT (default 0.0.0.0:8000).
Every step is allowed to fail without stopping the server: the page then says what is unavailable and why.

Environment: PORT (default 8000), HOST (default 0.0.0.0; use 127.0.0.1 to keep it on this machine only), DEMO_DATA_DIR (default ./data).
"""
import importlib.util
import json
import logging
import os
import platform
import re
import signal
import subprocess
import sys
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("DEMO_DATA_DIR") or ROOT / "data")
RESEARCH_DB = DATA / "research.db"
PAGE = ROOT / "web" / "demo.html"
CSP = "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'"      # no frame-ancestors: cloud previews show the page inside a frame
HEADER = "model-ck-demo"                      # custom request header: another website cannot send it cross-origin
INFO = {"seed": {"restored": False, "reason": "not checked yet"}, "terminal": {"available": False, "reason": "not loaded yet"}, "demo_run": {"available": False, "reason": "not checked yet"}}
BACK_LINK = (b'<a href="/" style="position:fixed;right:10px;bottom:10px;z-index:99;padding:9px 14px;border-radius:20px;background:#1f5fd0;color:#fff;'
             b'font:600 14px system-ui,sans-serif;text-decoration:none;box-shadow:0 2px 8px rgba(0,0,0,.35)">&larr; Trang Demo</a>')


def say(text=""):
    print(text, flush=True)


def safe_environment():
    """Demo mode, whatever the machine has configured: nothing in the environment or in a .env file can reach a real service from here."""
    for k in list(os.environ):
        if k.startswith(("TELEGRAM_", "DISCORD_", "DRIVE_", "LIVE_UNLOCK_", "SSI_", "AIQ_SCHEDULE_")):
            del os.environ[k]
    os.environ.update({"AIQ_NO_DOTENV": "1", "AIQ_LLM_PROVIDER": "offline", "AIQ_MARKET_SOURCE": "none", "PYTHONUTF8": "1", "AIQ_DEMO_RESEARCH_DB": str(RESEARCH_DB)})
    os.environ.setdefault("AIQ_DEMO_DIR", str(DATA / "demo"))


def ensure_dependencies():
    if importlib.util.find_spec("yaml"):
        return {"available": True, "reason": "ok"}
    say("PyYAML chưa có, đang cài từ requirements.txt ...")
    try:
        r = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--disable-pip-version-check", "-r", str(ROOT / "requirements.txt")], capture_output=True, text=True, timeout=600)
        importlib.invalidate_caches()
        if r.returncode == 0 and importlib.util.find_spec("yaml"):
            return {"available": True, "reason": "installed PyYAML"}
        return {"available": False, "reason": "pip install -r requirements.txt thất bại: " + (r.stderr or r.stdout).strip()[-300:]}
    except Exception as e:                    # no pip, no network, read-only environment: keep serving what works without it
        return {"available": False, "reason": f"không cài được PyYAML ({type(e).__name__}: {e}); chạy: pip install -r requirements.txt"}


def restore_seed():
    spec = importlib.util.spec_from_file_location("build_demo_seed", ROOT / "scripts" / "build_demo_seed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    info = mod.restore(RESEARCH_DB)
    try:
        m = json.loads((ROOT / "demo_seed_data" / "MANIFEST.json").read_text(encoding="utf-8"))
        info |= {"seed_prices_from": m["prices_from"], "seed_prices_to": m["prices_to"], "seed_symbols": m["symbols"]}
    except (OSError, ValueError, KeyError):
        pass
    return info


def load_terminal():
    """The existing V4.3 web terminal, served read-only. Returns (handler class or None, info)."""
    if not RESEARCH_DB.exists():
        return None, {"available": False, "reason": "chưa có data/research.db và không có gói demo_seed_data/"}
    import v4.app as app
    import v43.server as terminal
    from v43 import db
    from v43.ssi import config as ssi_config
    app.CSP = CSP
    ssi_config.ENV_FILE = ROOT / ".env.ignored-in-demo"          # a local .env with real keys is never read by the demo host
    db.open_db(RESEARCH_DB).close()
    return terminal, {"available": True, "reason": "ok"}


class Runner:
    """At most one demo replay at a time, in its own process, so the web server never blocks."""

    def __init__(self):
        self.lock, self.proc = threading.Lock(), None

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def start(self):
        with self.lock:
            if self.running():
                return False
            (ROOT / "logs").mkdir(exist_ok=True)
            from workflows import demo_replay
            demo_replay.write_json(demo_replay.demo_dir() / "progress.json", {"state": "RUNNING", "step": 0, "steps": 0, "message": "Đang khởi động lượt demo"})
            log = open(ROOT / "logs" / "demo_replay.log", "ab")
            self.proc = subprocess.Popen([sys.executable, "-m", "workflows.demo_replay"], cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
            log.close()
            return True

    def stop(self):
        if self.running():
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()


RUNNER = Runner()


def status():
    from workflows import demo_replay
    o = demo_replay.overview()
    running = RUNNER.running()
    p = o.get("progress")
    if p and p.get("state") == "RUNNING" and not running:
        p["state"], p["message"] = "INTERRUPTED", "Lượt demo trước bị ngắt giữa chừng (máy chủ khởi động lại). Bấm chạy để tiếp tục."
    return o | {"running": running, "mode": "PAPER_DEMO", "live_trading_enabled": False, "env_file": "ignored" if (ROOT / ".env").exists() else "absent", "python": platform.python_version(),
                "system": platform.system(), **INFO}


def report(query):
    from workflows import demo_replay
    week, name = (query.get("week") or [""])[0], (query.get("name") or [""])[0]
    if not re.fullmatch(r"\d{4}-W\d{2}", week) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}\.md", name) or ".." in name:
        return 400, {"error": "tham số không hợp lệ"}
    f = demo_replay.demo_dir() / "vault_mirror" / "03_Weekly_Reviews" / week / name
    if not f.is_file():
        return 404, {"error": "không có báo cáo này"}
    return 200, {"week": week, "name": name, "markdown": f.read_text(encoding="utf-8")[:200_000]}


def make_handler(terminal):
    base = terminal.Handler if terminal else BaseHTTPRequestHandler
    compute = set(getattr(terminal, "COMPUTE", {})) if terminal else set()

    class DemoHandler(base):
        server_version = "model-ck-demo"

        def send(self, code, body, ctype="application/json; charset=utf-8", head=False):
            if not isinstance(body, bytes):
                body = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            for k, v in (("Content-Type", ctype), ("Content-Length", len(body)), ("Cache-Control", "no-store"), ("Content-Security-Policy", CSP), ("X-Content-Type-Options", "nosniff")):
                self.send_header(k, str(v))
            self.end_headers()
            if not head:
                self.wfile.write(body)

        def as_local(self):
            """The terminal only answers requests addressed to localhost. Behind a preview proxy the Host is the proxy's, so GETs (read-only) are relabelled."""
            if "Host" in self.headers:
                self.headers.replace_header("Host", "127.0.0.1")
            else:
                self.headers["Host"] = "127.0.0.1"

        def do_HEAD(self):
            self.send(200, b"", "text/html; charset=utf-8", head=True)

        def do_GET(self):
            u = urlsplit(self.path)
            try:
                if u.path in ("/", "/demo", "/index.html"):
                    return self.send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
                if u.path == "/healthz":
                    return self.send(200, {"ok": True, "mode": "PAPER_DEMO"})
                if u.path == "/api/demo/status":
                    return self.send(200, status())
                if u.path == "/api/demo/report":
                    return self.send(*report(parse_qs(u.query)))
                if not terminal:
                    return self.send(404, {"error": "không có trang này", "terminal": INFO["terminal"]})
                if u.path == "/terminal":
                    html = base.page.read_bytes()
                    return self.send(200, html.replace(b"</body>", BACK_LINK + b"</body>", 1), "text/html; charset=utf-8")
            except Exception:
                logging.exception("demo GET %s", u.path)
                return self.send(500, {"error": "lỗi máy chủ demo, xem terminal"})
            self.as_local()
            super().do_GET()

        def do_POST(self):
            path = urlsplit(self.path).path
            try:
                if path in ("/api/demo/run", "/api/demo/reset"):
                    if self.headers.get("X-Requested-With") != HEADER:
                        return self.send(403, {"error": "không được phép"})
                    if not INFO["demo_run"]["available"]:
                        return self.send(409, {"error": INFO["demo_run"]["reason"]})
                    if RUNNER.running():
                        return self.send(409, {"error": "Một lượt demo đang chạy, chờ nó xong đã."})
                    if path == "/api/demo/reset":
                        from workflows import demo_replay
                        return self.send(200, {"ok": True, "archived_to": demo_replay.reset()})
                    return self.send(202, {"started": RUNNER.start()})
                if not terminal:
                    return self.send(404, {"error": "không có trang này"})
            except Exception:
                logging.exception("demo POST %s", path)
                return self.send(500, {"error": "lỗi máy chủ demo, xem terminal"})
            if path in compute:               # pure calculation, writes nothing; everything that writes stays localhost-only
                self.as_local()
            super().do_POST()

        def log_message(self, fmt, *args):
            if "/api/demo/status" not in (self.path or "") and "/api/live" not in (self.path or ""):
                logging.info("%s %s", self.address_string(), fmt % args)

    return DemoHandler


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128
    allow_reuse_address = os.name != "nt"     # on Windows, True would let two processes share one port
    score_cache = (None, None)


def bind(handler, host, port):
    last = None
    for p in range(port, port + 10):          # a busy port is not a reason to stop: take the next one and say so
        try:
            s = Server((host, p), handler)
            s.db = RESEARCH_DB
            return s
        except OSError as e:
            last = e
    raise last


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    safe_environment()
    say("MODEL-CK demo host | PAPER_DEMO | không cần .env, không gọi dịch vụ ngoài, không có lệnh thật")
    terminal = None
    steps = (("seed", restore_seed), ("demo_run", ensure_dependencies), ("terminal", None))
    for key, fn in steps:
        try:
            if key == "terminal":
                terminal, INFO[key] = load_terminal()
            else:
                INFO[key] = fn()
        except Exception as e:                # whatever breaks here, the page still opens and reports it
            INFO[key] = {"available": False, "restored": False, "reason": f"{type(e).__name__}: {e}"}
            logging.error("bước %s lỗi:\n%s", key, traceback.format_exc())
    if INFO["demo_run"]["available"] and not RESEARCH_DB.exists():
        INFO["demo_run"] = {"available": False, "reason": "chưa có dữ liệu giá (data/research.db) và không có gói demo_seed_data/"}
    say(f"- Dữ liệu cũ: {'đã nạp từ demo_seed_data/' if INFO['seed'].get('restored') else INFO['seed'].get('reason')}")
    say(f"- Chạy demo mới: {'sẵn sàng' if INFO['demo_run']['available'] else 'KHÔNG sẵn sàng: ' + INFO['demo_run']['reason']}")
    say(f"- Terminal V4.3: {'sẵn sàng tại /terminal' if INFO['terminal']['available'] else 'KHÔNG sẵn sàng: ' + INFO['terminal']['reason']}")
    try:
        handler = make_handler(terminal)
    except Exception:
        logging.error("không gắn được terminal, chỉ phục vụ trang demo:\n%s", traceback.format_exc())
        INFO["terminal"] = {"available": False, "reason": "lỗi khi gắn terminal, xem log"}
        handler = make_handler(None)
    host = os.environ.get("HOST") or "0.0.0.0"
    try:
        port = int(os.environ.get("PORT") or 8000)
    except ValueError:
        port = 8000
    server = bind(handler, host, port)
    port = server.server_address[1]
    try:
        signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown, daemon=True).start())
    except (ValueError, OSError, AttributeError):
        pass
    say("=" * 64)
    say(f"PREVIEW READY  ->  http://{host}:{port}/")
    say(f"Trên chính máy này: http://127.0.0.1:{port}/     Cổng preview cần mở: {port}")
    say("Dừng: Ctrl+C")
    say("=" * 64)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        RUNNER.stop()
        server.server_close()
        say("Đã dừng máy chủ demo.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
