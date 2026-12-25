"""Backtest hằng ngày cho kỳ hạn T+1, T+5, T+10 và vòng phản hồi.

  python -m v42.backtest [--tag TEN]

Mỗi dự báo tại phiên D chỉ thấy giá đến hết D. Mọi dự báo được khóa vào CSDL trước, kết quả ghi sau.
Chia theo thời gian: train, val, và test (từ 22/03/2024). Giai đoạn test trùng với tập khóa V4.1 đã dùng một lần: ở đây KHÔNG chọn
hay chỉnh gì dựa trên nó, chỉ mô tả mô hình baseline đã cố định từ trước. Muốn backtest một mô hình mới thì dùng --tag, kết quả cũ vẫn giữ.
"""
import argparse
import json
import sys
import time
from collections import Counter

from v4 import core
from v41 import agents as a41, experiment as ex, store as s41
from . import agents as ag, db

fe, sg = core.fe, ex.sg

OUT = core.ROOT / "reports" / "v42"
REGISTRY = core.ROOT / "models" / "registry.json"
MODEL = ag.Model.version
CLASSES = {"DU_LIEU": "dữ liệu", "QUA_TU_TIN": "mô hình", "KHAC": "mô hình", "THI_TRUONG": "nhận định", "THOI_DIEM": "nhận định", "NHIEU": "nhiễu, không quy lỗi", "BAT_THUONG": "nhiễu, không quy lỗi"}
PROPOSAL = {"dữ liệu": "Kiểm lại nguồn và cảnh báo dữ liệu của các dự báo này trước khi dùng.",
            "mô hình": "Giả thuyết cần kiểm định: hạ độ tự tin của mô hình, hoặc thêm yếu tố có bằng chứng ngoài giá.",
            "nhận định": "Giả thuyết cần kiểm định: thêm thông tin về hướng chung của thị trường (cần dữ liệu ngoài giá từng mã).",
            "nhiễu, không quy lỗi": "Không sửa: biến động trong vùng đi ngang hoặc sự kiện bất thường không dự báo được từ giá."}


def replay_symbol(sym, ds, c, hi, lo, horizons=ag.HORIZONS):
    """(mã, kỳ hạn, ngày, ngày đến hạn, dự báo, giá thực, thấp nhất, cao nhất). Dự báo tại i chỉ dùng c[:i+1]."""
    for h in horizons:
        for i in range(core.MIN_SESSIONS - 1, len(c) - h):
            f = core.baseline(c[max(0, i + 1 - core.PROB_WINDOW - h):i + 1], h)
            if f:
                yield sym, h, ds[i], ds[i + h], f, c[i + h], min(lo[i + 1:i + h + 1]), max(hi[i + 1:i + h + 1])


def regimes(panel):
    a41.market_state(panel.view(panel.sessions()[-1]))                         # điền panel.labels; nhãn của ngày D chỉ dùng dữ liệu đến D
    return {d: x["regime"] for d, x in panel.labels.items()}


