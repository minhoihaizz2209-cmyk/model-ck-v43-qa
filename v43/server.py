"""Máy chủ MODEL-CK V4.3 (chỉ nghe trên 127.0.0.1).

  python -m v43.server [--port 8768] [--no-open]

Mọi phản hồi JSON có dạng {"meta": phong bì nguồn dữ liệu, "data": ...}; từng phần bên trong có thể mang "provenance" riêng
(sổ mô phỏng là SIMULATED, dự báo là PREDICTED, giá lịch sử là CACHED).
Dùng lại logic của v42 (agent, backtest, kế hoạch, giám sát); thêm sổ tiền, thị trường, tin tức, ngân sách, kiểm toán mô hình, tích hợp SSI.
"""
import argparse
import json
import logging
import sys
import threading
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from v4 import app, core
from v41 import store as st41
from v42 import agents as ag, portfolio, server as s42

from . import book, budget, db, news, provenance as pv, rules
from .ssi import config as ssi_config

PORT = 8768
LOCKS = set(s42.LOCKS) | {"ledger_update", "ledger_delete"}
UNAVAILABLE_INDICES = [{"name": n, "reason": "Không có trong dữ liệu cục bộ; cần SSI FastConnect Data"} for n in ("VN30", "HNX-Index", "UPCoM-Index")]
DISCLAIMER = "Mô hình chưa chứng minh được là hơn mốc so sánh ngoài mẫu. Đây không phải khuyến nghị mua bán."
_cache = {}


def tag(con, source, status, payload, **kw):
    """Gắn nguồn gốc cho một phần của phản hồi."""
    return {"provenance": pv.envelope(con, source, status, **kw), **payload}


