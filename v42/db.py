"""Bảng thêm của V4.2 trên kho nghiên cứu V4.1 (data/research.db của worktree này)."""
from v41 import store
from . import portfolio

DB = store.DB
RUN = DB.parent / "run"                             # trạng thái lúc chạy: worker.json, trigger, pids.json
DDL = """
CREATE TABLE IF NOT EXISTS runs (run_id TEXT PRIMARY KEY, asof TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT, status TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS agent_runs (run_id TEXT, agent TEXT, asof TEXT, started_at TEXT, ms REAL, status TEXT, outputs INTEGER, error TEXT, PRIMARY KEY (run_id, agent));
CREATE TABLE IF NOT EXISTS agent_outputs (run_id TEXT, agent TEXT, symbol TEXT, status TEXT, payload TEXT NOT NULL, PRIMARY KEY (run_id, agent, symbol));
CREATE TABLE IF NOT EXISTS fundamentals (symbol TEXT, period TEXT, metric TEXT, value REAL NOT NULL, published_at TEXT NOT NULL, source TEXT NOT NULL,
  PRIMARY KEY (symbol, period, metric, published_at));
CREATE TABLE IF NOT EXISTS news (symbol TEXT, published_at TEXT NOT NULL, event_at TEXT, title TEXT NOT NULL, category TEXT, source TEXT NOT NULL, source_rank TEXT, url TEXT,
  PRIMARY KEY (symbol, published_at, title));
"""


def open_db(path=DB, kind="RESEARCH"):
    con = store.open_db(path, kind)
    con.executescript(DDL + portfolio.DDL)
    return con
