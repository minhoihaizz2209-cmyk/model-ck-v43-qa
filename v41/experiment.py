"""Chạy thí nghiệm theo docs/v4.1/PROTOCOL.md.

  python -m v41.experiment load       # nạp dữ liệu thô vào data/research.db
  python -m v41.experiment dev        # thử H1 đến H8, chỉ trên tập kiểm định, ghi docs/v4.1/trials.csv
  python -m v41.experiment rehearse   # diễn tập lệnh holdout trên DB tạm, chỉ gồm dữ liệu trước tập khóa
  python -m v41.experiment holdout    # chấm tập khóa ĐÚNG MỘT LẦN
"""
import argparse
import contextlib
import csv
import datetime as dt
import hashlib
import json
import io
import math
import sys
import tempfile
import time
from bisect import bisect_right
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean, stdev

from . import agents, store
from v4 import core

fe = core.fe
import calibrate  # noqa: E402
import strategy_gate as sg  # noqa: E402

OUT = core.ROOT / "reports" / "v41"
TRIALS = core.ROOT / "docs" / "v4.1" / "trials.csv"
HYPOTHESES = [("H1", "pool"), ("H2", "mom"), ("H3", "rev"), ("H4", "lowvol"), ("H5", "sector"), ("H6", "regime"), ("H7", "ens"), ("H8b", "cal")]
VOID = {"id": "H8", "change": "cal", "base": "v4_baseline", "n": 2100, "weeks": 70, "brier_gap": -0.00078, "ci99_low": -0.00258, "ci99_high": 0.00118,
        "directional": 0.512, "n_directional": 123, "decision": "HUY", "run_at": "2026-12-25T17:58:36+07:00"}      # học nhầm trên đầu ra của chính nó; vẫn tính là một lần thử
NOMINAL = {"CAL7": 5, "SES7": 7}
MIN_T, MIN_WEEKS = 2.58, 40
FEE_BUY, FEE_SELL, TAX, SLIP = .0015, .0015, .001, .001


# ---------- cửa sổ dự báo ----------
def windows(dates, protocol):
    """[(P, E, số phiên)] mỗi tuần một cửa sổ, bỏ 120 phiên đầu."""
    ends = {}
    for d in dates:
        ends[dt.date.fromisoformat(d).isocalendar()[:2]] = d
    out = []
    for e in sorted(ends.values()):
        j = dates.index(e)
        if protocol == "CAL7":
            i = bisect_right(dates, (dt.date.fromisoformat(e) - dt.timedelta(days=7)).isoformat()) - 1
        else:
            i = j - 7
        if i >= core.MIN_SESSIONS - 1:
            out.append((dates[i], e, j - i))
    return out


def split(n):
    a, b = round(n * .4), round(n * .7)
    return ["train"] * a + ["val"] * (b - a) + ["test"] * (n - b)


# ---------- bước 1: chỉ dùng dữ liệu đến P ----------
def prepare(panel, wins):
    weeks = []
    for p, e, n in wins:
        view, base = panel.view(p), {}
        for s, (ds, c, *_) in view.px.items():
            if ds and ds[-1] == p and (b := core.baseline(c, n)):
                base[s] = b
        lab, *_ = agents.market_state(view)
        weeks.append({"P": p, "E": e, "n": n, "base": base, "ranks": {f: agents.centred_ranks(v) for f, v in agents.raw_factors(view, p).items()}, "label": lab})
    return weeks


# ---------- bước 2: mở kết quả ----------
def reveal(panel, wk):
    out = {}
    for s in wk["base"]:
        ds, c, hi, lo, _ = panel.px[s]
        a, b = bisect_right(ds, wk["P"]), bisect_right(ds, wk["E"])
        if b > a:                                      # có giao dịch trong khoảng (P, E]
            out[s] = (c[b - 1], min(lo[a:b]), max(hi[a:b]), c[a])     # c[a]: đóng cửa phiên kế tiếp, giá mua được sớm nhất
    return out


