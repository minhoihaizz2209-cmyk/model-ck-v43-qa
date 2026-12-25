"""Trung tâm tin tức: xếp hạng theo mức ảnh hưởng tới danh mục và gộp tin trùng. Không phải bộ đọc RSS chung chung.

Thứ tự ưu tiên (số nhỏ đứng trước):
  1 mã đang nắm giữ, 2 mã trong watchlist, 3 diễn biến lớn của thị trường, 4 vĩ mô, 5 kết quả kinh doanh, 6 pháp lý/cơ quan quản lý, 7 ngành, 8 còn lại.
Trong cùng một bậc: nguồn chính thức trước, rồi tin mới trước.
Hệ thống KHÔNG tự viết tóm tắt và KHÔNG tự đoán chiều tác động: chưa có mô hình ngôn ngữ chạy nền, nên hai trường này để trống kèm lý do.

  python -m v43.news fetch          # đọc các nguồn RSS do người dùng khai trong config/news_feeds.json (mặc định rỗng)
  python -m v43.news load FILE.csv  # cột như v42.ingest; symbol để * cho tin chung của thị trường
"""
import csv
import ipaddress
import json
import re
import socket
import sys
import unicodedata
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

from v4 import core
from v42 import ingest

FEEDS = core.ROOT / "config" / "news_feeds.json"
TIERS = {1: "Mã đang nắm giữ", 2: "Mã trong watchlist", 3: "Thị trường", 4: "Vĩ mô", 5: "Kết quả kinh doanh", 6: "Pháp lý và cơ quan quản lý", 7: "Ngành", 8: "Khác"}
CATEGORY = [(3, ("thi truong", "vn-index", "vnindex", "market")), (4, ("vi mo", "macro", "lai suat", "ty gia", "cpi", "gdp", "fed", "nhnn", "sbv")),
            (5, ("ket qua kinh doanh", "kqkd", "loi nhuan", "earnings", "bctc")), (6, ("phap ly", "ubck", "ssc", "hose", "hnx", "quy dinh", "xu phat", "regulat")),
            (7, ("nganh", "industry", "sector"))]
EVENT = ("co tuc", "dai hoi", "dhcd", "agm", "chot quyen", "ngay giao dich khong huong quyen", "phat hanh", "bctc", "ket qua kinh doanh")
OFFICIAL = "chính thức"


def plain(text):
    """Chữ thường, bỏ dấu, bỏ ký tự không phải chữ số: dùng để so khớp."""
    t = unicodedata.normalize("NFD", str(text or "").lower().replace("đ", "d"))
    return re.sub(r"[^a-z0-9%]+", " ", "".join(c for c in t if unicodedata.category(c) != "Mn")).strip()


def tier(row, held, watched):
    if row["symbol"] in held:
        return 1
    if row["symbol"] in watched:
        return 2
    text = plain(row["category"]) + " " + plain(row["title"])
    return next((n for n, words in CATEGORY if any(w in text for w in words)), 8)


def cluster(rows):
    """Gộp các bài cùng một sự kiện: tiêu đề giống nhau từ 60% số từ trở lên, đăng cách nhau không quá 48 giờ, cùng mã (hoặc cùng là tin chung)."""
    groups = []
    for r in sorted(rows, key=lambda r: r["published_at"]):
        words = set(plain(r["title"]).split())
        for g in groups:
            same = len(words & g["words"]) / max(1, len(words | g["words"])) >= 0.6
            hours = abs((core.dt.datetime.fromisoformat(r["published_at"]) - core.dt.datetime.fromisoformat(g["items"][0]["published_at"])).total_seconds()) / 3600
            if same and hours <= 48 and r["symbol"] in g["symbols"]:
                g["items"].append(r)
                break
        else:
            groups.append({"words": words, "symbols": {r["symbol"]}, "items": [r]})
    return [g["items"] for g in groups]


