"""Daily news learner (morning and evening, every day of the week).

Tier 0 (no tokens): fetch feeds, strip boilerplate, de-duplicate, cluster, rank, truncate, save the raw batch to the vault inbox.
Tier 1 (one call per run): distil the ranked clusters into knowledge cards. Without a model the cards are extractive and labelled as such.
Overload: a digest larger than MAX_TIER1_TOKENS_PER_RUN is not trimmed silently; it is packed for Tier 2, a HANDOFF is written and the job escalates.
"""
import datetime as dt
import hashlib
import json
import re

from orchestrator.outcomes import Deferred
from v41.store import SECTOR
from v43.news import plain

from . import llm as llm_mod
from . import news_fetcher as nf

POSITIVE = ("tang", "tang truong", "ky luc", "lai", "phuc hoi", "khoi sac", "but pha", "vuot", "ho tro", "noi long", "ha lai suat", "giai ngan", "mua rong", "nang hang", "surge", "gain", "rally", "cut rates", "beat")
NEGATIVE = ("giam", "lo", "sut", "lao doc", "ban thao", "ban rong", "that chat", "tang lai suat", "lam phat", "no xau", "xu phat", "khoi to", "dinh chi", "rui ro", "fall", "drop", "slump", "hike", "miss", "default")
MACRO = ("lai suat", "ty gia", "lam phat", "cpi", "gdp", "fed", "nhnn", "ngan hang nha nuoc", "tin dung", "trai phieu", "xuat khau", "nhap khau", "fdi", "vi mo", "thue quan", "tariff", "inflation", "interest rate", "central bank")
PROMPT = """Bạn là chuyên viên phân tích chứng khoán Việt Nam. Dưới đây là {n} cụm tin đã được lọc trùng và rút gọn.
Với MỖI cụm, trả về một phần tử JSON. Chỉ dùng thông tin có trong tin; không biết thì ghi null. Không bịa số liệu.
Trả về DUY NHẤT một mảng JSON, mỗi phần tử có đúng các khóa:
"cluster" (số thứ tự cụm), "title" (tiêu đề ngắn tiếng Việt), "key_facts" (mảng 2-4 ý, tiếng Việt), "sectors" (mảng ngành Việt Nam bị ảnh hưởng),
"tickers" (mảng mã cổ phiếu, chỉ chọn trong danh sách: {symbols}), "transmission" (cơ chế truyền dẫn vĩ mô tới thị trường Việt Nam, 1-2 câu),
"invalidation" (điều kiện khiến nhận định này sai), "sentiment" (số từ -1 đến 1), "confidence" (số từ 0 đến 1), "novelty" (số từ 0 đến 1), "horizon" ("days", "weeks" hoặc "months").

{digest}"""


def find_tickers(text, symbols):
    return sorted({s for s in re.findall(r"\b[A-Z][A-Z0-9]{2}\b", text) if s in symbols})


def lexicon_sentiment(text):
    folded = " " + plain(text) + " "
    pos, neg = sum(folded.count(f" {w} ") for w in POSITIVE), sum(folded.count(f" {w} ") for w in NEGATIVE)
    return round((pos - neg) / (pos + neg), 2) if pos + neg else 0.0


def section_of(tickers, text, category):
    folded = plain(text + " " + category)
    if tickers:
        return "tickers"
    if any(w in folded for w in MACRO):
        return "macro"
    if any(plain(sec) in folded for sec in set(SECTOR.values())):
        return "sectors"
    return "general_news"


def market_relevant(items, symbols):
    """A cluster earns Tier-1 attention only when it names a known ticker or uses macro vocabulary."""
    text = " ".join(a.text for a in items)
    return bool(find_tickers(text, symbols)) or any(w in plain(text) for w in MACRO)


def rank_clusters(clusters, symbols, now):
    """Most market-relevant first: named tickers, macro vocabulary, number of sources, freshness."""
    def score(items):
        text = " ".join(a.text for a in items)
        age_h = max(0.0, (now - dt.datetime.fromisoformat(max(a.published_at for a in items))).total_seconds() / 3600)
        return 3 * bool(find_tickers(text, symbols)) + 2 * any(w in plain(text) for w in MACRO) + min(len({a.source for a in items}), 3) + 1 / (1 + age_h / 24)
    return sorted(clusters, key=score, reverse=True)


def digest_of(clusters, max_chars):
    """Compressed digest handed to Tier 1: per cluster the lead title plus a truncated summary and the list of sources."""
    parts = []
    for i, items in enumerate(clusters, 1):
        lead = items[0]
        parts.append(f"[Cụm {i}] {lead.title}\nNguồn: {', '.join(sorted({a.source for a in items}))} | {lead.published_at}\n{lead.summary[:max_chars]}")
    return "\n\n".join(parts)


