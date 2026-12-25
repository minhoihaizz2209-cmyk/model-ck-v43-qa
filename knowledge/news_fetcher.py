"""Tier 0 news intake: fetch RSS/Atom, strip boilerplate, de-duplicate (SHA-256 exact, SimHash near-duplicate), cluster, truncate. No LLM here.

Only https feeds listed in the feeds file are read, through the hardened opener of v43.news (no redirects, no private addresses).
"""
import dataclasses as dc
import datetime as dt
import hashlib
import html
import json
import re
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

from v43.news import SAFE_OPEN, _when, plain, public_host

BOILERPLATE = re.compile(r"(?i)^(xem thêm|đọc thêm|đọc tiếp|xem tiếp|tin liên quan|chia sẻ|theo dõi|đăng ký|read more|continue reading|share this|related|advertisement|quảng cáo)\b.*$")
ICT = dt.timezone(dt.timedelta(hours=7))


@dc.dataclass
class Article:
    title: str
    summary: str
    url: str
    published_at: str            # naive Vietnam time, ISO
    source: str
    category: str
    source_rank: str = ""
    content_hash: str = ""
    simhash: int = 0

    @property
    def text(self):
        return f"{self.title}. {self.summary}".strip()


def strip_boilerplate(raw):
    """HTML fragment -> clean text: drop scripts/styles/tags, unescape entities, remove share/read-more lines, collapse whitespace."""
    t = re.sub(r"(?is)<(script|style|iframe|noscript)[^>]*>.*?</\1>", " ", raw or "")
    t = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>", "\n", t)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    lines = [re.sub(r"[ \t\u00a0]+", " ", line).strip() for line in t.splitlines()]
    return " ".join(line for line in lines if line and not BOILERPLATE.match(line)).strip()


def content_hash(title, summary):
    return hashlib.sha256(plain(title + " " + summary).encode()).hexdigest()


def simhash(text, bits=64):
    """64-bit SimHash over word 3-shingles of the folded text: near-identical rewrites land within a few bits of each other."""
    words = plain(text).split()
    shingles = [" ".join(words[i:i + 3]) for i in range(max(1, len(words) - 2))]
    v = [0] * bits
    for s in shingles:
        h = int.from_bytes(hashlib.blake2b(s.encode(), digest_size=8).digest(), "big")
        for i in range(bits):
            v[i] += 1 if h >> i & 1 else -1
    return sum(1 << i for i in range(bits) if v[i] > 0)


def hamming(a, b):
    return bin(a ^ b).count("1")


def parse_feed(xml, feed, max_chars=1500):
    """RSS 2.0 or Atom -> Articles. Items without a title or a parseable date are skipped."""
    out, strip = [], lambda tag: tag.rsplit("}", 1)[-1]
    for item in ET.fromstring(xml).iter():
        if strip(item.tag) not in ("item", "entry"):
            continue
        f = {}
        for c in item:
            f.setdefault(strip(c.tag), c)
        title = strip_boilerplate(f["title"].text) if "title" in f else ""
        raw = next(((f[k].text or "").strip() for k in ("pubDate", "published", "updated", "date") if k in f and f[k].text), "")
        if not title or not raw:
            continue
        try:
            when = _when(raw)
        except (ValueError, TypeError):
            continue
        if when.tzinfo:
            when = when.astimezone(ICT).replace(tzinfo=None)
        body = next((f[k].text for k in ("description", "summary", "content", "encoded") if k in f and f[k].text), "")
        link = ((f["link"].text or "").strip() or f["link"].get("href", "")) if "link" in f else ""
        summary = strip_boilerplate(body)[:max_chars]
        out.append(Article(title[:300], summary, link if link.startswith("https://") else "", when.replace(microsecond=0).isoformat(), feed["source"], feed.get("category", ""),
                           feed.get("source_rank", ""), content_hash(title, summary), simhash(title + " " + summary)))
    return out


def load_feeds(path):
    p = Path(path)
    return json.loads(p.read_text(encoding="utf-8")).get("feeds", []) if p.exists() else []


