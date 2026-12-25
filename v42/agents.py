"""Tám thành phần của V4.2. Mỗi agent nhận Ctx (dữ liệu đã cắt đến ngày asof) và trả về danh sách output theo một schema chung.

Schema output (kiểm bằng validate): agent, symbol ("*" là cả thị trường), asof, status, summary, score (-0,5..0,5 hoặc None),
confidence, metrics {khóa: số/chuỗi/None/dict}, facts [{text, source, as_of}], assumptions [chuỗi], flags [chuỗi].
Agent chỉ đọc được output của các agent có tên trong `needs`. Không có dữ liệu thì trả THIEU_DU_LIEU, không ước đoán.
Mỗi agent ghi log riêng ở logs/agents/<tên>.log.
"""
import json
import logging
import math
from logging.handlers import RotatingFileHandler
from statistics import mean, stdev

from v4 import core
from v41 import agents as a41
from v41.store import SECTOR, SRC

STATUSES = ("DAT", "BAC_BO", "THIEU_DU_LIEU", "CHUA_CHUNG_MINH", "BOI_CANH", "DUOC_DUNG", "CHI_THEO_DOI")
HORIZONS = (1, 5, 10)
CONF_CAP, MIN_T = 0.60, 2.58
VN = {"TANG": "tăng", "GIAM": "giảm", "DI_NGANG": "đi ngang", "CAO": "cao", "VUA": "vừa", "THAP": "thấp", "THUONG": "thường", "CHUA_RO": "chưa rõ", "DAT": "đạt",
      "CHUA_CHUNG_MINH": "chưa chứng minh", "KHONG_DAT": "không đạt", "CHUA_DU_DU_LIEU": "chưa đủ dữ liệu", "CHUA_CO": "chưa có"}
KEYS = {"agent": str, "symbol": str, "asof": str, "status": str, "summary": str, "metrics": dict, "facts": list, "assumptions": list, "flags": list}


def say(code):
    return VN.get(code, code)


def out(agent, symbol, asof, status, summary, **kw):
    return {"agent": agent, "symbol": symbol, "asof": asof, "status": status, "summary": summary, "score": None, "confidence": None,
            "metrics": {}, "facts": [], "assumptions": [], "flags": []} | kw


def fact(text, source, as_of):
    return {"text": text, "source": source, "as_of": as_of}


def validate(o, asof):
    """Danh sách lỗi schema của một output; rỗng là hợp lệ."""
    errs = [f"{k} sai kiểu" for k, t in KEYS.items() if not isinstance(o.get(k), t)]
    if errs:
        return errs
    who = f"{o['agent']}/{o['symbol']}"
    if o["status"] not in STATUSES:
        errs.append(f"{who}: status lạ {o['status']!r}")
    if o["asof"] != asof:
        errs.append(f"{who}: asof {o['asof']} khác {asof}")
    for k in ("score", "confidence"):
        v = o.get(k)
        if v is not None and not (isinstance(v, (int, float)) and math.isfinite(v) and (-.5 <= v <= .5 if k == "score" else 0 <= v <= 1)):
            errs.append(f"{who}: {k} ngoài khoảng")
    for f in o["facts"]:
        if not (isinstance(f, dict) and f.get("text") and f.get("source") and f.get("as_of")):
            errs.append(f"{who}: sự kiện thiếu text, source hoặc as_of")
        elif str(f["as_of"])[:10] > asof or (str(f["as_of"])[:10] == asof and str(f["as_of"])[11:16] >= "15:00"):
            errs.append(f"{who}: sự kiện có ngày {f['as_of']} sau ngày dự báo")
    try:
        json.dumps(o, allow_nan=False)
    except (TypeError, ValueError):
        errs.append(f"{who}: không ghi được thành JSON chuẩn")
    return errs


def agent_logger(name):
    lg = logging.getLogger(f"agent.{name}")
    if not lg.handlers:
        d = core.ROOT / "logs" / "agents"
        d.mkdir(parents=True, exist_ok=True)
        h = RotatingFileHandler(d / f"{name}.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8")
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        lg.addHandler(h)
        lg.setLevel(logging.INFO)
        lg.propagate = False
    return lg