def clusters(dates, h):
    """Số khối thời gian không chồng lấn: các ngày liền nhau của kỳ hạn h phiên không độc lập với nhau (QA-07)."""
    return -(-len(set(dates)) // h)


def parts(dates, test_from):
    pre = [d for d in dates if d < test_from]
    if len(pre) < 10 or len(pre) == len(dates):
        raise ValueError("quá ít phiên trước hoặc sau mốc ngoài mẫu")
    cut = pre[round(len(pre) * 4 / 7)]
    return lambda d: "test" if d >= test_from else "val" if d >= cut else "train"


def summarize(rows, h):
    m = fe.score_group(rows, h, "9999-12-31", target=.70, baseline=.60)
    return {"score": m, "by_sector": fe.breakdown(rows, "sector")[0], "by_regime": fe.breakdown(rows, "regime")[0]}


def error_classes(rows):
    scored, misses = fe.classify_misses(rows)
    count, dates = Counter(), {}
    for r, _, _, cause in misses:
        k = (r["h"], CLASSES[cause])
        count[k] += 1
        dates.setdefault(k, set()).add(r["date"])
    n = Counter(r["h"] for r, *_ in scored)
    return {str(h): {c: {"n": count[h, c], "dates": len(dates.get((h, c), ())), "clusters": clusters(dates.get((h, c), ()), h), "share_of_forecasts": round(count[h, c] / n[h], 4)} for c in PROPOSAL} | {"scored": n[h]}
            for h in sorted(n)}


def run(con, tag="", out=OUT, dev=None):
    proto = {h: f"D{h}{tag}" for h in ag.HORIZONS}
    if con.execute("SELECT 1 FROM replay_outcome WHERE protocol IN (?,?,?)", tuple(proto.values())).fetchone():
        sys.exit(f"Backtest {proto[5]} đã chạy và đã khóa. Dùng --tag để chạy một bản mới.")
    t0 = time.time()
    dev = dev or ex.OUT.joinpath("dev.json")
    test_from = json.loads(dev.read_text(encoding="utf-8"))["holdout_from"]
    panel = s41.Panel.load(con)
    reg, raw = regimes(panel), []
    for s, (ds, c, hi, lo, _) in panel.px.items():
        raw += replay_symbol(s, ds, c, hi, lo)
    part, now = parts(sorted({r[2] for r in raw}), test_from), s41.stamp()
    weekly = weekly_strategy(con)                      # tính trước khi khóa: hỏng ở đây thì chưa có gì bị ghi (QA-19)
    con.executemany("INSERT OR IGNORE INTO replay_forecast VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    [(MODEL, proto[h], s, d, due, h, f["ref_price"], f["p_up"], f["p_down"], f["p_flat"], f["flat_band_pct"], f["q10"], f["q50"], f["q90"], f["raw_score"], reg.get(d), part(d), now)
                     for s, h, d, due, f, *_ in raw])
    con.commit()                                       # mọi dự báo đã khóa trước khi ghi kết quả
    con.executemany("INSERT INTO replay_outcome VALUES (?,?,?,?,?,?,?)", [(proto[h], s, d, real, lo, hi, s41.stamp()) for s, h, d, _, _, real, lo, hi in raw])
    mismatch = con.execute("SELECT count(*) FROM replay_forecast f JOIN prices p ON p.symbol=f.symbol AND p.date=f.asof WHERE f.model=? AND abs(p.close-f.ref)>1e-9", (MODEL,)).fetchone()[0]
    con.commit()
    return report(con, proto, test_from, out, mismatch, weekly, t0)


def report(con, proto, test_from, out=OUT, mismatch=None, weekly=None, t0=None):
    """Lập báo cáo từ chính các dòng đã khóa trong CSDL, nên chạy lại bao nhiêu lần cũng ra cùng số."""
    t0, now = t0 or time.time(), s41.stamp()
    rows = [{"id": f"{r['symbol']}:{r['asof']}:{r['sessions']}", "symbol": r["symbol"], "model": MODEL, "date": r["asof"], "h": r["sessions"], "ref": r["ref"], "band": r["band"],
             "p": (r["p_up"], r["p_down"], r["p_flat"]), "q": (r["q10"], r["q50"], r["q90"]), "score": r["score"], "regime": r["regime"], "sector": s41.SECTOR.get(r["symbol"], "Khác"),
             "signal": None, "warn": False, "due": r["due"], "real": r["realized"], "invalid": False, "part": r["part"]}
            for r in con.execute("""SELECT f.*, o.realized FROM replay_forecast f JOIN replay_outcome o USING (protocol, symbol, asof)
                                    WHERE f.model=? AND f.protocol IN (?,?,?) AND f.part IN ('train', 'val', 'test')""", (MODEL, *proto.values()))]
    if mismatch is None:
        mismatch = con.execute("SELECT count(*) FROM replay_forecast f JOIN prices p ON p.symbol=f.symbol AND p.date=f.asof WHERE f.model=? AND abs(p.close-f.ref)>1e-9", (MODEL,)).fetchone()[0]
    res = {"created_at": now, "model": MODEL, "protocols": proto, "test_from": test_from, "calculation_mismatches": mismatch,
           "note": "Giai đoạn test trùng tập khóa V4.1 đã dùng một lần; không có lựa chọn nào dựa trên nó.", "horizons": {}, "errors": {}, "partitions": {}}
    for p in ("train", "val", "test"):
        sub = [r for r in rows if r["part"] == p]
        res["partitions"][p] = {"from": min(r["date"] for r in sub), "to": max(r["date"] for r in sub), "dates": len({r["date"] for r in sub}), "n": len(sub)}
        res["errors"][p] = error_classes(sub)
        for h in ag.HORIZONS:
            res["horizons"].setdefault(str(h), {})[p] = summarize([r for r in sub if r["h"] == h], h)
    res["weekly_strategy"] = weekly or weekly_strategy(con)
    res["seconds"] = round(time.time() - t0, 1)
    ex.write_json("backtest.json", res, out)
    return res