def ranked(con, held=(), watched=(), now=None, days=None):
    """Danh sách tin đã gộp trùng và xếp hạng. Mỗi mục giữ nguyên nguồn, giờ đăng và giờ sự kiện."""
    now = now or core.now_ict().replace(tzinfo=None)
    rows = [dict(r) for r in con.execute("SELECT * FROM news WHERE published_at<=? ORDER BY published_at DESC LIMIT 2000", (now.isoformat(timespec="seconds"),))]
    if days:
        cut = (now - core.dt.timedelta(days=days)).isoformat(timespec="seconds")
        rows = [r for r in rows if r["published_at"] >= cut]
    held, watched, out = set(held), set(watched), []
    for items in cluster(rows):
        lead = sorted(items, key=lambda r: (r["source_rank"] != OFFICIAL, r["published_at"]))[0]
        t = min(tier(r, held, watched) for r in items)
        official = any(r["source_rank"] == OFFICIAL for r in items)
        age_h = max(0.0, (now - core.dt.datetime.fromisoformat(lead["published_at"])).total_seconds() / 3600)
        out.append({"title": lead["title"], "source": lead["source"], "url": lead["url"] or None, "published_at": lead["published_at"] + "+07:00",
                    "event_time": (lead["event_at"] + "+07:00") if lead["event_at"] else None, "symbols": sorted({r["symbol"] for r in items if r["symbol"] != "*"}),
                    "category": lead["category"] or "khác", "tier": t, "tier_label": TIERS[t], "verification": "CONFIRMED" if official else "UNVERIFIED",
                    "verification_reason": "có nguồn chính thức (sở, UBCK hoặc công bố của doanh nghiệp)" if official else "chưa có nguồn chính thức xác nhận",
                    "duplicates": len(items) - 1, "other_sources": sorted({r["source"] for r in items} - {lead["source"]}), "age_hours": round(age_h, 1),
                    "relevance": round((9 - t) / 8 * (1.0 if official else 0.8) * (1 / (1 + age_h / 72)), 3),
                    "summary": None, "impact": None, "impact_confidence": None,
                    "not_implemented": "Tóm tắt và đánh giá chiều tác động bằng AI: NOT IMPLEMENTED (chưa có mô hình ngôn ngữ chạy nền)"})
    out.sort(key=lambda r: (r["tier"], r["verification"] != "CONFIRMED", -core.dt.datetime.fromisoformat(r["published_at"][:19]).timestamp()))
    return out


def views(con, held, watched, now=None):
    now = now or core.now_ict().replace(tzinfo=None)
    every = ranked(con, held, watched, now)
    today, soon = now.date().isoformat(), now.isoformat(timespec="seconds")
    future = [dict(r) for r in con.execute("SELECT * FROM news WHERE event_at>? ORDER BY event_at LIMIT 200", (soon,))]
    is_event = lambda r: any(w in plain(r["category"]) + " " + plain(r["title"]) for w in EVENT)
    cal = lambda rows: [{"event_time": r["event_at"] + "+07:00", "title": r["title"], "symbol": None if r["symbol"] == "*" else r["symbol"], "source": r["source"],
                         "published_at": r["published_at"] + "+07:00", "verification": "CONFIRMED" if r["source_rank"] == OFFICIAL else "UNVERIFIED"} for r in rows]
    return {"total_rows": con.execute("SELECT count(*) FROM news").fetchone()[0], "latest_published": con.execute("SELECT max(published_at) FROM news").fetchone()[0],
            "today": [r for r in every if r["published_at"][:10] == today][:20], "recent": every[:60], "portfolio": [r for r in every if r["tier"] == 1][:40],
            "events": cal([r for r in future if r["symbol"] != "*" and is_event(r)]), "macro": cal([r for r in future if tier(r, (), ()) == 4]), "tiers": TIERS}