def fetch_all(feeds, opener=SAFE_OPEN, resolve=public_host, max_chars=1500, timeout=20):
    """Fetch every feed; one broken feed never stops the others. Returns (articles, per-feed report)."""
    articles, report = [], []
    for feed in feeds:
        try:
            if not str(feed.get("url", "")).startswith("https://") or not feed.get("source"):
                raise ValueError("feed needs an https url and a source name")
            resolve(feed["url"])
            with opener(urllib.request.Request(feed["url"], headers={"User-Agent": "model-ck-local/5.0"}), timeout=timeout) as f:
                got = parse_feed(f.read(2_000_000), feed, max_chars)
            articles += got
            report.append({"source": feed["source"], "url": feed["url"], "items": len(got)})
        except Exception as e:
            report.append({"source": feed.get("source"), "url": feed.get("url"), "error": f"{type(e).__name__}: {e}"[:200]})
    return articles, report


def read_offline(folder, slot, max_chars=1500):
    """Offline adapter (AIQ_NEWS_OFFLINE_DIR): RSS files named <YYYY-MM-DD_HHMM>*.xml stand in for the network. For tests and simulations only;
    every article keeps the source name written in the file, so fixture news stays recognisable as fixture news."""
    articles, report = [], []
    for f in sorted(Path(folder).glob(f"{slot:%Y-%m-%d_%H%M}*.xml")):
        got = parse_feed(f.read_bytes(), {"source": "OFFLINE_FIXTURE", "category": f.stem.split("__")[-1] if "__" in f.stem else ""}, max_chars)
        articles += got
        report.append({"source": "OFFLINE_FIXTURE", "url": f.name, "items": len(got)})
    return articles, report


class SeenStore:
    """Hashes of everything already ingested, so a story is processed once across runs."""

    def __init__(self, con):
        self.con = con
        con.execute("CREATE TABLE IF NOT EXISTS news_seen (content_hash TEXT PRIMARY KEY, simhash TEXT NOT NULL, first_seen TEXT NOT NULL, url TEXT)")

    def recent_simhashes(self, since):
        return [int(r[0]) for r in self.con.execute("SELECT simhash FROM news_seen WHERE first_seen >= ?", (since,))]

    def has(self, h):
        return self.con.execute("SELECT 1 FROM news_seen WHERE content_hash=?", (h,)).fetchone() is not None

    def add(self, a, now):
        self.con.execute("INSERT OR IGNORE INTO news_seen VALUES (?,?,?,?)", (a.content_hash, str(a.simhash), now.isoformat(), a.url))


def dedup(articles, seen=None, now=None, max_distance=3, window_days=7):
    """Drop exact repeats (SHA-256) and near-duplicates (SimHash Hamming distance <= max_distance), within the batch and against earlier runs."""
    kept, hashes = [], set()
    sims = seen.recent_simhashes((now - dt.timedelta(days=window_days)).isoformat()) if seen else []
    dropped = {"exact": 0, "near": 0}
    for a in sorted(articles, key=lambda a: a.published_at):
        if a.content_hash in hashes or (seen and seen.has(a.content_hash)):
            dropped["exact"] += 1
        elif any(hamming(a.simhash, s) <= max_distance for s in sims):
            dropped["near"] += 1
        else:
            kept.append(a)
            hashes.add(a.content_hash)
            sims.append(a.simhash)
    return kept, dropped


def cluster(articles, threshold=0.5):
    """Group articles about the same event: Jaccard overlap of title words at or above the threshold."""
    groups = []
    for a in sorted(articles, key=lambda a: a.published_at):
        words = {w for w in plain(a.title).split() if len(w) > 1}
        for g in groups:
            if len(words & g["words"]) / max(1, len(words | g["words"])) >= threshold:
                g["items"].append(a)
                g["words"] |= words
                break
        else:
            groups.append({"words": words, "items": [a]})
    return [g["items"] for g in groups]