# ---------- mô hình ----------
def tilt(p, x):
    up, dn = min(.96, max(.02, p[0] + x)), min(.96, max(.02, p[1] - x))
    t = up + dn + p[2]
    return up / t, dn / t, p[2] / t


def factor_evidence(past):
    """{yếu tố: (IC trung bình, t)} từ các tuần đã đến hạn."""
    out = {}
    for f in agents.FACTORS:
        ics = [w["ic"][f] for w in past if w["ic"].get(f) is not None]
        if len(ics) >= MIN_WEEKS and stdev(ics) > 0:
            out[f] = (mean(ics), mean(ics) / (stdev(ics) / math.sqrt(len(ics))))
    return out


def ic_of(wk, truth):
    out = {}
    for f, r in wk["ranks"].items():
        k = [s for s in r if s in truth]
        if len(k) >= 5:
            out[f] = fe.spearman([r[s] for s in k], [truth[s][0] / wk["base"][s]["ref_price"] for s in k])
    return out


def run(parts, weeks, truths, protocol, name, emit=None):
    """Đi từng tuần: dự báo, (tùy chọn) khóa bằng emit, rồi mới dùng kết quả của các tuần đã đến hạn."""
    rows, past, cmap, last = [], [], None, None
    for i, (wk, truth) in enumerate(zip(weeks, truths)):
        known = [w for w in past if w["E"] <= wk["P"]]
        ev = factor_evidence(known) if "ens" in parts else {}
        good = {f: v[0] for f, v in ev.items() if v[1] >= MIN_T}
        weights = {f: v / sum(good.values()) for f, v in good.items()}
        if "cal" in parts and (cmap is None or i % 5 == 0):
            cmap = calibrate.fit([r | {"p": r["raw"]} for r in rows if r["due"] < wk["P"]], wk["P"])      # học trên xác suất CHƯA hiệu chỉnh
        pool = [mean(b[k] for b in wk["base"].values()) for k in ("p_up", "p_down", "p_flat")] if wk["base"] else None
        batch = []
        for s, b in wk["base"].items():
            p = raw = (b["p_up"], b["p_down"], b["p_flat"])
            for c in parts:
                x = 0.0
                if c == "pool":
                    p = tuple(pool)
                elif c == "regime":
                    x = {"TANG": .05, "GIAM": -.05}.get(wk["label"]["trend"], 0.0)
                elif c == "ens":
                    x = .10 * sum(w * wk["ranks"][f].get(s, 0.0) for f, w in weights.items())
                elif c == "cal":
                    raw, p = p, calibrate.apply(cmap, p)[0]
                else:
                    x = .10 * wk["ranks"][c].get(s, 0.0)
                p = tilt(p, x) if x else p
            score = p[0] - p[1]
            batch.append({"id": f"{name}:{s}:{wk['P']}", "symbol": s, "model": name, "date": wk["P"], "h": NOMINAL[protocol], "ref": b["ref_price"], "band": b["flat_band_pct"],
                          "p": p, "raw": raw if "cal" in parts else p, "q": (b["q10"], b["q50"], b["q90"]), "score": score, "regime": wk["label"]["regime"], "sector": store.SECTOR.get(s, "Khác"),
                          "signal": "+".join(parts) or "baseline", "warn": False, "due": wk["E"], "real": None, "invalid": False, "sessions": wk["n"], "part": wk["part"]})
        if emit:
            emit(wk, batch, weights, ev)
        for r in batch:                                # kết quả chỉ được gắn sau khi cả tuần đã dự báo xong
            if r["symbol"] in truth:
                r["real"], r["low"], r["high"], r["entry"] = truth[r["symbol"]]
        rows += batch
        past.append({"E": wk["E"], "ic": wk["ic"]})
        last = (weights, ev)
    return rows, last


def pick(rows, part):
    return [r for r in rows if r["part"] == part and r["real"] is not None]