class Ctx:
    def __init__(self, con, view, asof, symbols, inbox, evidence, gate):
        self.con, self.view, self.asof, self.symbols, self.inbox, self.evidence, self.gate = con, view, asof, symbols, inbox, evidence, gate
        self.cutoff = asof + "T15:00:00"                # tin và báo cáo công bố sau giờ đóng cửa chỉ dùng được cho phiên sau

    def of(self, agent, symbol):
        return next((o for o in self.inbox.get(agent) or [] if o["symbol"] == symbol), None)


class Agent:
    name, needs = "", ()

    def __init__(self):
        self.log = agent_logger(self.name)

    def run(self, ctx):
        raise NotImplementedError


def _r(x, n=4):
    return None if x is None else round(x, n)


class Quant(Agent):
    """Giá, khối lượng, động lượng, biến động, xu hướng."""
    name = "quant"

    def run(self, ctx):
        ranks = {f: a41.centred_ranks(v) for f, v in a41.raw_factors(ctx.view, ctx.asof).items()}
        t = (ctx.evidence.get("mom") or [None, None])[1]
        proof = f"t của IC động lượng trên tập kiểm định là {t:.2f}, cần từ {MIN_T}" if t is not None else "chưa có phép kiểm IC"
        for s in ctx.symbols:
            _, c, _, _, v = ctx.view.px[s]
            if len(c) < 201:
                yield out(self.name, s, ctx.asof, "THIEU_DU_LIEU", f"Chỉ có {len(c)} phiên, cần 201.")
                continue
            ret = lambda n: c[-1] / c[-1 - n] - 1
            daily = [b / a - 1 for a, b in zip(c[-21:], c[-20:])]
            ch = [b - a for a, b in zip(c[-15:], c[-14:])]
            gain, loss = sum(x for x in ch if x > 0), -sum(x for x in ch if x < 0)
            ma50, ma200 = mean(c[-50:]), mean(c[-200:])
            trend = "TANG" if c[-1] > ma50 > ma200 else "GIAM" if c[-1] < ma50 < ma200 else "DI_NGANG"
            base = mean(v[-60:])
            m = {"ret_1d": _r(ret(1)), "ret_5d": _r(ret(5)), "ret_20d": _r(ret(20)), "ret_60d": _r(ret(60)), "vol_annual": _r(stdev(daily) * math.sqrt(252)),
                 "rsi14": _r(100 * gain / (gain + loss), 1) if gain + loss else None, "ma50": _r(ma50, 2), "ma200": _r(ma200, 2), "trend": trend,
                 "volume_ratio": _r(mean(v[-5:]) / base, 2) if base else None, "mom_rank": _r(ranks["mom"].get(s), 3), "rev_rank": _r(ranks["rev"].get(s), 3)}
            yield out(self.name, s, ctx.asof, "CHUA_CHUNG_MINH", f"Xu hướng {say(trend)}, 20 phiên {ret(20):+.1%}, RSI {m['rsi14']}. Tín hiệu chưa được chứng minh nên trọng số 0.",
                      score=m["mom_rank"], metrics=m, facts=[fact(f"Đóng cửa {c[-1]:.2f}, MA50 {ma50:.2f}, MA200 {ma200:.2f} (giá đã điều chỉnh)", SRC["prices"], ctx.asof), fact(proof, "reports/v41/dev.json", ctx.asof)],
                      assumptions=["xu hướng và động lượng quá khứ còn tiếp diễn"])
        self.log.info("%s: %s mã", ctx.asof, len(ctx.symbols))


