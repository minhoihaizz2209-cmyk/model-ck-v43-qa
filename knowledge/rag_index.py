"""Lightweight local retrieval over the vault: SQLite FTS5 (BM25) fused with a vector ranking.

The vector side uses TF-IDF cosine in pure Python by default. An optional local embedding model (knowledge.embedding_model in settings,
loaded through sentence-transformers if that package is installed) replaces TF-IDF; when it is missing the index silently stays on TF-IDF.
Text is folded (lower case, Vietnamese diacritics removed) so "lãi suất" and "lai suat" match. Retrieval is point-in-time: cards dated after
`asof` are invisible, and expired cards are hidden unless asked for.
"""
import json
import math
import re
import sqlite3
from collections import Counter
from pathlib import Path

from v43.news import plain

RRF_K = 60
DDL = """
CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(doc_id UNINDEXED, title, body, tokenize='unicode61');
CREATE TABLE IF NOT EXISTS docs (doc_id TEXT PRIMARY KEY, path TEXT, title TEXT, body TEXT, folded TEXT, date TEXT, expiry_date TEXT, tickers TEXT, section TEXT, content_hash TEXT, vector TEXT);
"""


def tokens(text):
    words = plain(text).split()
    return words + [a + "_" + b for a, b in zip(words, words[1:])]


def load_embedder(model_name):
    """Return a callable texts -> vectors, or None when no local embedding model is configured or installed."""
    if not model_name:
        return None
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError:
        return None
    model = SentenceTransformer(model_name)
    return lambda texts: [list(map(float, v)) for v in model.encode(list(texts))]


