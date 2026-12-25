"""Cập nhật trí nhớ sau khi có kết quả: python -m v41.learn

- Từng dự báo và kết quả (trí nhớ sự kiện) nằm trong replay_forecast và replay_outcome, đã khóa.
- ERROR: loại sai lặp lại. Chỉ DA_KIEM_CHUNG khi đủ 30 lần, 8 tuần, ở CẢ tập kiểm định lẫn tập khóa.
- SEMANTIC: điều thí nghiệm đã cho thấy, kể cả "không có tác dụng".
- PROCEDURAL: phiên bản (băm) của skill và agent đang dùng.
Không mục nào tự đổi mô hình. Muốn đổi thì phải qua một thí nghiệm mới trên dữ liệu mới.
"""
import hashlib
import json
import sys
from collections import defaultdict

from . import store
from .experiment import OUT
from v4 import core

fe = core.fe


def rows_of(con, part, model="v41_agents"):
    q = """SELECT f.*, o.realized FROM replay_forecast f JOIN replay_outcome o USING (protocol, symbol, asof) WHERE model=? AND protocol='CAL7' AND part=?"""
    return [{"id": f"{r['symbol']}:{r['asof']}", "symbol": r["symbol"], "model": model, "date": r["asof"], "h": 5, "ref": r["ref"], "band": r["band"],
             "p": (r["p_up"], r["p_down"], r["p_flat"]), "q": (r["q10"], r["q50"], r["q90"]), "score": r["score"], "regime": r["regime"],
             "sector": store.SECTOR.get(r["symbol"], "Khác"), "signal": None, "warn": False, "due": r["due"], "real": r["realized"], "invalid": False}
            for r in con.execute(q, (model, part))]


def update(con, dev):
    last = {(r["kind"], r["key"]): r for r in con.execute("SELECT * FROM memory ORDER BY version")}

    def put(kind, key, content, *rest):
        old = last.get((kind, key))
        if old is None or old["content"] != content:    # nội dung không đổi thì không tạo phiên bản mới
            store.remember(con, kind, key, content, *rest)
            return 1
        return 0

    made, stats, flags = 0, {}, {}
    for part in ("val", "test"):
        rows = rows_of(con, part)
        scored, misses = fe.classify_misses(rows)
        g = defaultdict(set)
        cnt = defaultdict(int)
        for r, _, _, c in misses:
            g[c].add(r["date"])
            cnt[c] += 1
        stats[part] = {c: (cnt[c], len(g[c]), cnt[c] / max(1, len(scored))) for c in cnt}
        flags[part] = {x.split(":")[0].lstrip("- ") for x in fe.build_autopsy(rows)[3]}
    for c, text in fe.CAUSES.items():
        (n1, w1, s1), (n2, w2, s2) = (stats[p].get(c, (0, 0, 0)) for p in ("val", "test"))
        if n1 + n2:
            ok = min(n1, n2) >= 30 and min(w1, w2) >= 8
            made += put("ERROR", c, f"{text}. Tỷ lệ trên mọi dự báo: kiểm định {s1:.1%}, tập khóa {s2:.1%}.", {"val": [n1, w1], "test": [n2, w2]},
                        "classify_misses, v41_agents, CAL7", "cao" if ok else "thấp", "DA_KIEM_CHUNG" if ok else "DE_XUAT", n1 + n2, w1 + w2)
    for f in sorted(flags["val"] | flags["test"]):
        both = f in flags["val"] and f in flags["test"]
        made += put("ERROR", f"nhóm {f}", "Sai nhiều hơn mức chung ở " + ("cả hai tập" if both else "chỉ một tập, có thể do may rủi") + ".",
                    {p: f in flags[p] for p in flags}, "build_autopsy, đã hiệu chỉnh nhiều phép thử", "trung bình" if both else "thấp", "DE_XUAT")
    for t in (t for t in dev["trials"] if t["decision"] != "HUY"):
        good = t["decision"] == "GIU"
        made += put("SEMANTIC", f"{t['id']} {t['change']}", f"{'Có' if good else 'Chưa thấy'} cải thiện so với {t['base']}: chênh Brier {t['brier_gap']:+.5f} "
                    f"(khoảng 99%: {t['ci99_low']:+.5f} đến {t['ci99_high']:+.5f}).", t, "reports/v41/dev.json, tập kiểm định", "trung bình",
                    "DA_KIEM_CHUNG" if good else "BAC_BO", t["n"], t["weeks"])
    for f in sorted([*core.ROOT.glob(".agents/skills/*/SKILL.md"), *core.ROOT.glob(".claude/agents/*.md")]):
        name = f.parent.name if f.name == "SKILL.md" else f.stem
        rel = f.relative_to(core.ROOT).as_posix()
        made += put("PROCEDURAL", name, f"sha256 {hashlib.sha256(f.read_bytes()).hexdigest()[:16]}", {"file": rel}, rel, "trung bình", "DE_XUAT")
    return made


def knowledge_context(query, symbols=None, k=4, asof=None, max_chars=2400):
    """Context loader for the V5 knowledge vault: the news cards most relevant to a query and symbols (hybrid BM25 + vector search).

    Returns "" when the vault has not been built yet. Read-only; it never changes memory or the model.
    """
    from pathlib import Path

    from knowledge.rag_index import RagIndex
    from orchestrator import settings
    cfg = settings.load()
    path = Path(cfg["resolved"]["state_db"]).parent / "rag_index.db"
    if not path.exists():
        return ""
    rag = RagIndex(path)
    try:
        return rag.context_for(query, list(symbols) if symbols else None, k, str(asof or settings.now().date()), max_chars)
    finally:
        rag.close()


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    con = store.open_db()
    print(f"Đã thêm {update(con, json.loads((OUT / 'dev.json').read_text(encoding='utf-8')))} mục trí nhớ.")
    for r in con.execute("SELECT kind, status, count(*) n FROM memory GROUP BY 1, 2"):
        print(" ", *r)
    ctx = knowledge_context("thị trường chứng khoán lãi suất tỷ giá")
    print("Kho tri thức V5:", f"{ctx.count(chr(10) + chr(10)) + 1} thẻ liên quan nhất" if ctx else "chưa có thẻ nào (tác vụ news_learn chưa chạy)")


if __name__ == "__main__":
    main()
