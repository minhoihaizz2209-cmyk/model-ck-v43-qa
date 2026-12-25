"""Phần tính toán của các agent. Mỗi agent chỉ nhận Panel đã cắt đến ngày dự báo và trả về ý kiến độc lập, không thấy ý kiến của agent khác.

Agent không có dữ liệu theo thời điểm thì trả THIEU_DU_LIEU với trọng số 0, không ước đoán.
Phần diễn giải bằng ngôn ngữ nằm ở .claude/agents/; con số thì chỉ lấy từ đây.
"""
from statistics import mean, stdev

from .store import SECTOR, SRC
from v4 import core

sys_path_ready = core.fe                                # v4.core đã thêm tools/quant vào sys.path
import regime as rg  # noqa: E402

FACTORS = {"mom": "quant-research", "rev": "quant-research", "volume": "quant-research", "lowvol": "risk-management", "sector": "industry-research"}
ASSUME = {"mom": "mã tăng tương đối mạnh sẽ còn mạnh hơn", "rev": "biến động 5 phiên sẽ đảo lại một phần", "volume": "khối lượng tăng xác nhận hướng giá",
          "lowvol": "mã ít biến động cho lợi nhuận tốt hơn so với rủi ro", "sector": "ngành mạnh kéo mã trong ngành"}


def _ret(c, a, b=0):
    return c[-1 - b] / c[-1 - a] - 1


def raw_factors(view, day):
    """{yếu tố: {mã: giá trị}} tại ngày day."""
    out = {k: {} for k in FACTORS}
    live = {s: t for s, t in view.px.items() if len(t[0]) >= core.MIN_SESSIONS and t[0][-1] == day}
    r20 = {s: _ret(t[1], 20) for s, t in live.items()}
    groups = {}
    for s, x in r20.items():
        if s in SECTOR:
            groups.setdefault(SECTOR[s], []).append(x)
    market = mean(r20.values()) if r20 else 0
    for s, (_, c, _, _, v) in live.items():
        rets = [b / a - 1 for a, b in zip(c[-61:], c[-60:])]
        sd = stdev(rets) or 1e-9
        out["mom"][s] = _ret(c, 60, 5) / sd
        out["rev"][s] = -_ret(c, 5) / sd
        out["lowvol"][s] = -sd
        base = mean(v[-60:])
        if base > 0:
            out["volume"][s] = (mean(v[-5:]) / base - 1) * (1 if _ret(c, 5) > 0 else -1)
        g = groups.get(SECTOR.get(s), [])
        if len(g) >= 3:
            out["sector"][s] = mean(g) - market
    return out


def centred_ranks(values):
    """Hạng phần trăm trừ 0,5, trong khoảng -0,5 đến 0,5."""
    if len(values) < 5:
        return {}
    keys = list(values)
    r = core.fe.ranks([values[k] for k in keys])
    return {k: x / (len(keys) - 1) - .5 for k, x in zip(keys, r)}


def market_state(view):
    """Nhãn trạng thái VN-Index tại ngày cuối của view, và thay đổi USD/VND 20 phiên."""
    ds = view.market["VNINDEX"][0]
    if not view.labels:                                # regime.label chỉ nhìn về quá khứ nên tính một lần cho cả chuỗi; NoLookAhead kiểm lại điều này
        first = min(t[0][0] for t in view.px.values() if t[0])
        start = max(0, sum(d < first for d in view.full_index[0]) - 400)
        view.labels.update(zip(view.full_index[0][start:], rg.label(view.full_index[1][start:])))
    fx = view.market["USDVND"][1]
    return view.labels[ds[-1]], (_ret(fx, 20) if len(fx) > 20 else None), (view.market["USDVND"][0] or [None])[-1]


def opinions(view, day, sym, ranks, weights, probs, checks):
    """Ý kiến của cả 9 agent cho một mã: (agent, trạng thái, điểm, trọng số, bằng chứng, giả định, nguồn)."""
    out = []
    ds, c, *_ = view.px[sym]
    for f, agent in FACTORS.items():
        s = ranks[f].get(sym)
        w = weights.get(f, 0.0)
        out.append((f"{agent}/{f}", "THIEU_DU_LIEU" if s is None else "DUOC_DUNG" if w > 0 else "CHUA_CHUNG_MINH", s, w,
                    "không đủ mã cùng ngành" if s is None else f"hạng {s + .5:.0%} trong ngày", ASSUME[f], SRC["prices"]))
    lab, fx, fxd = market_state(view)
    stale = fxd is None or (core.dt.date.fromisoformat(day) - core.dt.date.fromisoformat(fxd)).days > 7
    out.append(("macro-research", "THIEU_DU_LIEU" if stale else "BOI_CANH", None, 0.0,
                f"VN-Index: {lab['regime']}; " + ("USD/VND không có số mới" if stale else f"USD/VND 20 phiên {fx:+.2%}, đến {fxd}"),
                "chỉ là bối cảnh; lãi suất, lạm phát, GDP chưa có dữ liệu theo ngày công bố", SRC["market"]))
    none = "chưa có nguồn kèm thời điểm công bố"
    out.append(("news-intelligence", "THIEU_DU_LIEU", None, 0.0, none, "không suy đoán tin tức từ giá", "-"))
    out.append(("fundamental-analysis", "THIEU_DU_LIEU", None, 0.0, none, "không dùng báo cáo tài chính công bố sau ngày dự báo", "-"))
    out.append(("data-quality", "DAT" if ds[-1] == day else "BAC_BO", None, 0.0, f"{len(c)} phiên, mới nhất {ds[-1]}", "giá đã điều chỉnh về sau", SRC["prices"]))
    bad = [k for k, ok in checks.items() if not ok]
    out.append(("model-auditor", "BAC_BO" if bad else "DAT", None, 0.0, "; ".join(bad) if bad else f"{len(checks)} phép kiểm đạt, P(tăng) {probs[0]:.0%}",
                "kiểm bằng code, không dựa vào lời của agent khác", "v41/agents.py"))
    return out


def audit(view, day, p, weights, evidence):
    """Phép kiểm bắt buộc trước khi phát hành. Sai một mục là dự báo bị bác bỏ."""
    latest = max([t[0][-1] for t in view.px.values() if t[0]] + [t[0][-1] for t in view.market.values() if t[0]])
    conf = max(p[0], p[1]) / (p[0] + p[1]) if p[0] + p[1] else .5
    return {"không có dữ liệu sau ngày dự báo": latest <= day, "xác suất hợp lệ": min(p) >= 0 and abs(sum(p) - 1) < 1e-6,
            "mọi trọng số đều có bằng chứng IC": all(w <= 0 or evidence.get(f, (0, 0))[1] >= 2.58 for f, w in weights.items()),
            "độ tự tin không vượt 80% khi chưa chứng minh": conf <= .8}