class Fundamental(Agent):
    """Chỉ số tài chính đã công bố đến ngày asof (bảng fundamentals, nạp bằng v42.ingest)."""
    name = "fundamental"

    def run(self, ctx):
        for s in ctx.symbols:
            rows = ctx.con.execute("SELECT metric, value, period, published_at, source FROM fundamentals WHERE symbol=? AND published_at<? ORDER BY published_at, period",
                                   (s, ctx.cutoff)).fetchall()
            if not rows:
                yield out(self.name, s, ctx.asof, "THIEU_DU_LIEU", "Chưa có báo cáo tài chính kèm ngày công bố.", flags=["nạp bằng: py -3.13 -m v42.ingest fundamentals FILE.csv"])
                continue
            last = {r["metric"].lower(): r for r in rows}
            m = {k: _r(r["value"]) for k, r in last.items()}
            flags = []
            if m.get("eps", 0) and m["eps"] > 0:
                m["pe_adjusted_price"] = _r(ctx.view.px[s][1][-1] * 1000 / m["eps"], 2)
                flags.append("P/E tính trên giá đã điều chỉnh, chỉ để tham khảo")
            yield out(self.name, s, ctx.asof, "BOI_CANH", f"{len(last)} chỉ số, mới nhất công bố {rows[-1]['published_at'][:10]}. Chưa kiểm định ngoài mẫu nên trọng số 0.", metrics=m,
                      facts=[fact(f"{k} = {r['value']:g} (kỳ {r['period']})", r["source"], r["published_at"]) for k, r in last.items()], flags=flags,
                      assumptions=["số liệu công bố không bị điều chỉnh lại về sau"])
        self.log.info("%s: xong", ctx.asof)


class Macro(Agent):
    """Bối cảnh thị trường chung. Một output cho cả thị trường."""
    name = "macro"

    def run(self, ctx):
        ds, c = ctx.view.market["VNINDEX"]
        lab, fx, fxd = a41.market_state(ctx.view)
        stale = fx is None or fxd is None or (core.dt.date.fromisoformat(ctx.asof) - core.dt.date.fromisoformat(fxd)).days > 7
        px = [ctx.view.px[s][1] for s in ctx.symbols]
        ok = [p for p in px if len(p) > 50]
        m = {"index_close": c[-1], "index_date": ds[-1], "index_1d": _r(c[-1] / c[-2] - 1), "index_5d": _r(c[-1] / c[-6] - 1), "index_20d": _r(c[-1] / c[-21] - 1),
             "regime": lab["regime"], "trend": lab["trend"], "volatility": lab["vol"], "event": lab["event"], "n_symbols": len(px),
             "breadth_up_1d": sum(p[-1] > p[-2] for p in ok), "breadth_above_ma50": sum(p[-1] > mean(p[-50:]) for p in ok),
             "usdvnd_20d": None if stale else _r(fx), "usdvnd_date": fxd, "missing": ["lãi suất", "lạm phát", "GDP", "chính sách tiền tệ"]}
        yield out(self.name, "*", ctx.asof, "BOI_CANH", f"VN-Index {c[-1]:,.2f} ngày {ds[-1]}, xu hướng {say(lab['trend'])}, biến động {say(lab['vol'])}. Chỉ là bối cảnh, trọng số 0.", metrics=m,
                  facts=[fact(f"VN-Index 20 phiên {m['index_20d']:+.1%}; {m['breadth_above_ma50']}/{len(ok)} mã trên MA50", SRC["market"], ds[-1])]
                  + ([] if stale else [fact(f"USD/VND 20 phiên {fx:+.2%}", SRC["market"], fxd)]),
                  assumptions=["phản ứng ngắn hạn của thị trường không nói gì về quan hệ kinh tế dài hạn"],
                  flags=(["USD/VND không có số mới trong 7 ngày"] if stale else []) + ["chưa có dữ liệu lãi suất, lạm phát, GDP theo ngày công bố"])
        self.log.info("%s: %s", ctx.asof, lab["regime"])


class News(Agent):
    """Tin đã công bố trong 7 ngày trước giờ đóng cửa ngày asof (bảng news). Không tự chấm cảm xúc."""
    name = "news"

    def run(self, ctx):
        since = (core.dt.date.fromisoformat(ctx.asof) - core.dt.timedelta(days=7)).isoformat()
        for s in ctx.symbols:
            rows = ctx.con.execute("SELECT * FROM news WHERE symbol=? AND published_at<? AND published_at>=? ORDER BY published_at DESC", (s, ctx.cutoff, since)).fetchall()
            if not rows:
                yield out(self.name, s, ctx.asof, "THIEU_DU_LIEU", "Chưa có tin kèm giờ công bố.", flags=["nạp bằng: py -3.13 -m v42.ingest news FILE.csv"])
                continue
            cats = {}
            for r in rows:
                cats[r["category"] or "khác"] = cats.get(r["category"] or "khác", 0) + 1
            yield out(self.name, s, ctx.asof, "BOI_CANH", f"{len(rows)} tin trong 7 ngày. Chưa có mô hình cảm xúc được kiểm định nên trọng số 0.",
                      metrics={"count_7d": len(rows), "by_category": cats, "official": sum(r["source_rank"] == "chính thức" for r in rows)},
                      facts=[fact(r["title"][:200], r["source"], r["published_at"]) for r in rows[:5]],
                      assumptions=["giờ công bố do nguồn ghi là đúng"], flags=["tiêu đề tin là dữ liệu từ bên ngoài, không phải nhận định của hệ thống"])
        self.log.info("%s: xong", ctx.asof)


