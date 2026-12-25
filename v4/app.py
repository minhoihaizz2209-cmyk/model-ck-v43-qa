"""Lệnh và máy chủ cục bộ của V4.

  python -m v4.app demo                                   # tạo dữ liệu GIẢ có hạt giống cố định, để kiểm thử
  python -m v4.app import-prices FILE --source "tên nguồn"   # CSV: symbol,date,close
  python -m v4.app import-positions FILE                  # CSV: book,lot_id,symbol,quantity,buy_price,buy_date
  python -m v4.app daily                                  # chốt dự báo đến hạn rồi phát hành dự báo mới
  python -m v4.app replay                                 # chạy lại lịch sử và chấm điểm
  python -m v4.app serve [--demo] [--port 8765]           # dashboard, chỉ nghe trên 127.0.0.1
"""
import argparse
import datetime as dt
import json
import logging
import random
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import core

DB = {"FACT": core.ROOT / "data" / "v4.db", "TEST": core.ROOT / "data" / "v4_test.db"}
PAGE = Path(__file__).with_name("dashboard.html")
CSP = "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"


def replay_json(kind):
    return core.ROOT / "reports" / f"replay_{kind}.json"


def demo(path, now=None):
    """Bước ngẫu nhiên không có xu hướng: một công cụ chấm đúng phải kết luận là KHÔNG có lợi thế."""
    now = now or core.now_ict()
    con = core.init(path, "TEST")
    if con.execute("SELECT count(*) FROM prices").fetchone()[0]:
        return con
    rng, off, days = random.Random(7), core.holidays(), []
    d = dt.date.fromisoformat(core.last_closed_session(now, off))
    while len(days) < 420:
        if d.weekday() < 5 and d.isoformat() not in off:
            days.append(d.isoformat())
        d -= dt.timedelta(days=1)
    rows = []
    for k in range(1, 7):
        price = 10_000.0 * k
        for day in reversed(days):
            price *= 1 + rng.gauss(0, .015)
            rows.append({"symbol": f"TEST{k}", "date": day, "close": round(price, 2)})
    core.import_prices(con, rows, "DỮ LIỆU GIẢ, hạt giống 7", now)
    core.import_positions(con, [{"book": "SIM", "lot_id": f"demo-{k}", "symbol": f"TEST{k}", "quantity": 100 * k, "buy_price": 10_000 * k,
                                 "buy_date": days[60]} for k in range(1, 5)], now)
    return con


class Handler(BaseHTTPRequestHandler):
    server_version, sys_version, page = "model-ck-v4", "", PAGE

    def routes(self):
        return {"/health": core.health, "/api/portfolio": core.portfolio, "/api/forecasts": core.forecasts, "/api/ledger-score": self.ledger_score,
                "/api/replay": self.replay}

    def do_GET(self):
        host = self.headers.get("Host", "").rsplit(":", 1)[0]
        if host not in ("127.0.0.1", "localhost"):                 # chặn trang web khác trỏ tên miền về máy này
            return self.reply(403, {"error": "host không được phép"})
        path = self.path.split("?", 1)[0]
        if path == "/":
            return self.reply(200, self.page.read_bytes(), "text/html; charset=utf-8")
        api = self.routes().get(path)
        if not api:
            return self.reply(404, {"error": "không có trang này"})
        try:
            con = core.connect(self.server.db, readonly=True)
            try:
                data = api(con)
            finally:
                con.close()
        except Exception:
            logging.exception("Lỗi khi xử lý %s", path)
            return self.reply(500, {"status": "error", "error": "lỗi máy chủ, xem logs/v4.log"})
        self.reply(503 if path == "/health" and data["status"] != "ok" else 200, data)

    def ledger_score(self, con):
        rows = [core.fe.clean(dict(r)) for r in con.execute("SELECT * FROM forecast_ledger")]
        key = (len(rows), sum(r["real"] is not None for r in rows), core.now_ict().date())
        if self.server.score_cache[0] != key:
            self.server.score_cache = (key, core.score(rows))
        return self.server.score_cache[1]

    def replay(self, con):
        path = replay_json(core.db_kind(con))
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    def reply(self, code, body, ctype="application/json; charset=utf-8"):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        for k, v in (("Content-Type", ctype), ("Content-Length", len(body)), ("Cache-Control", "no-store"), ("Content-Security-Policy", CSP),
                     ("X-Content-Type-Options", "nosniff")):
            self.send_header(k, str(v))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        logging.info("%s %s", self.address_string(), fmt % args)


class Server(ThreadingHTTPServer):
    request_queue_size = 128                                       # mặc định 5: hai tab mở cùng lúc đã bị từ chối kết nối
    allow_reuse_address = False                                    # trên Windows, True cho phép hai tiến trình cùng chiếm một cổng


def make_server(db, port, handler=Handler):
    s = Server(("127.0.0.1", port), handler)
    s.db, s.score_cache = db, (None, None)
    return s


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("demo")
    p = sub.add_parser("import-prices")
    p.add_argument("file")
    p.add_argument("--source", required=True)
    sub.add_parser("import-positions").add_argument("file")
    for name in ("daily", "replay", "serve"):
        p = sub.add_parser(name)
        p.add_argument("--demo", action="store_true", help="dùng DB dữ liệu giả")
    p.add_argument("--port", type=int, default=8765)
    a = ap.parse_args(argv)
    if a.cmd == "demo":
        con = demo(DB["TEST"])
        print(json.dumps({"daily": core.issue(con), "replay": [(g["horizon"], g["n"], g["verdict"]) for g in
                          core.replay(con, core.ROOT / "data" / "replay_TEST.csv", replay_json("TEST"))["groups"]]}, ensure_ascii=False, indent=1))
        return 0
    kind = "TEST" if getattr(a, "demo", False) else "FACT"
    con = core.init(DB[kind], kind)
    if a.cmd == "serve":
        con.close()
        (core.ROOT / "logs").mkdir(exist_ok=True)
        logging.basicConfig(filename=core.ROOT / "logs" / "v4.log", encoding="utf-8", level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
        server = make_server(DB[kind], a.port)
        logging.info("Khởi động, dữ liệu %s, cổng %s", kind, a.port)
        print(f"Đang chạy tại http://127.0.0.1:{a.port} (dữ liệu {kind}). Ctrl+C để dừng.", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        return 0
    if a.cmd == "daily":
        out = {"resolve": core.resolve(con), "issue": core.issue(con)}
    elif a.cmd == "replay":
        out = core.replay(con, core.ROOT / "data" / f"replay_{kind}.csv", replay_json(kind))
    elif a.cmd == "import-prices":
        out = core.import_prices(con, core.read_csv(a.file, ["symbol", "date", "close"]), a.source)
    else:
        out = core.import_positions(con, core.read_csv(a.file, ["book", "lot_id", "symbol", "quantity", "buy_price", "buy_date"]))
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 1 if out.get("errors") or out.get("conflicts") else 0


if __name__ == "__main__":
    sys.exit(main())