def health(con):
    h = s42.health(con)
    missing = sorted(LOCKS - {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='trigger'")})
    if missing:
        h = h | {"status": "error", "missing_locks": missing}
    return h | {"version": pv.version()["version"], "release": pv.version()["label"]}


# ---------- danh mục ----------
def plans(con):
    return {r[0]: portfolio.plan(con, r[0]) for r in con.execute("SELECT DISTINCT symbol FROM positions WHERE book='SIM'")}


def enrich(h, plan, ai):
    """Thêm phần của người dùng và của AI vào một vị thế; số liệu thực tế của vị thế không bị đổi."""
    f = (plan or {}).get("fields", {})
    rr = rules.risk_reward(h["price"], f.get("target_price"), f.get("stop_loss")) if plan and plan["strategy"] == "SHORT" else None
    return h | {"strategy": plan and plan["strategy"], "plan": plan, "risk_reward": rr, "ai": ai}


def alerts(con, b, rows):
    """Cảnh báo tính trực tiếp từ sổ, kế hoạch của người dùng và output của agent. Không có cảnh báo nào do mô hình ngôn ngữ viết."""
    out, s = [], b["summary"]
    add = lambda level, kind, text, symbol=None: out.append({"level": level, "kind": kind, "symbol": symbol, "text": text})
    _, stale, reason = pv.price_asof(con)
    if stale:
        add("HIGH", "data", reason + ". Mọi giá trị danh mục đang tính theo giá cũ.")
    for h in rows:
        f, sym = (h["plan"] or {}).get("fields", {}), h["symbol"]
        if h["price"] is None:
            add("HIGH", "data", "Thiếu giá: không tính được giá trị vị thế.", sym)
            continue
        if f.get("stop_loss") and h["price"] <= f["stop_loss"]:
            add("HIGH", "stop", f"Giá {h['price']:.2f} đã chạm giá cắt lỗ {f['stop_loss']:.2f} trong kế hoạch của bạn.", sym)
        if f.get("target_price") and h["price"] >= f["target_price"]:
            add("MEDIUM", "target", f"Giá {h['price']:.2f} đã đạt giá mục tiêu {f['target_price']:.2f}.", sym)
        if h["strategy"] == "SHORT" and not f.get("stop_loss"):
            add("MEDIUM", "plan", "Vị thế ngắn hạn chưa có giá cắt lỗ.", sym)
        if h["risk_reward"] is not None and h["risk_reward"] < rules.MIN_RR:
            add("MEDIUM", "plan", f"Tỷ lệ lợi nhuận/rủi ro {h['risk_reward']:.2f} thấp hơn {rules.MIN_RR}.", sym)
        if h["weight"] and h["weight"] > 0.20:
            add("MEDIUM", "concentration", f"Chiếm {h['weight']:.0%} giá trị tài sản ròng.", sym)
        if h["color"] in ("CEILING", "FLOOR"):
            add("MEDIUM", "price", "Đóng cửa ở mức " + ("trần" if h["color"] == "CEILING" else "sàn") + " (ước tính).", sym)
        if (h["ai"] or {}).get("risk") == "CAO":
            add("MEDIUM", "risk", "Agent Risk xếp mức rủi ro Cao (biến động và sụt giảm lịch sử).", sym)
        if h["strategy"] is None:
            add("INFO", "plan", "Chưa phân loại ngắn hạn hay dài hạn.", sym)
    if s["nav"] and s["cash"] / s["nav"] < 0.05:
        add("INFO", "cash", f"Tiền mặt chỉ chiếm {s['cash'] / s['nav']:.0%} tài sản ròng." if s["cash"] else "Sổ mô phỏng chưa có tiền mặt: chưa ghi khoản nạp tiền nào.")
    if s["cash_pending"]:
        add("INFO", "cash", f"{s['cash_pending']:,} đ tiền bán đang chờ về (T+2).".replace(",", "."))
    order = {"HIGH": 0, "MEDIUM": 1, "INFO": 2}
    return sorted(out, key=lambda a: (order[a["level"]], a["symbol"] or ""))


def holdings(con):
    b, p, (ai, run) = book.summary(con), plans(con), s42.ai_views(con)
    rows = [enrich(h, p.get(h["symbol"]), ai.get(h["symbol"])) for h in b["holdings"]]
    total = lambda rs, k: sum(r[k] or 0 for r in rs)
    groups = [{"name": name, "positions": len(rs), "cost": total(rs, "cost"), "value": total(rs, "value"), "unrealized": total(rs, "unrealized"),
               "weight": total(rs, "value") / b["summary"]["nav"] if b["summary"]["nav"] else None}
              for name in ("SHORT", "LONG", None) for rs in [[r for r in rows if r["strategy"] == name]] if rs]
    return b | {"holdings": rows, "by_strategy": groups, "alerts": alerts(con, b, rows), "ai_run": run and {k: run[k] for k in ("asof", "finished_at", "status")}}


def book_api(con):
    d = holdings(con)
    return tag(con, "LOCAL_DB", "SIMULATED", d | {"fields": {k: [{"key": a, "label": b_, "kind": c} for a, b_, c in v] for k, v in portfolio.FIELDS.items()},
                                                    "note_kinds": portfolio.NOTE_KINDS, "risk_levels": portfolio.RISK, "rules": {"lot": rules.LOT, "settle": rules.SETTLE_SESSIONS, "min_rr": rules.MIN_RR},
                                                    "watchlist": book.watchlist(con), "symbols": [r[0] for r in con.execute("SELECT DISTINCT symbol FROM prices ORDER BY symbol")]})


def position_api(con, q):
    s = core._symbol((q.get("s") or [""])[0])
    d = holdings(con)
    row, run = next((r for r in d["holdings"] if r["symbol"] == s), None), s42.good_run(con)
    review = {a: v.get(s) for a, v in s42.outputs(con, run["run_id"], s).items() if a in ("quant", "fundamental", "news", "risk", "model") and v.get(s)} if run else {}
    return tag(con, "LOCAL_DB", "SIMULATED", {"symbol": s, "position": row, "notes": portfolio.notes(con, s), "alerts": [a for a in d["alerts"] if a["symbol"] == s],
                                               "lots": [l for l in d["opening_lots"] if l["symbol"] == s], "trades": [e for e in d["ledger"] if e.get("symbol") == s],
                                               "closed": [c for c in d["closed"] if c["symbol"] == s], "summary": d["summary"],
                                               "ai_review": tag(con, "MODEL_ENGINE", "PREDICTED", {"outputs": review, "disclaimer": DISCLAIMER})})


# ---------- thị trường ----------
def board(con):
    """Bảng giá phiên gần nhất của mọi mã: tham chiếu, trần/sàn ước tính, mã màu 5 mức, khối lượng, giá trị."""
    days = [r[0] for r in con.execute("SELECT DISTINCT date FROM prices ORDER BY date DESC LIMIT 21")][::-1]
    if len(days) < 2:
        return [], None
    px = {}
    for r in con.execute("SELECT p.symbol, p.date, p.close, b.high, b.low, b.volume FROM prices p LEFT JOIN bars b ON b.symbol=p.symbol AND b.date=p.date WHERE p.date>=?", (days[0],)):
        px.setdefault(r["symbol"], {})[r["date"]] = r
    held, watched, rows = {h["symbol"] for h in book.summary(con)["holdings"]}, set(book.watchlist(con)), []
    for sym, d in sorted(px.items()):
        mine = [x for x in days if x in d]
        if len(mine) < 2 or mine[-1] != days[-1]:
            continue
        last, ref, ex = d[mine[-1]], d[mine[-2]]["close"], rules.exchange(sym)
        back = lambda n: last["close"] / d[mine[-1 - n]]["close"] - 1 if len(mine) > n else None
        lo, hi = rules.limits(last["close"], ex)
        rows.append({"symbol": sym, "exchange": ex, "sector": st41.SECTOR.get(sym, "Khác"), "close": last["close"], "ref": ref, "change": last["close"] - ref, "pct": last["close"] / ref - 1,
                     "color": rules.color(last["close"], ref, ex), "high": last["high"], "low": last["low"], "volume": last["volume"],
                     "value": round(last["close"] * last["volume"] * 1000) if last["volume"] is not None else None, "ret_5d": back(5), "ret_20d": back(20),
                     "next_floor": lo, "next_ceiling": hi, "held": sym in held, "watched": sym in watched})
    return rows, days[-1]


def index(con, day, n=250):
    rows = [tuple(r) for r in con.execute("SELECT date, close FROM (SELECT date, close FROM market WHERE series='VNINDEX' AND date<=? ORDER BY date DESC LIMIT ?) ORDER BY date", (day, n))]
    if len(rows) < 21:
        return None
    c = [r[1] for r in rows]
    return {"name": "VN-Index", "date": rows[-1][0], "close": c[-1], "change": c[-1] - c[-2], "pct": c[-1] / c[-2] - 1, "ret_5d": c[-1] / c[-6] - 1, "ret_20d": c[-1] / c[-21] - 1,
            "color": "UP" if c[-1] > c[-2] else "DOWN" if c[-1] < c[-2] else "REF", "series": rows}


def market_api(con):
    rows, day = board(con)
    mean = lambda xs: sum(xs) / len(xs) if xs else None
    sectors = [{"name": g, "symbols": len(rs), "pct": mean([r["pct"] for r in rs]), "ret_5d": mean([r["ret_5d"] for r in rs if r["ret_5d"] is not None]),
                "ret_20d": mean([r["ret_20d"] for r in rs if r["ret_20d"] is not None]), "value": sum(r["value"] or 0 for r in rs)}
               for g in sorted({r["sector"] for r in rows}) for rs in [[r for r in rows if r["sector"] == g]]]
    count = lambda c: sum(r["color"] == c for r in rows)
    return {"date": day, "index": index(con, day) if day else None, "unavailable_indices": UNAVAILABLE_INDICES, "rows": rows, "sectors": sorted(sectors, key=lambda s: -(s["pct"] or 0)),
            "breadth": {c: count(c) for c in rules.COLORS} | {"total": len(rows), "value": sum(r["value"] or 0 for r in rows)},
            "watchlist": book.watchlist(con), "universe_note": "Phạm vi: 30 mã VN30 (đều niêm yết HOSE). Trần/sàn là ước tính từ giá đã điều chỉnh.",
            "not_available": ["Giao dịch khối ngoại", "Sổ lệnh và khớp lệnh trong phiên", "Chỉ số VN30, HNX, UPCoM"], "bands": rules.BAND}


def stock_api(con, q):
    d = s42.symbol(con, q)
    s = d["symbol"]
    bars = [tuple(r) for r in con.execute("""SELECT date, high, low, close, volume FROM (SELECT p.date, b.high, b.low, p.close, b.volume FROM prices p LEFT JOIN bars b ON b.symbol=p.symbol AND b.date=p.date
                                             WHERE p.symbol=? ORDER BY p.date DESC LIMIT 750) ORDER BY date""", (s,))]
    ex, row = rules.exchange(s), next((r for r in board(con)[0] if r["symbol"] == s), None)
    held = next((h for h in holdings(con)["holdings"] if h["symbol"] == s), None)
    fund = s42.s41._rows(con, "SELECT metric, value, period, published_at, source FROM fundamentals WHERE symbol=? ORDER BY published_at DESC LIMIT 40", s)
    items = [n for n in news.ranked(con, {s}, ()) if s in n["symbols"]][:15]
    return {"symbol": s, "exchange": ex, "band": rules.BAND[ex], "sector": d["sector"], "quote": row, "bars": bars, "ohlc_available": False,
            "chart_note": "Dữ liệu không có giá mở cửa nên vẽ thanh cao-thấp-đóng cửa, không vẽ nến. Giá đã điều chỉnh.",
            "profile": {"name": None, "reason": "Hồ sơ doanh nghiệp: chưa có dữ liệu (cần SSI FastConnect Data hoặc nạp tay)"},
            "fundamentals": fund, "position": held and tag(con, "LOCAL_DB", "SIMULATED", {"holding": held}), "news": items,
            "ai": tag(con, "MODEL_ENGINE", "PREDICTED", {"outputs": d["outputs"], "history": d["history"], "disclaimer": DISCLAIMER})}


# ---------- AI ----------
def backtest(con):
    """Báo cáo backtest trên đĩa thuộc về CSDL nghiên cứu thật; CSDL thử nghiệm không được mượn số đó (G43-13)."""
    return s42.backtest_api(None) if core.db_kind(con) == "RESEARCH" else {"backtest": None, "registry": None}


def verdicts(con):
    bt = backtest(con).get("backtest") or {}
    out = {}
    for h, parts in (bt.get("horizons") or {}).items():
        sc = parts["test"]["score"]
        out[h] = {"verdict": sc["verdict"], "accuracy": sc["direction"]["accuracy_ci"], "always_up": sc["direction"]["always_up"], "n": sc["direction"]["n"], "n_dates": sc["n_dates"]}
    return out


def forecasts_api(con):
    o = s42.overview(con)
    run = o.get("run")
    return {"model_version": ag.Model.version, "run": run and {k: run[k] for k in ("asof", "finished_at", "status")}, "warning": o.get("warning"), "verdicts": verdicts(con),
            "rows": [{k: r[k] for k in ("symbol", "sector", "close", "forecast", "model_status", "risk", "trend")} for r in o.get("rows", [])],
            "rationale": "Xác suất là tần suất lịch sử của chính mã đó trong các trạng thái thị trường tương tự; độ tự tin hiển thị bị chặn ở 60% vì chưa được hiệu chỉnh.",
            "invalidation": "Dự báo hết hiệu lực khi đến hạn hoặc khi giá ra ngoài khoảng 80% (q10 đến q90).", "disclaimer": DISCLAIMER}


def performance_api(con):
    """Kiểm toán mô hình: tách hẳn trong mẫu, ngoài mẫu, tiến về phía trước, giao dịch mô phỏng và giao dịch thật."""
    m = ag.Model.version
    counts = {(r[0], r[1]): (r[2], r[3]) for r in con.execute("""SELECT f.protocol, f.part, count(*), count(o.realized) FROM replay_forecast f LEFT JOIN replay_outcome o USING (protocol, symbol, asof)
                                                                 WHERE f.model=? GROUP BY 1, 2""", (m,))}
    key = (con.execute("PRAGMA database_list").fetchone()[2], tuple(sorted(counts.items())))      # G43-15: khóa đệm gồm cả file CSDL
    if _cache.get("perf_key") != key:
        _cache["perf_key"], _cache["by_symbol"] = key, s42.s41._rows(con, """
            SELECT f.symbol, f.sessions, count(*) n_all, sum(f.p_up <> f.p_down AND o.realized <> f.ref) n,
                   sum(f.p_up <> f.p_down AND o.realized <> f.ref AND (f.p_up > f.p_down) = (o.realized > f.ref)) hits, avg(abs(o.realized - f.q50) / f.ref) mae,
                   avg((o.realized - f.q50) * (o.realized - f.q50) / (f.ref * f.ref)) mse, avg(o.realized BETWEEN f.q10 AND f.q90) coverage
            FROM replay_forecast f JOIN replay_outcome o USING (protocol, symbol, asof)
            WHERE f.model=? AND f.part='test' AND f.protocol IN ('D1', 'D5', 'D10') GROUP BY 1, 2 ORDER BY 1, 2""", m)      # sai số và độ phủ tính trên MỌI dự báo; chỉ tỷ lệ đúng hướng mới bỏ các ca hòa
    bt = backtest(con)
    b = book.summary(con)
    part = lambda names: {f"T+{p[1:]}": {"sealed": sum(counts.get((p, n), (0, 0))[0] for n in names), "resolved": sum(counts.get((p, n), (0, 0))[1] for n in names)} for p in ("D1", "D5", "D10")}
    live = part(["open"])
    return {"model_version": m, "version": pv.version(), "registry": bt.get("registry"), "backtest": bt.get("backtest"), "by_symbol": _cache["by_symbol"],
            "segments": [
                {"key": "IN_SAMPLE", "label": "Backtest trong mẫu (huấn luyện và kiểm định)", "counts": part(["train", "val"]), "note": "Không dùng để kết luận về hiệu quả."},
                {"key": "BACKTEST_OOS", "label": "Backtest ngoài mẫu", "counts": part(["test"]), "note": "Số liệu chính của trang này. Dự báo đã khóa trước khi ghi kết quả."},
                {"key": "LIVE_FORWARD", "label": "Dự báo tiến (khóa từ khi hệ thống chạy)", "counts": live,
                 "note": f"n = {sum(v['resolved'] for v in live.values())} dự báo đã có kết quả: chưa đủ để nói gì. Cần giá mới thì các dự báo này mới được chấm."},
                {"key": "PAPER", "label": "Giao dịch mô phỏng của bạn", "counts": {"lệnh đã đóng": {"sealed": len(b["closed"]), "resolved": len(b["closed"])}},
                 "note": "Là kết quả các lệnh bạn tự ghi, không phải hiệu quả của mô hình."},
                {"key": "LIVE_EXECUTED", "label": "Giao dịch thật", "counts": {}, "note": "n = 0. Hệ thống không kết nối tài khoản và không đặt lệnh."}],
            "data_freshness": pv.price_asof(con)[2], "disclaimer": DISCLAIMER}


# ---------- tin tức, trang đầu ----------
def news_api(con):
    held = {h["symbol"] for h in book.summary(con)["holdings"]}
    v = news.views(con, held, book.watchlist(con))
    latest = v["latest_published"]
    prov = pv.envelope(con, "LOCAL_DB", "CACHED", as_of=(latest + "+07:00") if latest else None, stale=not latest or latest[:10] < core.now_ict().date().isoformat(),
                       reason="Chưa có tin nào được nạp" if not latest else f"Tin mới nhất đăng lúc {latest}")
    if not latest:
        prov["as_of_timestamp"] = None                      # G43-18: chưa có tin thì không mượn ngày của giá cổ phiếu
    return v | {"held": sorted(held), "how_to": "py -3.13 -m v43.news load FILE.csv   hoặc khai nguồn RSS trong config/news_feeds.json rồi chạy  py -3.13 -m v43.news fetch",
                "provenance": prov}


def home_api(con):
    d, m, f = holdings(con), market_api(con), forecasts_api(con)
    focus = {h["symbol"] for h in d["holdings"]} | set(m["watchlist"])
    insights = []
    for r in f["rows"]:
        h5 = r["forecast"].get("h5") or {}
        if r["symbol"] in focus and h5.get("lean") in ("TANG", "GIAM"):
            insights.append({"symbol": r["symbol"], "held": r["symbol"] in {h["symbol"] for h in d["holdings"]}, "lean": h5["lean"], "p_up": h5.get("p_up"), "p_down": h5.get("p_down"),
                             "confidence": h5.get("shown_confidence"), "horizon": "T+5", "due": h5.get("due"), "q10": h5.get("q10"), "q90": h5.get("q90"), "risk": r["risk"]})
    insights.sort(key=lambda x: -(x["confidence"] or 0))
    movers = sorted(m["rows"], key=lambda r: -r["pct"])
    brief = lambda r: {k: r[k] for k in ("symbol", "close", "pct", "color", "held", "watched")}
    n = news_api(con)
    return {"book": tag(con, "LOCAL_DB", "SIMULATED", {"summary": d["summary"], "by_strategy": d["by_strategy"], "by_sector": d["by_sector"], "curve": d["curve"],
                                                         "top": sorted(d["holdings"], key=lambda h: -(h["weight"] or 0))[:6]}),
            "market": tag(con, "LOCAL_DB", "CACHED", {"date": m["date"], "index": m["index"] and {k: v for k, v in m["index"].items() if k != "series"}, "unavailable_indices": UNAVAILABLE_INDICES,
                                                       "breadth": m["breadth"], "gainers": [brief(r) for r in movers[:5]], "losers": [brief(r) for r in movers[::-1][:5]]}),
            "news": {"provenance": n["provenance"], "items": (n["today"] or n["recent"])[:6], "total_rows": n["total_rows"], "how_to": n["how_to"]},
            "insights": tag(con, "MODEL_ENGINE", "PREDICTED", {"items": insights[:6], "model_version": f["model_version"], "verdict": f["verdicts"].get("5"), "disclaimer": DISCLAIMER,
                                                                "run": f["run"], "scope": "Chỉ các mã đang nắm giữ và trong watchlist"}),
            "alerts": d["alerts"], "version": pv.version()}


# ---------- điều khiển và cài đặt ----------
def settings_api(con):
    info, system = s42.info(con), s42.system(con)
    system["logs"] = sorted((f"[{name}] {line}" for name, file in (("backend", "v43_server.log"), ("worker", "v42_worker.log")) for line in s42.tail(core.ROOT / "logs" / file)),
                            key=lambda x: x.split("] ", 1)[1])      # xếp theo giờ ghi, không theo tên tiến trình
    have = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    database = info["database"] | {"missing_locks": sorted(LOCKS - have),      # G43-14: tính cả khóa của sổ V4.3 và liệt kê bảng V4.3
                                   "tables": info["database"]["tables"] + [{"name": t, "rows": con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]} for t in ("ledger", "watchlist", "settings")]}
    return {"system": system, "database": database, "data_provenance": pv.envelope(con, "LOCAL_DB", "CACHED"), "sources": info["sources"], "integrations": ssi_config.status(), "version": pv.version(),
            "fees": {"fee_rate": book.fee_rate(con), "default_fee_rate": rules.DEFAULT_FEE, "sell_tax": rules.SELL_TAX, "lot": rules.LOT, "settle_sessions": rules.SETTLE_SESSIONS, "bands": rules.BAND},
            "runtime": {"python": info["python"], "root": info["root"], "entry_point": "START_V43.ps1", "port": Handler.port}}


def budget_api(con, body):
    return {"meta": pv.envelope(con, "LOCAL_DB", "SIMULATED"), "data": budget.plan(con, body, {s: p["strategy"] for s, p in plans(con).items() if p})}


WRITES = {
    "/api/plan": lambda con, b: portfolio.save_plan(con, b["symbol"], b["strategy"], b.get("fields")),
    "/api/note": lambda con, b: portfolio.add_note(con, b["symbol"], b["kind"], b.get("text")),
    "/api/ledger": lambda con, b: book.cash(con, b["kind"], b["amount"], b["date"], b.get("note")) if b.get("kind") in ("DEPOSIT", "WITHDRAW")
    else book.trade(con, b.get("kind"), b["symbol"], b["quantity"], b["price"], b["date"], b.get("note")),
    "/api/watchlist": lambda con, b: book.watch(con, b["symbol"], bool(b.get("on", True))),
    "/api/settings": lambda con, b: {"fee_rate": book.set_fee_rate(con, float(b["fee_rate_pct"]) / 100)},
}
COMPUTE = {"/api/budget": budget_api}                         # tính toán, không ghi CSDL
SYMBOL_PATHS = ("/api/symbol", "/api/position")


from workflows import api as v5  # noqa: E402  (V5 orchestrator status and knowledge search, read-only)


class Handler(s42.Handler):
    server_version, page, port = "model-ck-v43", Path(__file__).with_name("terminal.html"), None

    def routes(self):
        w = lambda source, status, fn, **kw: (lambda con: {"meta": pv.envelope(con, source, status, **kw), "data": fn(con)})
        q = lambda fn: (lambda con: fn(con, self.q))
        v = pv.version()
        return {"/health": lambda con: health(con) | {"meta": pv.envelope(con)},
                "/api/system/version": w("LOCAL_DB", "CACHED", lambda con: v, as_of=v["updated_at"], stale=False),
                "/api/home": w("LOCAL_DB", "CACHED", home_api), "/api/book": w("LOCAL_DB", "SIMULATED", book_api), "/api/position": w("LOCAL_DB", "SIMULATED", q(position_api)),
                "/api/market": w("LOCAL_DB", "CACHED", market_api), "/api/symbol": w("LOCAL_DB", "CACHED", q(stock_api)), "/api/news": w("LOCAL_DB", "CACHED", news_api),
                "/api/forecasts": w("MODEL_ENGINE", "PREDICTED", forecasts_api), "/api/history": w("MODEL_ENGINE", "PREDICTED", q(s42.history)),
                "/api/performance": w("MODEL_ENGINE", "SIMULATED", performance_api), "/api/memory": w("LOCAL_DB", "CACHED", s42.s41.memory),
                "/api/live": w("LOCAL_DB", "LIVE", s42.live, as_of=pv.stamp(), stale=False), "/api/agents": w("LOCAL_DB", "CACHED", s42.activity),
                "/api/v5/status": w("LOCAL_DB", "LIVE", v5.status, as_of=pv.stamp(), stale=False), "/api/v5/knowledge": w("LOCAL_DB", "CACHED", q(v5.knowledge)),
                "/api/agent": w("MODEL_ENGINE", "PREDICTED", q(s42.agent_api)), "/api/settings": w("LOCAL_DB", "LIVE", settings_api, as_of=pv.stamp(), stale=False)}

    def do_POST(self):
        s42.REQ["POST " + self.path] += 1
        if self.headers.get("Host", "").rsplit(":", 1)[0] not in ("127.0.0.1", "localhost") or self.headers.get("X-Requested-With") != "model-ck":
            return self.reply(403, {"error": "không được phép"})
        if self.path in WRITES:
            return self.write(WRITES[self.path])
        if self.path in COMPUTE:
            return self.write(COMPUTE[self.path], raw=True)
        if self.path == "/api/run":                           # chỉ đặt file yêu cầu; worker mới là tiến trình chạy agent
            on = s42.worker_state()["status"] == "ONLINE"
            if on:
                db.RUN.mkdir(parents=True, exist_ok=True)
                (db.RUN / "trigger").write_text(core.now_ict().isoformat(), encoding="utf-8")
                logging.info("Giao diện yêu cầu chạy lại chuỗi agent")
            return self.reply(202 if on else 409, {"queued": on, "error": None if on else "worker đang OFFLINE; chạy START_V43.ps1"})
        self.reply(404, {"error": "không có trang này"})

    def write(self, action, raw=False):
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 < n <= 20_000:
                raise ValueError("nội dung trống hoặc quá lớn")
            body = json.loads(self.rfile.read(n).decode("utf-8"))
            if not isinstance(body, dict):
                raise ValueError("nội dung phải là một đối tượng JSON")
            con = core.connect(self.server.db, readonly=raw)
            try:
                if raw:
                    data = action(con, body)
                else:
                    with book.LOCK:                            # G43-01: hai yêu cầu ghi không bao giờ chạy xen nhau
                        data = action(con, body)
                    meta = pv.envelope(con, "LOCAL_DB", "SIMULATED")
            finally:
                con.close()
        except (ValueError, KeyError, TypeError) as e:
            return self.reply(400, {"error": str(e) or "dữ liệu không hợp lệ"})
        except Exception:
            logging.exception("Lỗi khi xử lý %s", self.path)
            return self.reply(500, {"error": "lỗi máy chủ, xem log"})
        if raw:
            return self.reply(200, data)
        logging.info("Người dùng ghi %s", self.path)
        self.reply(200, {"ok": True, "meta": meta, "data": data})


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--no-open", action="store_true")
    ap.add_argument("--db", default=str(db.DB), help="file CSDL khác (dùng cho kiểm thử trên bản sao)")
    a = ap.parse_args()
    Handler.port = a.port
    (core.ROOT / "logs").mkdir(exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.FileHandler(core.ROOT / "logs" / "v43_server.log", encoding="utf-8"), logging.StreamHandler()])
    db.open_db(Path(a.db)).close()
    s = app.make_server(Path(a.db), a.port, Handler)
    logging.info("MODEL-CK %s nghe tại http://127.0.0.1:%s (PID %s)", pv.version()["label"], a.port, __import__("os").getpid())
    if not a.no_open:
        threading.Thread(target=s42.open_when_ready, args=(a.port,), daemon=True).start()
    try:
        s.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        s.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