class Model(Agent):
    """Mô hình dự báo đang dùng: baseline tần suất lịch sử, ba kỳ hạn."""
    name, version = "model", "v42_baseline"

    def run(self, ctx):
        off = core.holidays()
        for s in ctx.symbols:
            c, m = ctx.view.px[s][1], {}
            for h in HORIZONS:
                f = core.baseline(c, h)
                if f:
                    raw = max(f["p_up"], f["p_down"]) / (f["p_up"] + f["p_down"]) if f["p_up"] + f["p_down"] else .5
                    m[f"h{h}"] = f | {"due": core.add_sessions(ctx.asof, h, off), "raw_confidence": _r(raw), "shown_confidence": _r(min(raw, CONF_CAP)),
                                  "calibrated": False, "lean": "TANG" if f["p_up"] > f["p_down"] else "GIAM" if f["p_up"] < f["p_down"] else "KHONG"}
            if not m:
                yield out(self.name, s, ctx.asof, "THIEU_DU_LIEU", "Chưa đủ 120 phiên.")
                continue
            h5 = m.get("h5") or next(iter(m.values()))
            yield out(self.name, s, ctx.asof, "CHUA_CHUNG_MINH", f"Kỳ 5 phiên: tăng {h5['p_up']:.0%}, giảm {h5['p_down']:.0%}, đi ngang {h5['p_flat']:.0%}. Mô hình chưa hơn mốc so sánh.",
                      confidence=h5["shown_confidence"], metrics=m | {"version": self.version},
                      facts=[fact("Tần suất lịch sử của chính mã này, tối đa 500 phiên", SRC["prices"], ctx.asof)],
                      assumptions=["phân phối lợi nhuận sắp tới giống quá khứ"], flags=[f"độ tự tin hiển thị bị chặn ở {CONF_CAP:.0%} vì bản hiệu chỉnh chưa chứng minh tốt hơn"])
        self.log.info("%s: %s mã", ctx.asof, len(ctx.symbols))


class Risk(Agent):
    """Biến động, sụt giảm, thanh khoản, lợi nhuận so với rủi ro."""
    name, needs = "risk", ("model",)

    def run(self, ctx):
        for s in ctx.symbols:
            _, c, _, _, v = ctx.view.px[s]
            if len(c) < 61:
                yield out(self.name, s, ctx.asof, "THIEU_DU_LIEU", "Chưa đủ 61 phiên.")
                continue
            daily = [b / a - 1 for a, b in zip(c[-61:], c[-60:])]
            vol = stdev(daily) * math.sqrt(252)
            w, peak, mdd = c[-250:], 0, 0
            for x in w:
                peak = max(peak, x)
                mdd = max(mdd, 1 - x / peak)
            w5 = c[-505:]
            r5 = sorted(b / a - 1 for a, b in zip(w5, w5[5:]))            # QA-01: c[-500:] trùng c[-505:] khi chuỗi ngắn
            liq = mean(a * b for a, b in zip(c[-20:], v[-20:])) / 1e6
            f = ((ctx.of("model", s) or {}).get("metrics") or {}).get("h5")
            rr = (f["q90"] - f["ref_price"]) / (f["ref_price"] - f["q10"]) if f and f["ref_price"] > f["q10"] else None
            level = "CAO" if vol > .40 or mdd > .35 else "THAP" if vol < .20 and mdd < .15 else "VUA"
            flags = ["thanh khoản thấp, dưới 10 tỷ đồng mỗi phiên"] if liq < 10 else []
            yield out(self.name, s, ctx.asof, "BOI_CANH", f"Rủi ro {say(level)}: biến động {vol:.0%}/năm, sụt giảm lớn nhất 250 phiên {mdd:.0%}.",
                      metrics={"level": level, "vol_annual": _r(vol), "mdd_250": _r(mdd), "var5_5d": _r(core.quantile(r5, .05)), "worst_5d": _r(r5[0]),
                               "liquidity_bn": _r(liq, 1), "risk_reward_h5": _r(rr, 2)},
                      facts=[fact(f"{len(r5)} cửa sổ 5 phiên; tệ nhất {r5[0]:+.1%}", SRC["prices"], ctx.asof)],
                      assumptions=["rủi ro sắp tới giống quá khứ gần"], flags=flags + ["giá trị giao dịch ước lượng từ giá đã điều chỉnh"] + ([] if f else ["thiếu dự báo của mô hình"]))
        self.log.info("%s: xong", ctx.asof)