def brier_gap(new, old, level):
    """Chênh Brier (mới trừ cũ) trên cùng mã, cùng ngày."""
    o = {(r["symbol"], r["date"]): r for r in old}
    pairs = [(r, o[r["symbol"], r["date"]]) for r in new if (r["symbol"], r["date"]) in o]
    d = [fe.brier(a["p"], fe.outcome(a)[1]) - fe.brier(b["p"], fe.outcome(b)[1]) for a, b in pairs]
    return fe.block_ci(fe.by_date_sums([a for a, _ in pairs], d), new[0]["h"], level=level), len(pairs)


# ---------- đo lường ----------
def simulate(rows, top=5):
    """Mỗi tuần mua đều 5 mã điểm cao nhất ở giá đóng cửa phiên KẾ TIẾP, giữ đến hạn, trừ phí, thuế, trượt giá. Hòa điểm thì chia đều.
    Danh mục đối chứng mua đều mọi mã, cùng giá vào và cùng chi phí."""
    by = defaultdict(list)
    for r in rows:
        by[r["date"]].append(r)
    cost = FEE_BUY + FEE_SELL + TAX + 2 * SLIP
    strat, equal = [], []
    for d in sorted(by):
        ret = lambda r: r["real"] / r["entry"] - 1
        k = min(top, len(by[d]))
        cut = sorted((r["score"] for r in by[d]), reverse=True)[k - 1]
        sure, tied = [r for r in by[d] if r["score"] > cut], [r for r in by[d] if r["score"] == cut]
        strat.append((sum(map(ret, sure)) + (k - len(sure)) * mean(map(ret, tied))) / k - cost)
        equal.append(mean(map(ret, by[d])) - cost)
    return strat, equal


def measure(rows, trials):
    h = rows[0]["h"]
    m = fe.score_group(rows, h, "9999-12-31", target=.70, baseline=.60)
    out = [fe.outcome(r)[1] for r in rows]
    pred = [max(range(3), key=r["p"].__getitem__) for r in rows]
    rec = [sum(p == k == o for p, o in zip(pred, out)) / max(1, out.count(k)) for k in range(3)]
    dirs = [(d, r) for r in rows if (d := fe.direction(r))]
    up = [d[2] for d, r in dirs if r["real"] > r["ref"]]
    dn = [d[2] for d, r in dirs if r["real"] < r["ref"]]
    adverse = [(r["low"] if d[0] == 0 else -r["high"]) / r["ref"] + (-1 if d[0] == 0 else 1) for d, r in dirs]
    trade = {"strategy": None, "equal_weight": None}
    if h == NOMINAL["CAL7"]:                          # cửa sổ 7 phiên chồng lên nhau theo tuần nên không ghép lãi được
        strat, equal = simulate(rows)
        trade = {"strategy": {**sg.evaluate(strat, trials, 52), **sg.performance(strat, 52)}, "equal_weight": sg.performance(equal, 52)}
    return {"score": m, "balanced_accuracy_3": round(mean(rec), 3), "balanced_directional": round((mean(up) + mean(dn)) / 2, 3) if up and dn else None,
            "mean_adverse_pct": round(100 * mean(adverse), 2) if adverse else None,
            "worst_adverse_pct": round(100 * min(adverse), 2) if adverse else None, **trade}


def causes(rows):
    scored, misses = fe.classify_misses(rows)
    return {"scored": len(scored), "missed": len(misses), "by_cause": dict(Counter(m[3] for m in misses).most_common()), "meaning": fe.CAUSES}


# ---------- lệnh ----------
def context(con, protocol, until):
    """until='val' thì tập khóa không hề được dựng."""
    panel = store.Panel.load(con)
    wins = windows(panel.sessions(), protocol)
    parts = split(len(wins))
    keep = [k for k in range(len(wins)) if until == "test" or parts[k] != "test"]
    weeks = prepare(panel, [wins[k] for k in keep])
    truths = []
    for wk, k in zip(weeks, keep):
        wk["part"] = parts[k]
        t = reveal(panel, wk)
        wk["ic"] = ic_of(wk, t)
        truths.append(t)
    return panel, weeks, truths, parts, wins