class RagIndex:
    def __init__(self, path, embedder=None):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(str(path), timeout=30)
        self.con.row_factory = sqlite3.Row
        self.con.executescript(DDL)
        self.embedder = embedder

    def close(self):
        self.con.close()

    def count(self):
        return self.con.execute("SELECT count(*) FROM docs").fetchone()[0]

    def upsert(self, doc_id, path, title, body, date=None, expiry_date=None, tickers=(), section=None, content_hash=None):
        """Insert or replace one document. Returns False when the stored copy already has this content hash."""
        old = self.con.execute("SELECT content_hash FROM docs WHERE doc_id=?", (doc_id,)).fetchone()
        if old and content_hash and old[0] == content_hash:
            return False
        folded = plain(title + " " + body)
        vector = json.dumps(self.embedder([title + "\n" + body])[0]) if self.embedder else None
        self.con.execute("DELETE FROM fts WHERE doc_id=?", (doc_id,))
        self.con.execute("INSERT INTO fts (doc_id, title, body) VALUES (?,?,?)", (doc_id, plain(title), plain(body)))
        self.con.execute("INSERT OR REPLACE INTO docs VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                         (doc_id, path, title, body, folded, str(date) if date else None, str(expiry_date) if expiry_date else None, json.dumps(sorted(tickers or [])), section, content_hash, vector))
        self.con.commit()
        return True

    def index_vault(self, vault):
        """(Re)index every knowledge card and the lessons file. Idempotent through content hashes."""
        added = 0
        for card in vault.cards():
            f = card["front"]
            title = card["body"].splitlines()[0].lstrip("# ").strip() if card["body"] else str(f["id"])
            added += self.upsert(str(f["id"]), card["path"], title, card["body"], f.get("date"), f.get("expiry_date"), f.get("tickers") or [], card["path"].split("/")[1], f.get("content_hash"))
        if vault.exists(vault.LESSONS):
            text = vault.read_text(vault.LESSONS)
            added += self.upsert("lessons_learned", vault.LESSONS, "Lessons learned", text, content_hash=vault.hash(vault.LESSONS))
        return added

    # ---- retrieval
    def _visible(self, asof, tickers, include_expired):
        q, args = "SELECT * FROM docs WHERE 1=1", []
        if asof:
            q, args = q + " AND (date IS NULL OR date <= ?)", args + [str(asof)]
            if not include_expired:
                q, args = q + " AND (expiry_date IS NULL OR expiry_date >= ?)", args + [str(asof)]
        rows = [dict(r) for r in self.con.execute(q, args)]
        if tickers:
            want = set(tickers)
            rows = [r for r in rows if want & set(json.loads(r["tickers"] or "[]")) or not json.loads(r["tickers"] or "[]")]
        return rows

    def _bm25(self, query, allowed):
        terms = [t for t in plain(query).split() if len(t) > 1]
        if not terms:
            return []
        match = " OR ".join('"' + t.replace('"', "") + '"' for t in terms)
        try:
            rows = self.con.execute("SELECT doc_id, bm25(fts, 0.0, 3.0, 1.0) AS score FROM fts WHERE fts MATCH ? ORDER BY score LIMIT 200", (match,)).fetchall()
        except sqlite3.OperationalError:
            return []
        return [r["doc_id"] for r in rows if r["doc_id"] in allowed]

    def _vector(self, query, docs):
        if self.embedder and all(d["vector"] for d in docs):
            qv = self.embedder([query])[0]
            scored = [(_cos_dense(qv, json.loads(d["vector"])), d["doc_id"]) for d in docs]
        else:
            bags = {d["doc_id"]: Counter(tokens(d["title"] + " " + d["body"])) for d in docs}
            df = Counter(t for bag in bags.values() for t in bag)
            idf = {t: math.log((1 + len(bags)) / (1 + n)) + 1 for t, n in df.items()}
            q = Counter(tokens(query))
            qw = {t: n * idf.get(t, 0.0) for t, n in q.items()}
            scored = [(_cos_sparse(qw, {t: (1 + math.log(n)) * idf[t] for t, n in bag.items()}), doc_id) for doc_id, bag in bags.items()]
        return [doc_id for score, doc_id in sorted(scored, reverse=True) if score > 0]

    def search(self, query, k=5, asof=None, tickers=None, include_expired=False):
        """Hybrid search: reciprocal-rank fusion of the BM25 ranking and the vector ranking."""
        docs = self._visible(asof, tickers, include_expired)
        by_id = {d["doc_id"]: d for d in docs}
        ranks = {"bm25": self._bm25(query, by_id), "vector": self._vector(query, docs)}
        score = Counter()
        for ranking in ranks.values():
            for i, doc_id in enumerate(ranking):
                score[doc_id] += 1 / (RRF_K + i + 1)
        out = []
        for doc_id, s in score.most_common(k):
            d = by_id[doc_id]
            out.append({"doc_id": doc_id, "path": d["path"], "title": d["title"], "date": d["date"], "expiry_date": d["expiry_date"], "tickers": json.loads(d["tickers"] or "[]"), "score": round(s, 5),
                        "bm25_rank": ranks["bm25"].index(doc_id) + 1 if doc_id in ranks["bm25"] else None, "vector_rank": ranks["vector"].index(doc_id) + 1 if doc_id in ranks["vector"] else None,
                        "snippet": re.sub(r"\s+", " ", d["body"])[:400]})
        return out

    def context_for(self, query, tickers=None, k=4, asof=None, max_chars=2400):
        """Compact context block for a prompt or a report: the retrieved cards, truncated to a character budget."""
        parts, used = [], 0
        for hit in self.search(query, k, asof, tickers):
            block = f"[{hit['date'] or '?'}] {hit['title']} ({hit['path']})\n{hit['snippet']}"
            if used + len(block) > max_chars:
                break
            parts.append(block)
            used += len(block)
        return "\n\n".join(parts)


def _cos_sparse(a, b):
    dot = sum(w * b.get(t, 0.0) for t, w in a.items())
    na, nb = math.sqrt(sum(w * w for w in a.values())), math.sqrt(sum(w * w for w in b.values()))
    return dot / (na * nb) if na and nb else 0.0


def _cos_dense(a, b):
    dot, na, nb = sum(x * y for x, y in zip(a, b)), math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0