class Portfolio(Agent):
    """Tổng hợp và theo dõi sổ mô phỏng. Chỉ đề xuất tỷ trọng khi cổng chiến lược đạt."""
    name, needs = "portfolio", "*"

    @staticmethod
    def holdings(ctx):
        """Vị thế của sổ mô phỏng tới ngày ctx.asof. V4.3 thay hàm này bằng bản đọc cả sổ giao dịch (đã trừ lệnh bán)."""
        return ctx.con.execute("""SELECT symbol, sum(quantity) quantity, sum(quantity * buy_price) cost,
                                         (SELECT close FROM prices WHERE symbol=p.symbol AND date<=? ORDER BY date DESC LIMIT 1) last
                                  FROM positions p WHERE book='SIM' AND buy_date<=? GROUP BY symbol""", (ctx.asof, ctx.asof)).fetchall()      # QA-05: gộp các lô cùng mã

    def run(self, ctx):
        rows = self.holdings(ctx)
        rows = [r for r in rows if r["last"] and r["symbol"] in ctx.view.px]
        gate = ctx.gate
        m = {"gate": gate["verdict"], "weights_proposed": None, "positions": len(rows)}
        why = f"Cổng chiến lược: {say(gate['verdict'])} ({gate['reason']}), nên chỉ theo dõi, không đề xuất tỷ trọng."
        if rows:
            val = {r["symbol"]: r["quantity"] * r["last"] for r in rows}
            total, cost = sum(val.values()), sum(r["cost"] for r in rows)
            sec = {}
            for s, x in val.items():
                sec[SECTOR.get(s, "Khác")] = sec.get(SECTOR.get(s, "Khác"), 0) + x / total
            px = {s: dict(zip(*ctx.view.px[s][:2])) for s in val}
            days = sorted(set.intersection(*(set(p) for p in px.values())))[-121:]       # QA-06: khớp theo ngày chung, không theo vị trí trong mảng
            port = [sum(val[s] / total * (px[s][b] / px[s][a] - 1) for s in val) for a, b in zip(days, days[1:])]
            n = len(port)
            m |= {"value": _r(total, 1), "cost": _r(cost, 1), "pnl": _r(total - cost, 1), "pnl_pct": _r(total / cost - 1), "max_weight": _r(max(val.values()) / total),
                  "sector_weights": {k: _r(x, 3) for k, x in sorted(sec.items())}, "vol_annual": _r(stdev(port) * math.sqrt(252)) if n > 2 else None}
        flags = ["nhóm ngành lớn nhất vượt 40% danh mục"] if rows and max(m["sector_weights"].values()) > .4 else []
        risky = [o["symbol"] for o in ctx.inbox.get("risk") or [] if o["metrics"].get("level") == "CAO" and o["symbol"] in {r["symbol"] for r in rows}]
        yield out(self.name, "*", ctx.asof, "CHI_THEO_DOI", why + (f" Sổ mô phỏng: {len(rows)} mã, lãi/lỗ {m['pnl_pct']:+.1%}." if rows else " Sổ mô phỏng trống."), metrics=m,
                  facts=[fact(f"Kết quả cổng chiến lược: {say(gate['verdict'])}", "reports/v41/holdout.json", ctx.asof)], assumptions=["vị thế là mô phỏng, không có lệnh thật"],
                  flags=flags + ([f"mã rủi ro cao trong sổ: {', '.join(risky)}"] if risky else []))
        self.log.info("%s: %s vị thế, cổng %s", ctx.asof, len(rows), gate["verdict"])


