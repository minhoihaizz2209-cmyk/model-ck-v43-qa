"""Bộ điều phối V4.2.

  python -m v42.orchestrator run [--asof YYYY-MM-DD]   # chạy 8 thành phần theo thứ tự, ghi log, khóa dự báo nếu được chấp nhận
  python -m v42.orchestrator seed                      # tạo sổ MÔ PHỎNG 10 mã (mua ở giá đóng cửa 20 phiên trước ngày mới nhất)

Một agent hỏng không làm dừng các agent khác, nhưng lượt chạy bị ghi LOI và dự báo không được khóa.
"""
import argparse
import json
import sys
import time
import uuid

from v4 import core
from v41 import store as s41
from . import agents as ag, db

OUT41 = core.ROOT / "reports" / "v41"
WATCH = "FPT VCB HPG VNM MWG TCB VIC GAS MSN SSI".split()


def _json(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def evidence(asof):
    """Bằng chứng IC chỉ được dùng cho ngày dữ liệu sau khi tập kiểm định đã kết thúc (QA-03)."""
    dev = _json(OUT41 / "dev.json")
    if not dev or dev.get("holdout_from", "9999") > asof:
        return {}
    return next((t["evidence"] for t in dev["trials"] if t.get("evidence")), {})


def gate(asof):
    h = _json(OUT41 / "holdout.json")
    s = h and h["protocols"]["CAL7"]["v4_baseline"]["holdout"].get("strategy")
    to = h and (h["protocols"]["CAL7"].get("_sample") or {}).get("to")
    return {"verdict": s["verdict"], "reason": s["reason"]} if s and to and to <= asof else {"verdict": "CHUA_CO", "reason": "chưa có kết quả cổng chiến lược tính đến ngày này"}


def seal(con, asof, outputs, reg=None):
    """Khóa dự báo còn mở vào lịch sử dự báo. Đã có thì không ghi lại."""
    n = 0
    for o in outputs:
        for k, f in o["metrics"].items():
            if not isinstance(f, dict):
                continue
            key = (o["metrics"]["version"], f"D{k[1:]}", o["symbol"], asof)
            if con.execute("SELECT 1 FROM replay_forecast WHERE model=? AND protocol=? AND symbol=? AND asof=?", key).fetchone() or \
               con.execute("SELECT 1 FROM replay_outcome WHERE protocol=? AND asof=?", (key[1], asof)).fetchone():
                continue
            con.execute("INSERT INTO replay_forecast VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (*key, f["due"], int(k[1:]), f["ref_price"], f["p_up"], f["p_down"], f["p_flat"], f["flat_band_pct"], f["q10"], f["q50"], f["q90"], f["raw_score"], reg, "open", s41.stamp()))
            n += 1
    return n


def resolve(con):
    """Ghi giá thực tế cho các dự báo tiến đã đủ số phiên. Trả về số kết quả mới ghi."""
    n = 0
    for r in con.execute("""SELECT DISTINCT f.protocol, f.symbol, f.asof, f.sessions FROM replay_forecast f LEFT JOIN replay_outcome o USING (protocol, symbol, asof)
                            WHERE f.part='open' AND o.asof IS NULL""").fetchall():
        px = con.execute("""SELECT p.close, coalesce(b.low, p.close), coalesce(b.high, p.close) FROM prices p LEFT JOIN bars b USING (symbol, date)
                            WHERE p.symbol=? AND p.date>? ORDER BY p.date LIMIT ?""", (r["symbol"], r["asof"], r["sessions"])).fetchall()
        if len(px) == r["sessions"]:
            con.execute("INSERT INTO replay_outcome VALUES (?,?,?,?,?,?,?)", (r["protocol"], r["symbol"], r["asof"], px[-1][0], min(x[1] for x in px), max(x[2] for x in px), s41.stamp()))
            n += 1
    con.commit()
    return n


def run(con, asof=None, pipeline=None, on_event=None):
    if not con.execute("SELECT 1 FROM prices LIMIT 1").fetchone() or not con.execute("SELECT 1 FROM market WHERE series='VNINDEX' LIMIT 1").fetchone():
        raise ValueError("chưa có dữ liệu giá hoặc chỉ số; nạp dữ liệu trước khi chạy agent")
    panel = s41.Panel.load(con)
    asof = asof or panel.sessions()[-1]
    view = panel.view(asof)
    symbols = sorted(s for s, t in view.px.items() if t[0] and t[0][-1] == asof)
    skipped = sorted(set(view.px) - set(symbols))
    run_id = f"{asof}@{core.now_ict().isoformat(timespec='microseconds')}-{uuid.uuid4().hex[:6]}"      # hai lượt trong cùng một giây không được trùng mã
    con.execute("INSERT INTO runs (run_id, asof, started_at) VALUES (?,?,?)", (run_id, asof, s41.stamp()))
    done, failed, ev, g = {}, [], evidence(asof), gate(asof)
    for agent in pipeline or [cls() for cls in ag.PIPELINE]:
        inbox = dict(done) if agent.needs == "*" else {k: done.get(k) for k in agent.needs}
        t0, started, err, outs = time.perf_counter(), s41.stamp(), None, []
        if on_event:
            on_event(agent.name, "DANG_XU_LY", {"asof": asof, "symbols": len(symbols), "role": (agent.__doc__ or "").strip().split("\n")[0]})
        try:
            outs = list(agent.run(ag.Ctx(con, view, asof, symbols, inbox, ev, g)))
            bad = [e for o in outs for e in ag.validate(o, asof)]
            if bad:
                raise ValueError("output sai schema: " + "; ".join(bad[:3]))
            if len({o["symbol"] for o in outs}) != len(outs):
                raise ValueError("output trùng mã")
        except Exception as e:                         # cô lập lỗi của từng agent
            err, outs = f"{type(e).__name__}: {e}", []
            agent.log.exception("%s: hỏng", asof)
            failed.append(agent.name)
        done[agent.name] = outs
        status = "LOI" if err else outs[0]["status"] if len(outs) == 1 else "XONG"
        con.execute("INSERT INTO agent_runs VALUES (?,?,?,?,?,?,?,?)", (run_id, agent.name, asof, started, round(1000 * (time.perf_counter() - t0), 1), status, len(outs), err))
        if on_event:
            on_event(agent.name, "LOI" if err else "XONG", {"ms": round(1000 * (time.perf_counter() - t0), 1), "outputs": len(outs), "error": err})
        con.executemany("INSERT INTO agent_outputs VALUES (?,?,?,?,?)", [(run_id, agent.name, o["symbol"], o["status"], json.dumps(o, ensure_ascii=False)) for o in outs])
    val = done.get("validation") or []
    status = "LOI" if failed else val[0]["status"] if val else "LOI"
    sealed = seal(con, asof, done.get("model") or [], ((done.get("macro") or [{}])[0].get("metrics") or {}).get("regime")) if status == "DAT" else 0
    note = {"symbols": len(symbols), "skipped": skipped, "failed": failed, "sealed": sealed}
    con.execute("UPDATE runs SET finished_at=?, status=?, note=? WHERE run_id=?", (s41.stamp(), status, json.dumps(note, ensure_ascii=False), run_id))
    con.commit()
    return {"run_id": run_id, "asof": asof, "status": status} | note


def seed(con):
    if con.execute("SELECT count(*) FROM positions WHERE book='SIM'").fetchone()[0]:
        return {"added": 0, "note": "sổ mô phỏng đã có"}
    rows = []
    for s in WATCH:
        r = con.execute("SELECT date, close FROM prices WHERE symbol=? ORDER BY date DESC LIMIT 1 OFFSET 20", (s,)).fetchone()
        if r:
            rows.append({"book": "SIM", "lot_id": f"sim-{s}", "symbol": s, "quantity": 1000, "buy_price": r["close"], "buy_date": r["date"]})
    return core.import_positions(con, rows)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["run", "seed"])
    ap.add_argument("--asof")
    a = ap.parse_args()
    con = db.open_db()
    res = seed(con) if a.cmd == "seed" else run(con, a.asof)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0 if a.cmd == "seed" or res["status"] == "DAT" else 1


if __name__ == "__main__":
    sys.exit(main())