def weekly_strategy(con):
    """Mua đều 5 mã điểm cao nhất mỗi tuần, đã trừ phí, thuế, trượt giá (cách tính của V4.1). Winrate là tỷ lệ tuần có lãi."""
    h = orchestrator_json("holdout.json")
    n_trials = len((orchestrator_json("dev.json") or {"trials": [0] * 9})["trials"])
    _, weeks, truths, *_ = ex.context(con, "CAL7", "test")
    rows = ex.pick(ex.run([], weeks, truths, "CAL7", MODEL)[0], "test")
    strat, equal = ex.simulate(rows)
    return {"period": [rows[0]["date"], rows[-1]["due"]], "weeks": len(strat), "costs_per_week_pct": round(100 * (ex.FEE_BUY + ex.FEE_SELL + ex.TAX + 2 * ex.SLIP), 2),
            "strategy": sg.performance(strat, 52) | sg.evaluate(strat, n_trials, 52), "weekly_win": sg.trade_stats(strat), "equal_weight": sg.performance(equal, 52),
            "equal_weight_win": sg.trade_stats(equal), "matches_v41_holdout": bool(h) and abs(h["protocols"]["CAL7"]["v4_baseline"]["holdout"]["strategy"]["total_return_pct"]
                                                                                 - sg.performance(strat, 52)["total_return_pct"]) < 1e-6}


def orchestrator_json(name):
    p = ex.OUT / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def feedback(con, res):
    """Vòng phản hồi: ghi loại sai lặp lại vào trí nhớ kèm ĐỀ XUẤT. Không tự sửa mô hình; chỉ DA_KIEM_CHUNG khi lặp lại ở cả val và test."""
    last = {(r["kind"], r["key"]): r["content"] for r in con.execute("SELECT kind, key, content FROM memory ORDER BY version")}
    made = 0
    for h in map(str, ag.HORIZONS):
        for cls, proposal in PROPOSAL.items():
            a, b = (res["errors"][p].get(h, {}).get(cls, {"n": 0, "dates": 0, "clusters": 0, "share_of_forecasts": 0}) for p in ("val", "test"))
            ok = min(a["n"], b["n"]) >= 30 and min(a["clusters"], b["clusters"]) >= 8
            text = f"Sai do {cls}: {a['share_of_forecasts']:.1%} số dự báo ở val, {b['share_of_forecasts']:.1%} ở test ({a['clusters'] + b['clusters']} khối thời gian không chồng lấn). {proposal}"
            if a["n"] + b["n"] and last.get(("ERROR", f"T+{h} {cls}")) != text:
                s41.remember(con, "ERROR", f"T+{h} {cls}", text, {"val": a, "test": b}, "v42.backtest, classify_misses", "cao" if ok else "thấp",
                             "DA_KIEM_CHUNG" if ok else "DE_XUAT", a["n"] + b["n"], a["clusters"] + b["clusters"])
                made += 1
    return made