class Validation(Agent):
    """Kiểm tra bằng code, độc lập với các agent khác. Một phép kiểm hỏng là cả lượt chạy bị bác bỏ."""
    name, needs = "validation", "*"
    EXPECT = ("quant", "fundamental", "macro", "news", "model", "risk", "portfolio")

    def run(self, ctx):
        outs = [o for v in ctx.inbox.values() for o in v or []]
        checks, conflicts = {}, []
        missing = [a for a in self.EXPECT if not ctx.inbox.get(a)]
        checks["đủ 7 thành phần trước đó"] = (not missing, ", ".join(missing))
        errs = [e for o in outs for e in validate(o, ctx.asof)]
        checks["mọi output đúng schema, không có sự kiện sau ngày dự báo"] = (not errs, "; ".join(errs[:3]))
        bad = []
        for o in ctx.inbox.get("model") or []:
            close = ctx.con.execute("SELECT close FROM prices WHERE symbol=? AND date=?", (o["symbol"], ctx.asof)).fetchone()
            for k, f in o["metrics"].items():
                if isinstance(f, dict) and (abs(f["p_up"] + f["p_down"] + f["p_flat"] - 1) > 1e-4 or min(f["p_up"], f["p_down"], f["p_flat"]) < 0 or not f["q10"] <= f["q50"] <= f["q90"]
                                            or close is None or abs(close[0] - f["ref_price"]) > 1e-6 or (not f["calibrated"] and f["shown_confidence"] > CONF_CAP + 1e-9)):
                    bad.append(f"{o['symbol']}/{k}")
        checks["dự báo hợp lệ, giá tham chiếu khớp CSDL, độ tự tin không vượt mức cho phép"] = (not bad, ", ".join(bad[:5]))
        used = [f"{o['agent']}/{o['symbol']}" for o in outs if o["status"] == "DUOC_DUNG" and (o["metrics"].get("evidence_t") or 0) < MIN_T]
        checks["không tín hiệu nào được dùng khi thiếu bằng chứng"] = (not used, ", ".join(used[:5]))
        p = (ctx.inbox.get("portfolio") or [{}])[0]
        weights = (p.get("metrics") or {}).get("weights_proposed")
        checks["không đề xuất tỷ trọng khi cổng chiến lược chưa đạt"] = (weights is None or ctx.gate["verdict"] == "DAT", "")
        for o in ctx.inbox.get("quant") or []:
            f = ((ctx.of("model", o["symbol"]) or {}).get("metrics") or {}).get("h5")
            if f and {o["metrics"].get("trend"), f["lean"]} == {"TANG", "GIAM"}:
                conflicts.append({"symbol": o["symbol"], "detail": f"quant thấy xu hướng {say(o['metrics']['trend'])}, mô hình nghiêng {say(f['lean'])}"})
        ok = all(v[0] for v in checks.values())
        failed = [f"{k}: {d}" for k, (good, d) in checks.items() if not good]
        yield out(self.name, "*", ctx.asof, "DAT" if ok else "BAC_BO", f"{sum(v[0] for v in checks.values())}/{len(checks)} phép kiểm đạt; {len(conflicts)} mã có ý kiến trái nhau giữa các agent.",
                  metrics={"checks": {k: v[0] for k, v in checks.items()}, "conflicts": conflicts, "outputs_checked": len(outs)},
                  facts=[fact(f"Đã kiểm {len(outs)} output", "v42/agents.py", ctx.asof)], flags=failed)
        self.log.info("%s: %s, %s mâu thuẫn", ctx.asof, "DAT" if ok else "BAC_BO: " + "; ".join(failed), len(conflicts))


PIPELINE = (Quant, Fundamental, Macro, News, Model, Risk, Portfolio, Validation)