def extractive_card(items, symbols):
    """Deterministic fallback with no model: first sentences as facts, tickers by exact match, lexicon sentiment. Marked as offline output."""
    lead, text = items[0], " ".join(a.text for a in items)
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", lead.summary) if len(s.strip()) > 20][:3]
    tickers = find_tickers(text, symbols)
    return {"title": lead.title, "key_facts": sentences or [lead.title], "sectors": sorted({SECTOR[t] for t in tickers if t in SECTOR}), "tickers": tickers,
            "transmission": None, "invalidation": None, "sentiment": lexicon_sentiment(text), "confidence": 0.3, "novelty": None, "horizon": "days", "method": "extractive_offline"}


def clean_card(raw, items, symbols):
    """Validate one model-written card; anything malformed falls back to the extractive card for that cluster."""
    try:
        num = lambda v, lo, hi: None if v is None else min(hi, max(lo, float(v)))
        card = {"title": str(raw["title"])[:200], "key_facts": [str(x)[:400] for x in raw["key_facts"]][:4], "sectors": [str(x)[:60] for x in raw.get("sectors") or []][:6],
                "tickers": sorted({t for t in raw.get("tickers") or [] if t in symbols}), "transmission": raw.get("transmission"), "invalidation": raw.get("invalidation"),
                "sentiment": num(raw.get("sentiment"), -1, 1) or 0.0, "confidence": num(raw.get("confidence"), 0, 1) or 0.3, "novelty": num(raw.get("novelty"), 0, 1),
                "horizon": raw.get("horizon") if raw.get("horizon") in ("days", "weeks", "months") else "days", "method": "tier1_llm"}
        if not card["title"] or not card["key_facts"]:
            raise ValueError
        return card
    except (KeyError, TypeError, ValueError):
        return extractive_card(items, symbols)


def card_markdown(card, items):
    L = [f"# {card['title']}", ""]
    if card["method"] == "extractive_offline":
        L += ["> Thẻ trích xuất tự động, KHÔNG qua mô hình ngôn ngữ: chưa có đánh giá cơ chế tác động và điều kiện vô hiệu.", ""]
    L += ["## Dữ kiện chính", ""] + [f"- {f}" for f in card["key_facts"]] + [""]
    L += ["## Ngành và mã bị ảnh hưởng", "", f"- Ngành: {', '.join(card['sectors']) or 'chưa xác định'}", f"- Mã: {', '.join(card['tickers']) or 'không nêu mã cụ thể'}", ""]
    L += ["## Cơ chế truyền dẫn vĩ mô", "", card["transmission"] or "Chưa đánh giá.", "", "## Điều kiện vô hiệu", "", card["invalidation"] or "Chưa đánh giá.", ""]
    L += [f"Mức độ mới: {card['novelty'] if card['novelty'] is not None else 'chưa chấm'} | Tâm lý: {card['sentiment']:+.2f} | Độ tin cậy: {card['confidence']:.2f}", "", "## Nguồn", ""]
    L += [f"- {a.source}, {a.published_at}: {a.title}" + (f" ({a.url})" if a.url else "") for a in items]
    return "\n".join(L)


def distill(ctx, clusters, symbols, digest):
    """One Tier-1 call for the whole batch. Returns (cards, method)."""
    if not ctx.llm.available:
        return [extractive_card(c, symbols) for c in clusters], "extractive_offline"
    try:
        reply = ctx.llm.json(PROMPT.format(n=len(clusters), symbols=", ".join(sorted(symbols)), digest=digest))
        by_no = {int(r["cluster"]): r for r in reply if isinstance(r, dict) and str(r.get("cluster", "")).isdigit()}
        return [clean_card(by_no.get(i, {}), c, symbols) for i, c in enumerate(clusters, 1)], "tier1_llm"
    except (llm_mod.LLMUnavailable, TypeError, ValueError) as e:
        ctx.notify("WARN", "Chưng cất tin bằng Tier 1 thất bại", f"Dùng thẻ trích xuất tự động cho lượt này. Lý do: {e}")
        return [extractive_card(c, symbols) for c in clusters], "extractive_offline"


def known_symbols(ctx):
    try:
        return set(ctx.market.symbols())
    except Exception:                                   # the price database is optional for news learning
        return set()


