import json
import re
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from v4 import app  # noqa: E402
from v41 import repair, server, store  # noqa: E402


class Http(unittest.TestCase):
    def test_routes(self):
        with tempfile.TemporaryDirectory() as d:
            store.open_db(Path(d) / "r.db", "TEST").close()
            s = app.make_server(Path(d) / "r.db", 0, server.Handler)
            threading.Thread(target=s.serve_forever, daemon=True).start()
            get = lambda p, **h: urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{s.server_port}{p}", headers=h), timeout=10)
            try:
                self.assertEqual(json.load(get("/health"))["status"], "ok")
                for p in ("/api/summary", "/api/latest", "/api/opinions", "/api/memory"):
                    json.load(get(p))
                self.assertIn("V4.1", get("/").read().decode())
                for p, h, code in (("/api/portfolio", {}, 404), ("/health", {"Host": "evil.example"}, 403)):
                    with self.assertRaises(urllib.error.HTTPError) as e:
                        get(p, **h)
                    self.assertEqual(e.exception.code, code)
                    e.exception.close()
            finally:
                s.shutdown()
                s.server_close()


class Supervisor(unittest.TestCase):
    def test_restarts_after_crash_and_after_hang(self):
        with socket.socket() as x:
            x.bind(("127.0.0.1", 0))
            port = x.getsockname()[1]
        for body in ("raise SystemExit(3)", "import time; time.sleep(60)"):            # chết ngay; và treo, không trả lời
            stop, out = threading.Event(), []
            t = threading.Thread(target=lambda: out.append(server.supervise(port, .05, stop, [sys.executable, "-c", body])))
            real, server.alive = server.alive, lambda p: False
            try:
                t.start()
                time.sleep(4)
                stop.set()
                t.join(10)
            finally:
                server.alive = real
            self.assertGreaterEqual(out[0], 2)


class RepairScreen(unittest.TestCase):
    def test_every_test_class_is_in_the_suite(self):
        have = {n for v in repair.GROUPS.values() for n in v}
        for f in Path(__file__).parent.glob("test_*.py"):
            for c in re.findall(r"^class (\w+)\((?:unittest\.TestCase|Tmp|Base)\)", f.read_text(encoding="utf-8"), re.M):
                self.assertTrue(c in ("Tmp", "Base") or {f"tests.{f.stem}", f"tests.{f.stem}.{c}"} & have, f"{f.stem}.{c} chưa có trong GROUPS")

    def test_forbidden_patches(self):
        p = lambda f, body="-a\n+b": f"--- a/{f}\n+++ b/{f}\n@@ -1 +1 @@\n{body}\n"
        self.assertIsNone(repair.screen(p("v4/core.py"))[1])
        self.assertIsNone(repair.screen(p("tests/test_v4.py", "+b"))[1])
        for f in ("data/v4.db", "cloud_original/x.py", "v41/repair.py", "docs/v4.1/PROTOCOL.md", "../x.py", "tests/test_v4.py"):
            self.assertIsNotNone(repair.screen(p(f))[1], f)
        self.assertIsNotNone(repair.screen("rỗng")[1])


if __name__ == "__main__":
    unittest.main()
