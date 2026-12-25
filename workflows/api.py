"""Read-only V5 views for the existing web terminal (v43.server): orchestrator status and knowledge search.

Nothing here creates state: when the V5 daemon has never run, the answer says NOT_STARTED instead of pretending.
"""
import urllib.parse
from pathlib import Path

from orchestrator import settings
from orchestrator.state_store import StateStore
from orchestrator.status import snapshot


def status(con=None):
    cfg = settings.load()
    if not Path(cfg["resolved"]["state_db"]).exists():
        return {"daemon": {"state": "OFFLINE", "detail": "V5 daemon has never been started (python scripts/control.py start)"}, "status": "NOT_STARTED", "jobs": [], "breakers": [], "readiness": None}
    store = StateStore(cfg["resolved"]["state_db"])
    try:
        return snapshot(cfg, store, settings.now())
    finally:
        store.close()


def knowledge(con=None, query=""):
    """/api/v5/knowledge?q=...&s=SYMBOL : hybrid BM25 + vector search over the knowledge cards."""
    q = urllib.parse.parse_qs(query or "")
    text, symbol = (q.get("q") or [""])[0][:200], (q.get("s") or [""])[0][:10].upper()
    cfg = settings.load()
    path = Path(cfg["resolved"]["state_db"]).parent / "rag_index.db"
    if not path.exists():
        return {"status": "NOT_STARTED", "query": text, "hits": [], "note": "Chưa có chỉ mục tri thức: tác vụ news_learn chưa chạy lần nào."}
    from knowledge.rag_index import RagIndex
    rag = RagIndex(path)
    try:
        return {"status": "OK", "query": text, "cards": rag.count(), "hits": rag.search(text, 8, settings.now().date().isoformat(), [symbol] if symbol else None) if text else []}
    finally:
        rag.close()
