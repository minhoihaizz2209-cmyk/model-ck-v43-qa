"""Máy chủ V4.2. Chỉ nghe trên 127.0.0.1, chỉ đọc CSDL.

  python -m v42.server [--port 8767] [--no-open]   # có giám sát, tự mở trình duyệt khi máy chủ khỏe
"""
import argparse
import json
import logging
import os
import sys
import threading
import time
import webbrowser
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from v4 import app, core
from v41 import server as s41
from . import agents as ag, backtest, db

OUT = core.ROOT / "reports" / "v42"
PORT = 8767


def _json(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def last_run(con):
    r = con.execute("SELECT * FROM runs WHERE finished_at IS NOT NULL ORDER BY started_at DESC LIMIT 1").fetchone()
    return dict(r) | {"note": json.loads(r["note"] or "{}")} if r else None


def outputs(con, run_id, symbol=None):
    q = "SELECT agent, symbol, payload FROM agent_outputs WHERE run_id=?" + (" AND symbol IN (?, '*')" if symbol else "")
    out = {}
    for r in con.execute(q, (run_id, symbol) if symbol else (run_id,)):
        out.setdefault(r["agent"], {})[r["symbol"]] = json.loads(r["payload"])
    return out


def health(con):
    h, run = s41.health(con), last_run(con)
    age = (core.now_ict().date() - core.dt.date.fromisoformat(h["latest_price_date"])).days if h["latest_price_date"] else None
    return h | {"version": "4.2", "last_run": run and {k: run[k] for k in ("run_id", "asof", "status", "finished_at")}, "price_age_days": age, "realtime": False}


def overview(con):
    run = last_run(con)
    if not run:
        return {"run": None}
    o = outputs(con, run["run_id"])
    sim = {r["symbol"]: dict(r) for r in con.execute("SELECT symbol, quantity, buy_price, buy_date FROM positions WHERE book='SIM'")}
    rows = []
    for s, m in sorted(o.get("model", {}).items()):
        q, risk = o.get("quant", {}).get(s, {}), o.get("risk", {}).get(s, {})
        h5 = m["metrics"].get("h5") or {}
        rows.append({"symbol": s, "sector": ag.SECTOR.get(s, "Khác"), "close": h5.get("ref_price"), "ret_1d": q.get("metrics", {}).get("ret_1d"), "ret_5d": q.get("metrics", {}).get("ret_5d"),
                     "ret_20d": q.get("metrics", {}).get("ret_20d"), "trend": q.get("metrics", {}).get("trend"), "sim": sim.get(s),
                     "forecast": {k: {x: v.get(x) for x in ("p_up", "p_down", "p_flat", "lean", "shown_confidence", "calibrated", "due", "q10", "q50", "q90", "flat_band_pct")}
                                  for k, v in m["metrics"].items() if isinstance(v, dict)},
                     "model_status": m["status"], "risk": risk.get("metrics", {}).get("level"), "liquidity_bn": risk.get("metrics", {}).get("liquidity_bn"),
                     "fundamental": o.get("fundamental", {}).get(s, {}).get("status"), "news": o.get("news", {}).get(s, {}).get("status")})
    return {"run": run, "macro": o.get("macro", {}).get("*"), "portfolio": o.get("portfolio", {}).get("*"), "validation": o.get("validation", {}).get("*"), "rows": rows}


def symbol(con, q):
    s = core._symbol((q.get("s") or [""])[0])
    run = last_run(con)
    px = [tuple(r) for r in con.execute("SELECT date, close FROM (SELECT date, close FROM prices WHERE symbol=? ORDER BY date DESC LIMIT 250) ORDER BY date", (s,))]
    hist = s41._rows(con, """SELECT f.protocol, f.asof, f.due, f.sessions, f.ref, f.p_up, f.p_down, f.p_flat, f.band, f.q10, f.q50, f.q90, f.part, o.realized
        FROM replay_forecast f LEFT JOIN replay_outcome o USING (protocol, symbol, asof)
        WHERE f.model=? AND f.symbol=? AND f.protocol IN ('D1','D5','D10') AND f.asof >= (SELECT min(date) FROM (SELECT DISTINCT date FROM prices WHERE symbol=? ORDER BY date DESC LIMIT 15))
        ORDER BY f.asof DESC, f.sessions""", ag.Model.version, s, s)
    return {"symbol": s, "sector": ag.SECTOR.get(s, "Khác"), "prices": px, "outputs": {a: v.get(s) or v.get("*") for a, v in outputs(con, run["run_id"], s).items()} if run else {},
            "history": hist, "sim": s41._rows(con, "SELECT quantity, buy_price, buy_date FROM positions WHERE book='SIM' AND symbol=?", s)}


def history(con, q):
    h = int((q.get("h") or ["5"])[0])
    if h not in ag.HORIZONS:
        raise ValueError("kỳ hạn không hợp lệ")
    rows = s41._rows(con, """SELECT f.symbol, f.asof, f.due, f.ref, f.p_up, f.p_down, f.p_flat, f.band, f.q10, f.q50, f.q90, f.part, o.realized
        FROM replay_forecast f LEFT JOIN replay_outcome o USING (protocol, symbol, asof)
        WHERE f.model=? AND f.protocol=? AND f.asof IN (SELECT DISTINCT asof FROM replay_forecast WHERE model=? AND protocol=? ORDER BY asof DESC LIMIT 12)
        ORDER BY f.asof DESC, f.symbol""", ag.Model.version, f"D{h}", ag.Model.version, f"D{h}")
    n = con.execute("SELECT count(*), count(o.realized) FROM replay_forecast f LEFT JOIN replay_outcome o USING (protocol, symbol, asof) WHERE f.model=? AND f.protocol=?",
                    (ag.Model.version, f"D{h}")).fetchone()
    return {"horizon": h, "total": n[0], "resolved": n[1], "rows": rows}


def backtest_api(_):
    h41 = _json(core.ROOT / "reports" / "v41" / "holdout.json")
    return {"backtest": _json(OUT / "backtest.json"), "registry": _json(backtest.REGISTRY), "v41_dev_trials": (_json(core.ROOT / "reports" / "v41" / "dev.json") or {}).get("trials"),
            "v41_holdout_seconds": h41 and h41["seconds"]}


def activity(con):
    runs = s41._rows(con, "SELECT * FROM runs ORDER BY started_at DESC LIMIT 10")
    for r in runs:
        r["note"] = json.loads(r["note"] or "{}")
        r["agents"] = s41._rows(con, "SELECT agent, started_at, ms, status, outputs, error FROM agent_runs WHERE run_id=? ORDER BY started_at, rowid", r["run_id"])
    return {"runs": runs, "pipeline": [{"agent": c.name, "needs": list(c.needs) if c.needs != "*" else ["mọi agent trước"], "role": (c.__doc__ or "").strip().split("\n")[0]} for c in ag.PIPELINE],
            "log_dir": "logs/agents"}


class Handler(app.Handler):
    server_version, page = "model-ck-v42", Path(__file__).with_name("dashboard.html")

    def do_GET(self):
        u = urlsplit(self.path)
        self.q = parse_qs(u.query)
        try:                                           # tham số sai là lỗi của người gọi (400), không phải lỗi máy chủ
            if u.path == "/api/symbol":
                core._symbol((self.q.get("s") or [""])[0])
            if u.path == "/api/history" and int((self.q.get("h") or ["5"])[0]) not in ag.HORIZONS:
                raise ValueError
        except ValueError:
            return self.reply(400, {"error": "tham số không hợp lệ"})
        super().do_GET()

    def routes(self):
        return {"/health": health, "/api/overview": overview, "/api/symbol": lambda con: symbol(con, self.q), "/api/history": lambda con: history(con, self.q),
                "/api/backtest": backtest_api, "/api/agents": activity, "/api/memory": s41.memory}


def serve(port, owned=False):
    if owned:
        threading.Thread(target=lambda: (sys.stdin.buffer.read(), os._exit(0)), daemon=True).start()
    s = app.make_server(db.DB, port, Handler)
    logging.info("Máy chủ V4.2 chạy, PID %s, cổng %s", os.getpid(), port)
    print(f"Đang chạy tại http://127.0.0.1:{port}", flush=True)
    s.serve_forever()


def open_when_ready(port, opener=webbrowser.open, tries=60):
    for _ in range(tries):
        if s41.alive(port):
            return opener(f"http://127.0.0.1:{port}/")
        time.sleep(.5)
    logging.error("Máy chủ không khỏe sau %s giây, không mở trình duyệt", tries / 2)
    return False


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--no-open", action="store_true")
    ap.add_argument("--owned", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args()
    s41.log_to("v42_server.log" if a.owned else "v42_supervisor.log")
    if a.owned:
        return serve(a.port, owned=True)
    db.open_db().close()
    if s41.alive(a.port):
        if not a.no_open:
            webbrowser.open(f"http://127.0.0.1:{a.port}/")
        sys.exit(f"Cổng {a.port} đã có máy chủ đang chạy; đã mở trình duyệt tới đó." if not a.no_open else f"Cổng {a.port} đã có máy chủ đang chạy.")
    if not a.no_open:
        threading.Thread(target=open_when_ready, args=(a.port,), daemon=True).start()
    print(f"V4.2: http://127.0.0.1:{a.port}  (Ctrl+C để dừng)", flush=True)
    s41.supervise(a.port, cmd=[sys.executable, "-m", "v42.server", "--port", str(a.port), "--owned"])


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
