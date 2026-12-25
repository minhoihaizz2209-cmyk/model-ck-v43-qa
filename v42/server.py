"""Máy chủ V4.2. Chỉ nghe trên 127.0.0.1, chỉ đọc CSDL.

  python -m v42.server [--port 8767] [--no-open]   # có giám sát, tự mở trình duyệt khi máy chủ khỏe
"""
import argparse
import json
import logging
import os
import subprocess
import sys
import threading
import time
import webbrowser
from collections import Counter
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from v4 import app, core
from v41 import server as s41
from . import agents as ag, backtest, db, portfolio, sysinfo, worker

OUT = core.ROOT / "reports" / "v42"
VERSION = "4.2.1"
PORT = 8767
START, REQ, ERR, OWNED = time.time(), Counter(), Counter(), False
QUIET = ("/health", "/api/system", "/api/live")        # trang giám sát tự gọi liên tục; không ghi các dòng này vào log
_sched = (0.0, None)


def _json(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def last_run(con):
    r = con.execute("SELECT * FROM runs WHERE finished_at IS NOT NULL ORDER BY started_at DESC, rowid DESC LIMIT 1").fetchone()
    return dict(r) | {"note": json.loads(r["note"] or "{}")} if r else None


def good_run(con):
    """Lượt chạy đạt kiểm định gần nhất: chỉ output của lượt này mới được hiển thị (QA-11)."""
    r = con.execute("SELECT * FROM runs WHERE status='DAT' ORDER BY started_at DESC, rowid DESC LIMIT 1").fetchone()
    return dict(r) | {"note": json.loads(r["note"] or "{}")} if r else None


def warning(con, shown):
    latest = last_run(con)
    if latest and (not shown or latest["run_id"] != shown["run_id"]):
        return f"Lượt chạy agent mới nhất ({latest['finished_at'][:19]}) không đạt ({latest['status']}) nên không được hiển thị." + (" Đang xem lượt đạt gần nhất." if shown else "")
    return None


SIM = "SELECT symbol, sum(quantity) quantity, sum(quantity * buy_price) / sum(quantity) buy_price, min(buy_date) buy_date, count(*) lots FROM positions WHERE book='SIM'"
LOCKS = {f"{t}_{op}" for t in ("replay_forecast", "replay_outcome", "memory", "investment_plan", "investment_note") for op in ("update", "delete")} | {"replay_sealed_first"}


def outputs(con, run_id, symbol=None):
    q = "SELECT agent, symbol, payload FROM agent_outputs WHERE run_id=?" + (" AND symbol IN (?, '*')" if symbol else "")
    out = {}
    for r in con.execute(q, (run_id, symbol) if symbol else (run_id,)):
        out.setdefault(r["agent"], {})[r["symbol"]] = json.loads(r["payload"])
    return out


def health(con):
    h, run = s41.health(con), last_run(con)
    age = (core.now_ict().date() - core.dt.date.fromisoformat(h["latest_price_date"])).days if h["latest_price_date"] else None
    missing = sorted(LOCKS - {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='trigger'")})          # QA-12
    if missing:
        h = h | {"status": "error", "missing_locks": missing}
    return h | {"version": "4.2", "release": VERSION, "last_run": run and {k: run[k] for k in ("run_id", "asof", "status", "finished_at")}, "price_age_days": age, "realtime": False}


def overview(con):
    run = good_run(con)
    if not run:
        return {"run": None, "warning": warning(con, None)}
    o = outputs(con, run["run_id"])
    sim = {r["symbol"]: dict(r) for r in con.execute(SIM + " GROUP BY symbol")}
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
    return {"run": run, "warning": warning(con, run), "macro": o.get("macro", {}).get("*"), "portfolio": o.get("portfolio", {}).get("*"), "validation": o.get("validation", {}).get("*"), "rows": rows}


def symbol(con, q):
    s = core._symbol((q.get("s") or [""])[0])
    run = good_run(con)
    px = [tuple(r) for r in con.execute("SELECT date, close FROM (SELECT date, close FROM prices WHERE symbol=? ORDER BY date DESC LIMIT 250) ORDER BY date", (s,))]
    hist = s41._rows(con, """SELECT f.protocol, f.asof, f.due, f.sessions, f.ref, f.p_up, f.p_down, f.p_flat, f.band, f.q10, f.q50, f.q90, f.part, o.realized
        FROM replay_forecast f LEFT JOIN replay_outcome o USING (protocol, symbol, asof)
        WHERE f.model=? AND f.symbol=? AND f.protocol IN ('D1','D5','D10') AND f.asof >= (SELECT min(date) FROM (SELECT DISTINCT date FROM prices WHERE symbol=? ORDER BY date DESC LIMIT 15))
        ORDER BY f.asof DESC, f.sessions""", ag.Model.version, s, s)
    return {"symbol": s, "sector": ag.SECTOR.get(s, "Khác"), "prices": px, "outputs": {a: v.get(s) or v.get("*") for a, v in outputs(con, run["run_id"], s).items()} if run else {},
            "history": hist, "sim": s41._rows(con, SIM + " AND symbol=? GROUP BY symbol", s)}


def history(con, q):
    h = int((q.get("h") or ["5"])[0])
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
    runs = s41._rows(con, "SELECT * FROM runs ORDER BY started_at DESC, rowid DESC LIMIT 10")
    for r in runs:
        r["note"] = json.loads(r["note"] or "{}")
        r["agents"] = s41._rows(con, "SELECT agent, started_at, ms, status, outputs, error FROM agent_runs WHERE run_id=? ORDER BY started_at, rowid", r["run_id"])
    return {"runs": runs, "log_dir": "logs/agents"}


# ---------- danh mục: dữ liệu thực tế, nhận định AI, ghi chú người dùng tách riêng ----------
def ai_views(con):
    run = good_run(con)
    if not run:
        return {}, None
    o, out = outputs(con, run["run_id"]), {}
    for s, m in o.get("model", {}).items():
        h5, q, r = m["metrics"].get("h5") or {}, o.get("quant", {}).get(s, {}).get("metrics", {}), o.get("risk", {}).get(s, {}).get("metrics", {})
        out[s] = {"asof": run["asof"], "model_status": m["status"], "lean": h5.get("lean"), "p_up": h5.get("p_up"), "p_down": h5.get("p_down"), "p_flat": h5.get("p_flat"),
                  "confidence": h5.get("shown_confidence"), "due": h5.get("due"), "q10": h5.get("q10"), "q90": h5.get("q90"), "trend": q.get("trend"), "risk": r.get("level"),
                  "vol_annual": r.get("vol_annual"), "mdd_250": r.get("mdd_250"), "fundamental": o.get("fundamental", {}).get(s, {}).get("status"), "news": o.get("news", {}).get(s, {}).get("status")}
    return out, run


def portfolio_api(con):
    ai, run = ai_views(con)
    rows = portfolio.positions(con, ai)
    return {"rows": rows, "summary": portfolio.summary(rows), "ai_run": run and {k: run[k] for k in ("asof", "finished_at", "status")}, "lots": portfolio.lots(con),
            "fields": {k: [{"key": a, "label": b, "kind": c} for a, b, c in v] for k, v in portfolio.FIELDS.items()}, "note_kinds": portfolio.NOTE_KINDS, "risk": portfolio.RISK}


def position_api(con, q):
    s = core._symbol((q.get("s") or [""])[0])
    row = next((r for r in portfolio.positions(con, ai_views(con)[0]) if r["symbol"] == s), None)
    return {"symbol": s, "position": row, "lots": portfolio.lots(con, s), "notes": portfolio.notes(con, s)}


def agent_api(con, q):
    name, run = (q.get("a") or [""])[0], good_run(con)
    rows = [json.loads(r[0]) for r in con.execute("SELECT payload FROM agent_outputs WHERE run_id=? AND agent=? ORDER BY symbol", (run["run_id"], name))] if run else []
    return {"agent": name, "run": run and {k: run[k] for k in ("asof", "finished_at", "status")}, "warning": warning(con, run), "outputs": rows,
            "role": next(((c.__doc__ or "").strip().split("\n")[0] for c in ag.PIPELINE if c.name == name), "")}


def git_info():
    """Đọc nhánh và commit thẳng từ thư mục .git, không gọi tiến trình con."""
    try:
        g = core.ROOT / ".git"
        if g.is_file():
            g = Path(g.read_text(encoding="utf-8").split("gitdir:", 1)[1].strip())
        head, common = (g / "HEAD").read_text(encoding="utf-8").strip(), g
        if (g / "commondir").exists():
            common = (g / (g / "commondir").read_text(encoding="utf-8").strip()).resolve()
        if not head.startswith("ref:"):
            return {"branch": "(không ở nhánh nào)", "commit": head[:7]}
        ref = head[4:].strip()
        if (common / ref).exists():
            commit = (common / ref).read_text(encoding="utf-8").strip()
        else:
            commit = next((l.split()[0] for l in (common / "packed-refs").read_text(encoding="utf-8").splitlines() if l.endswith(" " + ref)), "")
        return {"branch": ref.removeprefix("refs/heads/"), "commit": commit[:7]}
    except (OSError, IndexError):
        return {}


def info(con):
    tables = ["prices", "bars", "market", "positions", "investment_plan", "investment_note", "replay_forecast", "replay_outcome", "runs", "agent_runs", "agent_outputs", "memory", "news", "fundamentals"]
    f = Path(con.execute("PRAGMA database_list").fetchone()[2])
    h = health(con)
    return {"release": VERSION, "git": git_info(), "python": sys.version.split()[0], "platform": sys.platform, "model": ag.Model.version, "root": str(core.ROOT), "entry_point": "START_V42.ps1",
            "database": {"file": str(f), "size": f.stat().st_size, "modified": core.dt.datetime.fromtimestamp(f.stat().st_mtime).isoformat(timespec="seconds"), "integrity": h["db_integrity"], "kind": h["data_kind"],
                         "missing_locks": h.get("missing_locks", []), "tables": [{"name": t, "rows": con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]} for t in tables]},
            "sources": s41._rows(con, "SELECT source, count(*) rows, count(DISTINCT symbol) symbols, min(date) first, max(date) last, max(fetched_at) imported FROM prices GROUP BY source")
            + s41._rows(con, "SELECT series || ' (' || source || ')' source, count(*) rows, 1 symbols, min(date) first, max(date) last, NULL imported FROM market GROUP BY series, source"),
            "registry": _json(backtest.REGISTRY), "docs": ["V42_RELEASE_REPORT.md", "docs/v4.2/ARCHITECTURE.md", "docs/v4.2/CLEANUP.md", "docs/v4.2/QA_GEMINI.md", "docs/v4.1/PROTOCOL.md"]}


# ---------- giám sát live: mọi trạng thái lấy từ tiến trình, file và CSDL thật ----------
def worker_state():
    w = worker.read_status()
    if not w:
        return {"status": "OFFLINE", "detail": "chưa từng chạy"}
    on = worker.is_online(w)
    return w | {"status": "ONLINE" if on else "OFFLINE", "heartbeat_age": round(time.time() - w["heartbeat_ts"], 1), "rss": sysinfo.rss(w["pid"]) if on else None}


def scheduler():
    """Có tác vụ nào của dự án trong Windows Task Scheduler không. Hỏi lại tối đa 5 phút một lần."""
    global _sched
    if time.time() - _sched[0] > 300:
        try:
            out = subprocess.run(["schtasks", "/Query", "/FO", "CSV", "/V"], capture_output=True, text=True, errors="replace", timeout=20).stdout
            found = sorted({line.split('","')[1] for line in out.splitlines() if any(k in line for k in ("model-ck", "v4.app", "v42.", "automation_guard")) and '","' in line})
        except (OSError, subprocess.SubprocessError, IndexError):
            found = None
        _sched = (time.time(), found)
    return _sched[1]


def tail(path, n=12):
    try:
        with open(path, "rb") as f:
            f.seek(max(0, path.stat().st_size - 6000))
            return [x for x in f.read().decode("utf-8", "replace").splitlines()[1 if path.stat().st_size > 6000 else 0:] if x[:4].isdigit()][-n:]
    except OSError:
        return []


def live(con):
    w, run = worker_state(), last_run(con)
    on, rows = w["status"] == "ONLINE", []
    last = {r["agent"]: dict(r) for r in con.execute("SELECT * FROM agent_runs WHERE run_id=?", (run["run_id"],))} if run else {}
    by = {}
    for r in (con.execute("SELECT agent, status, count(*) n, min(payload) one FROM agent_outputs WHERE run_id=? GROUP BY agent, status", (run["run_id"],)) if run else ()):
        by.setdefault(r["agent"], []).append(dict(r))
    for c in ag.PIPELINE:
        a, groups = (w.get("agents") or {}).get(c.name, {}), by.get(c.name, [])
        phase = a.get("phase", "CHO") if on else "OFFLINE"
        result = json.loads(groups[0]["one"])["summary"] if len(groups) == 1 and groups[0]["n"] == 1 else None
        rows.append({"agent": c.name, "role": (c.__doc__ or "").strip().split("\n")[0], "needs": list(c.needs) if c.needs != "*" else ["mọi agent trước"], "state": phase,
                     "task": a.get("task") if phase == "DANG_XU_LY" else None, "last": last.get(c.name), "result": result, "counts": [{"status": g["status"], "n": g["n"]} for g in groups]})
    files = sorted(p.stem for p in (core.ROOT / ".claude" / "agents").glob("*.md"))
    return {"worker": {k: w.get(k) for k in ("status", "detail", "pid", "state", "current", "reason", "started_at", "heartbeat", "heartbeat_age", "interval", "ticks", "runs", "last_run",
                                              "last_resolved", "last_error")}, "run": run, "agents": rows,
            "not_implemented": [{"name": "Agent LLM chạy nền", "detail": f"{len(files)} file định nghĩa trong .claude/agents ({', '.join(files)}) chỉ dùng khi gọi từ Claude Code; không có tiến trình nào chạy chúng."},
                                {"name": "Chấm cảm xúc tin tức", "detail": "Agent News chỉ đếm và phân loại tin đã nạp; chưa có mô hình cảm xúc được kiểm định."},
                                {"name": "Nguồn giá thời gian thực", "detail": "Chưa có nguồn được phép dùng; giá chỉ vào qua nạp dữ liệu."}]}


def system(con):
    h, w, mem, sched = health(con), worker_state(), sysinfo.memory(), scheduler()
    ppid = os.getppid()
    svc = lambda name, status, pid=None, port=None, detail="": {"name": name, "status": status, "pid": pid, "port": port, "detail": detail}
    keys = ("backend", "supervisor", "frontend", "database", "worker", "scheduler", "realtime_feed", "llm_agents", "broker")
    dbfile = Path(con.execute("PRAGMA database_list").fetchone()[2])
    n = con.execute("SELECT (SELECT count(*) FROM news), (SELECT count(*) FROM fundamentals), (SELECT max(fetched_at) FROM prices)").fetchone()
    services = [
        svc("Backend API (Python http.server)", "ONLINE", os.getpid(), con_port(), f"chạy {int(time.time() - START)} giây, {sum(REQ.values())} request, {sum(ERR.values())} lỗi 5xx"),
        svc("Giám sát backend (tự khởi động lại)", "ONLINE" if OWNED and sysinfo.alive(ppid) else "OFFLINE", ppid if OWNED else None, None, "" if OWNED else "máy chủ đang chạy không qua tiến trình giám sát"),
        svc("Frontend dashboard (HTML tĩnh do backend phục vụ)", "ONLINE" if Handler.page.exists() else "OFFLINE", os.getpid(), con_port(), f"{Handler.page.stat().st_size / 1024:.0f} KB; không có máy chủ frontend riêng"),
        svc("Database SQLite", "ONLINE" if h["db_integrity"] == "ok" else "LOI", None, None, f"{dbfile.name}, {dbfile.stat().st_size / 1e6:.0f} MB, kiểm tra toàn vẹn: {h['db_integrity']}, loại dữ liệu {h['data_kind']}"),
        svc("AI orchestration worker", w["status"], w.get("pid"), None, w.get("detail") or f"{ {'NGHI': 'đang chờ dữ liệu mới', 'DANG_CHAY': 'đang chạy chuỗi agent'}.get(w.get('state'), w.get('state')) }, nhịp gần nhất {w.get('heartbeat_age')} giây trước, {w.get('runs')} lượt chạy từ khi bật"),
        svc("Scheduler (Windows Task Scheduler)", "KHONG_RO" if sched is None else "ONLINE" if sched else "OFFLINE", None, None,
            "không truy vấn được" if sched is None else ", ".join(sched) if sched else "chưa đăng ký tác vụ nào; worker ở trên đảm nhận việc chạy định kỳ"),
        svc("Nguồn giá thời gian thực", "NOT_IMPLEMENTED", None, None, "chưa có nguồn được phép dùng"),
        svc("Agent LLM chạy nền", "NOT_IMPLEMENTED", None, None, "các agent đang chạy là code tính toán, không gọi mô hình ngôn ngữ"),
        svc("Kết nối môi giới, đặt lệnh", "NOT_IMPLEMENTED", None, None, "cố ý không có"),
    ]
    services = [s | {"key": k} for s, k in zip(services, keys)]
    f = con.execute("""SELECT model, protocol, symbol, asof, due, p_up, p_down, p_flat, sealed_at FROM replay_forecast WHERE asof=(SELECT max(asof) FROM replay_forecast)
                       ORDER BY sealed_at DESC, sessions DESC, symbol LIMIT 1""").fetchone()
    m = con.execute("SELECT started_at, ms, status, outputs, error FROM agent_runs WHERE agent='model' ORDER BY started_at DESC, rowid DESC LIMIT 1").fetchone()
    logs = sorted(f"[{name}] {line}" for name, file in (("backend", "v42_server.log"), ("giám sát", "v42_supervisor.log"), ("worker", "v42_worker.log")) for line in tail(s41.LOGS / file))
    return {"time": h["time"], "services": services,
            "host": {"cpu_pct": sysinfo.cpu(), "ram_total": mem and mem[0], "ram_used": mem and mem[0] - mem[1], "backend_rss": sysinfo.rss(os.getpid()), "worker_rss": w.get("rss")},
            "requests": {"total": sum(REQ.values()), "errors": sum(ERR.values()), "since": int(time.time() - START), "by_path": REQ.most_common(12)},
            "latest_prediction": f and dict(f), "sealed_forecasts": h["sealed_forecasts"], "outcomes": h["outcomes"],
            "data": {"latest_price_date": h["latest_price_date"], "price_age_days": h["price_age_days"], "last_import_at": n[2], "news_rows": n[0], "fundamental_rows": n[1], "realtime": False},
            "model": {"version": ag.Model.version, "kind": "thống kê: tần suất lịch sử của từng mã, không phải mạng nơ-ron", "last_inference": m and dict(m),
                      "status": "CHUA_CHAY" if not m else "LOI" if m["status"] == "LOI" else "SAN_SANG"}, "last_run": h["last_run"], "logs": [x for x in logs[-30:]]}


def con_port():
    return Handler.port


class Handler(app.Handler):
    server_version, page, port = "model-ck-v42", Path(__file__).with_name("dashboard.html"), None

    def do_GET(self):
        u = urlsplit(self.path)
        self.q = parse_qs(u.query)
        REQ[u.path] += 1
        Handler.port = self.server.server_port
        if self.headers.get("Host", "").rsplit(":", 1)[0] not in ("127.0.0.1", "localhost"):
            return self.reply(403, {"error": "host không được phép"})
        try:                                           # tham số sai là lỗi của người gọi (400), không phải lỗi máy chủ
            if u.path in ("/api/symbol", "/api/position"):
                core._symbol((self.q.get("s") or [""])[0])
            if u.path == "/api/agent" and (self.q.get("a") or [""])[0] not in {c.name for c in ag.PIPELINE}:
                raise ValueError
            if u.path == "/api/history" and int((self.q.get("h") or ["5"])[0]) not in ag.HORIZONS:
                raise ValueError
        except ValueError:
            return self.reply(400, {"error": "tham số không hợp lệ"})
        super().do_GET()

    def do_POST(self):
        """Xin worker chạy lại chuỗi agent, hoặc ghi dữ liệu do người dùng nhập (WRITES). Máy chủ không tự chạy agent và không sửa sổ dự báo."""
        REQ["POST " + self.path] += 1
        if self.headers.get("Host", "").rsplit(":", 1)[0] not in ("127.0.0.1", "localhost") or self.headers.get("X-Requested-With") != "model-ck":
            return self.reply(403, {"error": "không được phép"})          # trang web khác không gửi được header riêng này
        if self.path in WRITES:
            return self.write(WRITES[self.path])
        if self.path != "/api/run":
            return self.reply(404, {"error": "không có trang này"})
        on = worker_state()["status"] == "ONLINE"
        if on:
            db.RUN.mkdir(parents=True, exist_ok=True)
            (db.RUN / "trigger").write_text(core.now_ict().isoformat(), encoding="utf-8")
            logging.info("Dashboard yêu cầu chạy lại chuỗi agent")
        self.reply(202 if on else 409, {"queued": on, "error": None if on else "worker đang OFFLINE; chạy START_V42.ps1"})

    def write(self, action):
        """Ghi dữ liệu do người dùng nhập (kế hoạch, ghi chú, lô mô phỏng). Sai dữ liệu thì 400 kèm lý do, không ghi gì."""
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 < n <= 20_000:
                raise ValueError("nội dung trống hoặc quá lớn")
            body = json.loads(self.rfile.read(n).decode("utf-8"))
            if not isinstance(body, dict):
                raise ValueError("nội dung phải là một đối tượng JSON")
            con = core.connect(self.server.db)
            try:
                data = action(con, body)
            finally:
                con.close()
        except (ValueError, KeyError, TypeError) as e:
            return self.reply(400, {"error": str(e) or "dữ liệu không hợp lệ"})
        except Exception:
            logging.exception("Lỗi khi ghi %s", self.path)
            return self.reply(500, {"error": "lỗi máy chủ, xem log"})
        logging.info("Người dùng ghi %s cho %s", self.path, body.get("symbol"))
        self.reply(200, {"ok": True, "data": data})

    def reply(self, code, body, ctype="application/json; charset=utf-8"):
        if code >= 500:
            ERR[self.path.split("?", 1)[0]] += 1
        super().reply(code, body, ctype)

    def log_message(self, fmt, *args):
        if not self.path.startswith(QUIET):
            super().log_message(fmt, *args)

    def routes(self):
        return {"/health": health, "/api/overview": overview, "/api/symbol": lambda con: symbol(con, self.q), "/api/history": lambda con: history(con, self.q),
                "/api/backtest": backtest_api, "/api/agents": activity, "/api/memory": s41.memory, "/api/system": system, "/api/live": live,
                "/api/portfolio": portfolio_api, "/api/position": lambda con: position_api(con, self.q), "/api/agent": lambda con: agent_api(con, self.q), "/api/info": info}


WRITES = {"/api/plan": lambda con, b: portfolio.save_plan(con, b["symbol"], b["strategy"], b.get("fields")),
          "/api/note": lambda con, b: portfolio.add_note(con, b["symbol"], b["kind"], b.get("text")),
          "/api/lot": lambda con, b: portfolio.add_lot(con, b["symbol"], b["quantity"], b["buy_price"], b["buy_date"])}


def serve(port, owned=False):
    global OWNED
    OWNED = owned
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