def write_json(name, data, out=OUT):
    out.mkdir(parents=True, exist_ok=True)
    (out / name).write_text(json.dumps(core._no_nan(data), ensure_ascii=False, indent=1), encoding="utf-8")


def cmd_dev(con):
    t0 = time.time()
    _, weeks, truths, parts, wins = context(con, "CAL7", "val")
    champion, old = [], pick(run([], weeks, truths, "CAL7", "v4_baseline")[0], "val")
    table = []
    for code, part in HYPOTHESES:
        rows, last = run(champion + [part], weeks, truths, "CAL7", code)
        new = pick(rows, "val")
        (est, lo, hi), n = brier_gap(new, old, .99)
        keep, ds = hi < 0, fe.direction_stats(new, 5)
        table.append({"id": code, "change": part, "base": "+".join(champion) or "v4_baseline", "n": n, "weeks": len({r["date"] for r in new}), "brier_gap": round(est, 5),
                      "ci99_low": round(lo, 5), "ci99_high": round(hi, 5), "directional": ds and ds["accuracy_ci"][0], "n_directional": ds["n"] if ds else 0,
                      "decision": "GIU" if keep else "BO", "run_at": store.stamp()})
        if part == "ens":
            table[-1]["evidence"] = {f: [round(x, 4) for x in v] for f, v in last[1].items()}
        print(table[-1], flush=True)
        if keep:
            champion, old = champion + [part], new
    table.insert(-1, VOID)
    repair = [c for c in champion if c not in ("ens", "cal")]
    stages = {"v4_baseline": [], "v41_repair": repair, "v41_agents": repair + ["ens"], "v41_learn": repair + ["ens", "cal"]}
    write_json("dev.json", {"trials": table, "champion": champion, "stages": stages, "split": dict(Counter(parts)), "holdout_from": wins[parts.index("test")][0],
                            "seconds": round(time.time() - t0, 1)})
    TRIALS.parent.mkdir(parents=True, exist_ok=True)
    with open(TRIALS, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, [k for k in table[0] if k != "evidence"], extrasaction="ignore")
        w.writeheader()
        w.writerows(table)