def run(ctx, slot, articles=None, opener=None):
    """One learning cycle. `articles` lets the simulation and tests supply a batch instead of going to the network."""
    cfg, now = ctx.cfg["knowledge"], ctx.now()
    symbols = set(SECTOR) | known_symbols(ctx)
    report = []
    if articles is None and ctx.env.get("AIQ_NEWS_OFFLINE_DIR"):
        articles, report = nf.read_offline(ctx.env["AIQ_NEWS_OFFLINE_DIR"], slot, cfg["max_chars_per_article"])
    if articles is None:
        feeds = nf.load_feeds(ctx.cfg["root"] + "/" + cfg["feeds_file"])
        if not feeds:
            raise Deferred("no news feeds configured in " + cfg["feeds_file"])
        articles, report = nf.fetch_all(feeds, max_chars=cfg["max_chars_per_article"], **({"opener": opener} if opener else {}))
        if not articles and all("error" in r for r in report):
            raise Deferred("every news feed failed: " + "; ".join(f"{r['source']}: {r['error']}" for r in report)[:300])
    seen = nf.SeenStore(ctx.store.con)
    fresh, dropped = nf.dedup(articles, seen, now, cfg["simhash_distance"])
    fresh = fresh[-cfg["max_articles_per_run"]:]
    out = {"fetched": len(articles), "new": len(fresh), "dropped": dropped, "feeds": report, "cards": 0, "method": None}
    if not fresh:
        return out | {"summary": f"{len(articles)} articles fetched, nothing new"}
    tag = f"{now:%H%M}"
    ctx.vault.write_text(ctx.vault.inbox_path(now, f"raw_{tag}.jsonl"), "\n".join(json.dumps(a.__dict__, ensure_ascii=False) for a in fresh) + "\n")
    ranked = rank_clusters(nf.cluster(fresh, cfg["cluster_similarity"]), symbols, now)
    priority = [c for c in ranked if market_relevant(c, symbols)]               # only these may cost Tier-1 tokens
    background = [c for c in ranked if not market_relevant(c, symbols)][:cfg["max_background_cards"]]      # general news: extractive cards, 0 tokens; the rest stays in the raw inbox
    clusters = priority + background
    digest = digest_of(priority, 400)
    need = llm_mod.estimate_tokens(digest)
    if ctx.llm.available and priority and need + 1500 > ctx.llm.run_cap:        # data overload: hand the market-relevant batch to Tier 2 instead of trimming it silently
        for a in fresh:
            seen.add(a, now)
        raise ctx.escalate(f"Khối lượng tin vượt trần Tier 1: khoảng {need:,} token cho {len(priority)} cụm tin liên quan thị trường, trần MAX_TIER1_TOKENS_PER_RUN là {ctx.llm.run_cap:,}", "knowledge", "HIGH",
                           dataset=f"- {len(fresh)} bài mới; {len(priority)} cụm liên quan thị trường, ước tính {need:,} token sau khi nén\n- Lô tin thô: `{ctx.vault.inbox_path(now, f'raw_{tag}.jsonl')}`",
                           pack={"digest.md": digest, "clusters.json": json.dumps([[a.__dict__ for a in c] for c in priority], ensure_ascii=False, indent=1)},
                           attempts=["Tier 0 đã lọc trùng, gom cụm và rút gọn; phần còn lại vẫn vượt trần token nên không gọi Tier 1."],
                           repro_cmd="python scripts/control.py run-once news_learn", verify_cmd="python scripts/control.py status")
    cards, method = distill(ctx, priority, symbols, digest) if priority else ([], "extractive_offline")
    cards += [extractive_card(c, symbols) for c in background]
    written = []
    for card, items in zip(cards, clusters):
        text = " ".join(a.text for a in items)
        section = section_of(card["tickers"], text, items[0].category)
        cid = hashlib.sha256("|".join(sorted(a.content_hash for a in items)).encode()).hexdigest()[:12]
        front = {"id": cid, "date": now.date().isoformat(), "source": sorted({a.source for a in items}), "entities": card["sectors"], "tickers": card["tickers"], "sentiment": card["sentiment"],
                 "confidence": card["confidence"], "horizon": card["horizon"], "expiry_date": (now.date() + dt.timedelta(days=cfg["card_expiry_days"][section])).isoformat(),
                 "novelty": card["novelty"], "method": card["method"], "published_at": max(a.published_at for a in items)}
        written.append({"section": section, "title": card["title"], "tickers": card["tickers"], "sentiment": card["sentiment"], **ctx.vault.write_card(section, front, card_markdown(card, items))})
    for a in fresh:
        seen.add(a, now)
    ctx.rag.index_vault(ctx.vault)
    top = written[:8]
    lines = [f"# Bản tin học tự động {now:%d/%m/%Y %H:%M}", "", f"- Đọc {len(articles)} bài, {len(fresh)} bài mới (bỏ {dropped['exact']} bài trùng hẳn, {dropped['near']} bài gần trùng), gom thành {len(ranked)} cụm ({len(priority)} cụm liên quan thị trường).",
             f"- Cách chưng cất: {'mô hình Tier 1 cho tin liên quan thị trường, tin nền trích xuất tự động' if method == 'tier1_llm' else 'trích xuất tự động, không dùng mô hình (0 token)'}.", "", "## Tin đáng chú ý", ""]
    lines += [f"- [{w['section']}] {w['title']}" + (f" (mã: {', '.join(w['tickers'])})" if w["tickers"] else "") + f", tâm lý {w['sentiment']:+.2f}" for w in top]
    digest_rel = ctx.vault.weekly_path(now.date(), f"news_digest_{now:%Y-%m-%d_%H%M}.md")
    ctx.vault.write_text(digest_rel, "\n".join(lines) + "\n")
    synced = ctx.sync.sync()
    ctx.notify("INFO", f"Đã học {len(written)} thẻ tri thức mới", "\n".join(lines[2:4] + [f"- {w['title']}" for w in top[:5]]))
    return out | {"cards": len(written), "method": method, "clusters": len(ranked), "priority_clusters": len(priority), "artifact": digest_rel, "sync": synced, "summary": f"{len(fresh)} new articles -> {len(written)} cards ({method})"}
