"""Máy chủ demo V4.1, chỉ đọc, chỉ nghe trên 127.0.0.1.

  python -m v41.server --supervise [--port 8766]    # chạy kèm giám sát: hỏi /health mỗi 5 giây, treo hoặc chết thì khởi động lại
  python -m v41.server [--port 8766]                # chạy một lần, không giám sát
"""
import argparse
import json
import logging
import os
import subprocess
import sys
import threading
import time
import urllib.request
from logging.handlers import RotatingFileHandler
from pathlib import Path

from v4 import app, core
from . import store

OUT = core.ROOT / "reports" / "v41"
LOGS = core.ROOT / "logs"


def _json(name):
    p = OUT / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def _rows(con, sql, *args):
    return [dict(r) for r in con.execute(sql, args)]


def health(con):
    h = core.health(con)
    n, o = (con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("replay_forecast", "replay_outcome"))
    return {k: h[k] for k in ("status", "data_kind", "db_integrity", "price_rows", "price_symbols", "latest_price_date", "time")} | {
        "sealed_forecasts": n, "outcomes": o, "pid": os.getpid()}


def summary(_):
    log = OUT / "repairs.jsonl"
    repairs = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []
    keep = ("at", "name", "cause", "class", "files", "decision", "reason", "before", "after", "repro_before", "repro_after", "commit", "rollback")
    return {"dev": _json("dev.json"), "holdout": _json("holdout.json"), "quality": _json("data_quality.json"), "audit": _json("audit.json"),
            "repairs": [{k: r.get(k) for k in keep} for r in repairs]}


def latest(con):
    return _rows(con, """SELECT f.symbol, f.asof, f.due, f.sessions, f.ref, f.p_up, f.p_down, f.p_flat, f.band, f.q10, f.q50, f.q90, o.realized, o.worst_low, o.worst_high
        FROM replay_forecast f LEFT JOIN replay_outcome o USING (protocol, symbol, asof)
        WHERE f.model = 'v41_agents' AND f.protocol = 'CAL7' AND f.asof IN (SELECT DISTINCT asof FROM opinions) ORDER BY f.asof DESC, f.symbol""")


def opinions(con):
    return _rows(con, "SELECT symbol, asof, agent, status, score, weight, evidence, assumption, source FROM opinions ORDER BY asof DESC, symbol, rowid")


def memory(con):
    return _rows(con, """SELECT kind, key, version, content, evidence, source, created_at, confidence, status, n, clusters FROM memory m
        WHERE version = (SELECT max(version) FROM memory WHERE kind = m.kind AND key = m.key) ORDER BY kind, id""")


class Handler(app.Handler):
    server_version, page = "model-ck-v41", Path(__file__).with_name("dashboard.html")

    def routes(self):
        return {"/health": health, "/api/summary": summary, "/api/latest": latest, "/api/opinions": opinions, "/api/memory": memory}


def log_to(name):
    LOGS.mkdir(exist_ok=True)
    logging.basicConfig(handlers=[RotatingFileHandler(LOGS / name, maxBytes=2_000_000, backupCount=3, encoding="utf-8")], level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")


def serve(port, db=store.DB, owned=False):
    if owned:                                          # tiến trình giám sát chết thì ống stdin đóng, máy chủ tự thoát theo
        threading.Thread(target=lambda: (sys.stdin.buffer.read(), os._exit(0)), daemon=True).start()
    s = app.make_server(db, port, Handler)
    logging.info("Máy chủ chạy, PID %s, cổng %s", os.getpid(), port)
    print(f"Đang chạy tại http://127.0.0.1:{port}", flush=True)
    s.serve_forever()


def alive(port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as r:
            return json.load(r)["status"] == "ok"
    except (OSError, ValueError, KeyError):
        return False


def supervise(port, interval=5.0, stop=None, cmd=None):
    """Khởi động lại khi tiến trình thoát hoặc 3 lần liên tiếp không khỏe. Hỏng liên tục thì chờ lâu dần, tối đa 60 giây."""
    cmd = cmd or [sys.executable, "-m", "v41.server", "--port", str(port), "--owned"]
    stop, starts, wait = stop or threading.Event(), 0, 1.0
    while not stop.is_set():
        starts += 1
        child = subprocess.Popen(cmd, cwd=core.ROOT, stdin=subprocess.PIPE)
        logging.info("Khởi động lần %s, PID %s", starts, child.pid)
        bad, since = 0, time.time()
        while not stop.wait(interval) and child.poll() is None and bad < 3:
            bad = 0 if alive(port) else bad + 1
        if child.poll() is None:
            child.kill()
        child.wait()
        child.stdin.close()
        if stop.is_set():
            break
        wait = 1.0 if time.time() - since > 60 else min(60.0, wait * 2)
        logging.error("Máy chủ dừng (mã %s, %s lần không khỏe). Khởi động lại sau %.0f giây", child.returncode, bad, wait)
        stop.wait(wait)
    return starts


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8766)
    ap.add_argument("--supervise", action="store_true")
    ap.add_argument("--owned", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args()
    log_to("v41_supervisor.log" if a.supervise else "v41_server.log")
    if not a.supervise:
        return serve(a.port, owned=a.owned)
    store.open_db().close()
    if alive(a.port):
        sys.exit(f"Cổng {a.port} đã có máy chủ đang chạy.")
    supervise(a.port)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