def register(res, path=REGISTRY):
    """Lịch sử phiên bản mô hình. Mỗi mục: cha, thay đổi, chỉ số, cách hoàn tác."""
    h = orchestrator_json("holdout.json")
    old = lambda k: h and {"directional": h["protocols"]["CAL7"][k]["holdout"]["score"].get("direction", {}).get("accuracy_ci"), "brier": h["protocols"]["CAL7"][k]["holdout"]["score"]["brier"],
                           "n_directional": h["protocols"]["CAL7"][k]["holdout"]["score"].get("direction", {}).get("n", 0)}
    t5 = res["horizons"]["5"]["test"]["score"]
    reg = [{"version": "v4_baseline", "date": "2026-12-25", "parent": None, "change": "tần suất lịch sử của từng mã", "metrics_cal7_holdout": old("v4_baseline"), "status": "mốc so sánh", "rollback": "git checkout pre-v4"},
           {"version": "v41_agents", "date": "2026-12-25", "parent": "v4_baseline", "change": "thêm yếu tố theo trọng số IC; không yếu tố nào đạt nên trùng baseline", "metrics_cal7_holdout": old("v41_agents"),
            "status": "không thăng hạng", "rollback": "không cần"},
           {"version": "v41_learn", "date": "2026-12-25", "parent": "v41_agents", "change": "hiệu chỉnh độ tự tin", "metrics_cal7_holdout": old("v41_learn"), "status": "không thăng hạng", "rollback": "không cần"},
           {"version": MODEL, "date": res["created_at"][:10], "parent": "v4_baseline", "change": "cùng công thức baseline, phát hành hằng ngày cho T+1, T+5, T+10; độ tự tin hiển thị chặn ở 60%",
            "metrics_d5_test": {"directional": t5.get("direction", {}).get("accuracy_ci"), "brier": t5["brier"], "brier_base": t5["brier_base"], "verdict": t5["verdict"]},
            "status": "đang dùng, chưa chứng minh hơn mốc", "rollback": "git checkout v4.1-final"}]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(core._no_nan(reg), ensure_ascii=False, indent=1), encoding="utf-8")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tag", default="")
    ap.add_argument("--rescore", action="store_true", help="lập lại báo cáo từ các dự báo đã khóa, không ghi dự báo hay kết quả mới")
    a = ap.parse_args()
    con = db.open_db()
    res = report(con, {h: f"D{h}{a.tag}" for h in ag.HORIZONS}, json.loads(ex.OUT.joinpath("dev.json").read_text(encoding="utf-8"))["holdout_from"]) if a.rescore else run(con, a.tag)
    if not a.tag:
        register(res)
    print(f"Trí nhớ: thêm {feedback(con, res)} mục. Thời gian {res['seconds']} giây. Sai lệch tính toán: {res['calculation_mismatches']}.")
    for h, v in res["horizons"].items():
        for p in ("val", "test"):
            s = v[p]["score"]
            d = s.get("direction", {})
            print(f"T+{h} {p}: n={s['n']} đúng hướng {d.get('accuracy_ci')} (luôn tăng {d.get('always_up')}) Brier {s['brier']} mốc {s['brier_base']} -> {s['verdict']}; 70%: {d.get('target', {}).get('verdict')}")
    w = res["weekly_strategy"]
    print("Chiến lược tuần:", w["strategy"]["total_return_pct"], "%", w["strategy"]["verdict"], "| tuần có lãi", w["weekly_win"]["winrate"], w["weekly_win"]["winrate_ci95"], "| khớp V4.1:", w["matches_v41_holdout"])


if __name__ == "__main__":
    main()