def cmd_rehearse(con):
    dev = json.loads((OUT / "dev.json").read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as d:
        tmp = store.open_db(Path(d) / "r.db", "TEST")
        for t in ("prices", "bars", "market"):
            rows = [tuple(r) for r in con.execute(f"SELECT * FROM {t} WHERE date < ?", (dev["holdout_from"],))]
            tmp.executemany(f"INSERT INTO {t} VALUES ({','.join('?' * len(rows[0]))})", rows)
        tmp.commit()
        write_json("dev.json", dev, Path(d))
        with contextlib.redirect_stdout(io.StringIO()):          # không in số: đây chỉ là diễn tập
            cmd_holdout(tmp, Path(d))
        n = tmp.execute("SELECT count(*) FROM replay_forecast").fetchone()[0]
        tmp.close()
    print(f"Diễn tập đạt: {n} dự báo trên dữ liệu trước {dev['holdout_from']}, đã xóa DB tạm.")


def cmd_holdout(con, out=OUT):
    """Mọi thứ nằm trong một giao dịch. Hỏng giữa chừng thì hoàn tác, ghi lại lần hỏng và gỡ khóa: chưa con số nào của tập khóa được hiện ra."""
    lock = out / "holdout.lock"
    dev = json.loads((out / "dev.json").read_text(encoding="utf-8"))
    if lock.exists():
        sys.exit("Tập khóa đã được chấm. Không chấm lại: xác nhận tiếp theo phải là dữ liệu mới.")
    lock.write_text(json.dumps({"used_at": store.stamp(), "stages": dev["stages"], "dev_sha256": hashlib.sha256((out / "dev.json").read_bytes()).hexdigest()}), encoding="utf-8")
    try:
        result = score_holdout(con, dev)
        write_json("holdout.json", result, out)
        con.commit()
    except BaseException as e:
        con.rollback()
        with (out / "holdout_attempts.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"at": store.stamp(), "error": f"{type(e).__name__}: {e}"}, ensure_ascii=False) + "\n")
        lock.unlink()
        raise
    print(json.dumps({p: {k: (v if k == "_sample" else [v["holdout"]["score"].get("direction", {}).get("accuracy_ci"), v["holdout"]["score"]["brier"], v.get("gap_vs_v4")])
                          for k, v in r.items()} for p, r in result["protocols"].items()}, ensure_ascii=False, indent=1))


def score_holdout(con, dev):
    t0, result = time.time(), {"stages": dev["stages"], "protocols": {}}
    for protocol in NOMINAL:
        panel, weeks, truths, *_ = context(con, protocol, "test")
        done, seen = {}, len(weeks)

        def emit(wk, batch, weights, ev):
            if wk["part"] == "train":
                return
            con.executemany("INSERT INTO replay_forecast VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            [(r["model"], protocol, r["symbol"], r["date"], r["due"], r["sessions"], r["ref"], *r["p"], r["band"], *r["q"], r["score"], r["regime"], r["part"],
                              store.stamp()) for r in batch])
            if protocol == "CAL7" and batch[0]["model"] == "v41_agents" and weeks.index(wk) >= seen - 4:
                view = panel.view(wk["P"])
                for r in batch:
                    chk = agents.audit(view, wk["P"], r["p"], weights, ev)
                    con.executemany("INSERT OR REPLACE INTO opinions VALUES (?,?,?,?,?,?,?,?,?,?)",
                                    [(r["model"], r["symbol"], wk["P"], *o) for o in agents.opinions(view, wk["P"], r["symbol"], wk["ranks"], weights, r["p"], chk)])
        for name, parts in dev["stages"].items():
            done[name] = run(parts, weeks, truths, protocol, name, emit)[0]
        now = store.stamp()                            # mọi dự báo đã được khóa trước dòng này
        con.executemany("INSERT INTO replay_outcome VALUES (?,?,?,?,?,?,?)",
                        [(protocol, s, wk["P"], *v[:3], now) for wk, t in zip(weeks, truths) if wk["part"] != "train" for s, v in t.items()])
        res = {}
        for name, rows in done.items():
            test = pick(rows, "test")
            res[name] = {"validation": measure(pick(rows, "val"), len(dev["trials"])), "holdout": measure(test, len(dev["trials"])), "errors": causes(test)}
            if name != "v4_baseline":
                gap, n = brier_gap(test, pick(done["v4_baseline"], "test"), .95)
                res[name]["gap_vs_v4"] = {"n": n, "ci95": [round(x, 5) for x in gap]}
        t = pick(done["v4_baseline"], "test")
        res["_sample"] = {"from": t[0]["date"], "to": t[-1]["due"], "weeks": len({r["date"] for r in t}), "n": len(t), "sessions_in_window": dict(Counter(w["n"] for w in weeks if w["part"] == "test"))}
        result["protocols"][protocol] = res
    result["seconds"] = round(time.time() - t0, 1)
    return result


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["load", "dev", "rehearse", "holdout"])
    a = ap.parse_args()
    con = store.open_db()
    if a.cmd == "load":
        rep = store.load_raw(con)
        write_json("data_quality.json", {"loaded_at": store.stamp(), "sources": store.SRC, "series": rep})
        print(json.dumps(rep, ensure_ascii=False))
    else:
        {"dev": cmd_dev, "rehearse": cmd_rehearse, "holdout": cmd_holdout}[a.cmd](con)


if __name__ == "__main__":
    main()