# ---------- nạp ----------
def load(con, rows, now=None):
    """Như v42.ingest.load, thêm: symbol rỗng, * hoặc MARKET nghĩa là tin chung của thị trường."""
    now, out = now or core.now_ict(), {"added": 0, "same": 0, "errors": []}
    for n, r in enumerate(rows, 2):
        r = {k: "" if v is None else str(v).strip() for k, v in r.items() if isinstance(k, str)}
        try:
            sym = "*" if r.get("symbol", "") in ("", "*", "MARKET") else core._symbol(r["symbol"])
            pub = ingest.when(r["published_at"], now)
            if not r.get("title") or not r.get("source"):
                raise ValueError("thiếu tiêu đề hoặc nguồn")
            ev = ingest.when(r["event_at"], now, future_ok=True) if r.get("event_at") else None
            cur = con.execute("INSERT OR IGNORE INTO news VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (sym, pub, ev, r["title"][:300], r.get("category") or None, r["source"], r.get("source_rank") or None, r["url"] if r.get("url", "").startswith("https://") else None))      # chỉ giữ liên kết https; javascript: và các dạng khác bị bỏ
            out["added" if cur.rowcount else "same"] += 1
        except (ValueError, KeyError) as e:
            out["errors"].append(f"dòng {n}: {e}")
    con.commit()
    return out


def _when(raw):
    """Ngày của một mục tin: ISO-8601 hoặc RFC 2822 (có hay không có thứ trong tuần)."""
    try:
        return core.dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return parsedate_to_datetime(raw)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError(f"nguồn tin chuyển hướng (HTTP {code}); không theo, để không bị dẫn tới địa chỉ nội bộ")


def public_host(url):
    """G43-04: từ chối tên miền trỏ về chính máy này hoặc mạng nội bộ."""
    host = urllib.parse.urlsplit(url).hostname or ""
    for info in socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP):
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if not ip.is_global:
            raise ValueError(f"{host} trỏ về địa chỉ không công khai ({ip}); không đọc")


SAFE_OPEN = urllib.request.build_opener(_NoRedirect).open


def parse_feed(xml, feed, symbols):
    """RSS 2.0 hoặc Atom -> các dòng tin. Mã cổ phiếu chỉ được gắn khi xuất hiện nguyên chữ trong tiêu đề."""
    root, rows = ET.fromstring(xml), []
    strip = lambda tag: tag.rsplit("}", 1)[-1]
    for item in root.iter():
        if strip(item.tag) not in ("item", "entry"):
            continue
        f = {strip(c.tag): c for c in item}
        title = (f["title"].text or "").strip() if "title" in f else ""
        raw = next(((f[k].text or "").strip() for k in ("pubDate", "published", "updated", "date") if k in f and f[k].text), "")
        link = ((f["link"].text or "").strip() or f["link"].get("href", "")) if "link" in f else ""
        if not title or not raw:
            continue
        try:
            when = _when(raw)
        except (ValueError, TypeError):
            continue
        hit = [s for s in re.findall(r"\b[A-Z][A-Z0-9]{2}\b", title) if s in symbols] or ["*"]
        rows += [{"symbol": s, "published_at": when.isoformat(), "event_at": "", "title": title, "category": feed.get("category", ""), "source": feed["source"],
                  "source_rank": feed.get("source_rank", ""), "url": link if link.startswith("https://") else ""} for s in hit]
    return rows


def fetch(con, opener=SAFE_OPEN, resolve=public_host):
    """Chỉ chạy khi người dùng gọi. Chỉ đọc các địa chỉ https do người dùng tự khai; không có địa chỉ mặc định."""
    feeds = json.loads(FEEDS.read_text(encoding="utf-8")).get("feeds", []) if FEEDS.exists() else []
    symbols, out = {r[0] for r in con.execute("SELECT DISTINCT symbol FROM prices")}, []
    for feed in feeds:
        try:
            if not str(feed.get("url", "")).startswith("https://") or not feed.get("source"):
                raise ValueError("cần url https và tên nguồn")
            resolve(feed["url"])
            req = urllib.request.Request(feed["url"], headers={"User-Agent": "model-ck-local/4.3"})
            with opener(req, timeout=20) as f:
                rows = parse_feed(f.read(2_000_000), feed, symbols)
            out.append({"source": feed["source"], **load(con, rows)})
        except Exception as e:                                            # một nguồn hỏng không chặn các nguồn khác
            out.append({"source": feed.get("source") or feed.get("url"), "error": f"{type(e).__name__}: {e}"})
    return out


def main(argv=None):
    from . import db
    sys.stdout.reconfigure(encoding="utf-8")
    a = argv or sys.argv[1:]
    con = db.open_db()
    if a[:1] == ["fetch"]:
        res = fetch(con)
        print(json.dumps(res, ensure_ascii=False, indent=1) if res else f"Chưa khai nguồn nào trong {FEEDS}")
    elif a[:1] == ["load"] and len(a) == 2:
        with open(a[1], encoding="utf-8-sig", newline="") as f:
            print(json.dumps(load(con, list(csv.DictReader(f))), ensure_ascii=False, indent=1))
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
