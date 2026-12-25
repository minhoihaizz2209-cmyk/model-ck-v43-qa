"""Persistent orchestrator state in SQLite (WAL): jobs, runs, circuit breakers, heartbeats, token ledger, sync queue."""
import datetime as dt
import json
import sqlite3
from pathlib import Path

STATUSES = ("PENDING", "RUNNING", "DONE", "DEFERRED", "FAILED", "TIMED_OUT", "ESCALATED")
TIERS = ("tier0_python", "tier1_antigravity", "tier2_anthropic")
DDL = """
CREATE TABLE IF NOT EXISTS jobs (job_id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, module TEXT NOT NULL, schedule_spec TEXT NOT NULL,
  tier TEXT NOT NULL CHECK (tier IN ('tier0_python', 'tier1_antigravity', 'tier2_anthropic')), coalesce INTEGER NOT NULL DEFAULT 1, timeout_sec INTEGER NOT NULL,
  max_retries INTEGER NOT NULL DEFAULT 0, enabled INTEGER NOT NULL DEFAULT 1, needs_network INTEGER NOT NULL DEFAULT 0, valid_for_min INTEGER NOT NULL DEFAULT 0,
  depends_on TEXT NOT NULL DEFAULT '[]', command TEXT);
CREATE TABLE IF NOT EXISTS job_runs (run_id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(job_id), slot TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('PENDING', 'RUNNING', 'DONE', 'DEFERRED', 'FAILED', 'TIMED_OUT', 'ESCALATED')),
  attempt INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, started_at TEXT, ended_at TEXT, duration_ms INTEGER, tokens_used_est INTEGER NOT NULL DEFAULT 0,
  error_summary TEXT, artifact_path TEXT, next_attempt_at TEXT, coalesced_slots INTEGER NOT NULL DEFAULT 0, pid INTEGER);
CREATE INDEX IF NOT EXISTS job_runs_job ON job_runs (job_id, slot);
CREATE TABLE IF NOT EXISTS circuit_breakers (module_name TEXT PRIMARY KEY, consecutive_failures INTEGER NOT NULL DEFAULT 0,
  state TEXT NOT NULL DEFAULT 'CLOSED' CHECK (state IN ('CLOSED', 'OPEN', 'HALF_OPEN')), opened_at TEXT, cooldown_until TEXT, last_error TEXT);
CREATE TABLE IF NOT EXISTS circuit_events (id INTEGER PRIMARY KEY, module_name TEXT NOT NULL, at TEXT NOT NULL, event TEXT NOT NULL, detail TEXT);
CREATE TABLE IF NOT EXISTS heartbeats (service_name TEXT PRIMARY KEY, pid INTEGER, last_seen_at TEXT NOT NULL, cpu_pct REAL, mem_mb REAL, status TEXT);
CREATE TABLE IF NOT EXISTS token_ledger (id INTEGER PRIMARY KEY, date TEXT NOT NULL, provider TEXT NOT NULL, tier TEXT NOT NULL, prompt_tokens INTEGER NOT NULL,
  completion_tokens INTEGER NOT NULL, budget_cap INTEGER, job TEXT, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS pending_sync_queue (id INTEGER PRIMARY KEY, rel_path TEXT NOT NULL, content_hash TEXT NOT NULL, op TEXT NOT NULL DEFAULT 'UPSERT',
  status TEXT NOT NULL DEFAULT 'PENDING', attempts INTEGER NOT NULL DEFAULT 0, enqueued_at TEXT NOT NULL, synced_at TEXT, last_error TEXT, UNIQUE (rel_path, content_hash, op));
CREATE TABLE IF NOT EXISTS sync_state (rel_path TEXT PRIMARY KEY, synced_hash TEXT NOT NULL, synced_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL);
"""


def iso(t):
    return t.replace(microsecond=0).isoformat() if isinstance(t, dt.datetime) else t


class StateStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(str(self.path), timeout=30, isolation_level=None)   # autocommit; every statement is durable on its own
        self.con.row_factory = sqlite3.Row
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.execute("PRAGMA synchronous=NORMAL")
        self.con.executescript(DDL)

    def close(self):
        self.con.close()

    # ---- jobs
    def register_jobs(self, jobs):
        """Upsert job definitions from settings; `enabled` set by pause/resume is preserved."""
        for j in jobs:
            self.con.execute(
                """INSERT INTO jobs (name, module, schedule_spec, tier, coalesce, timeout_sec, max_retries, needs_network, valid_for_min, depends_on, command)
                   VALUES (:name, :module, :schedule, :tier, :coalesce, :timeout_sec, :max_retries, :needs_network, :valid_for_min, :depends_on, :command)
                   ON CONFLICT(name) DO UPDATE SET module=excluded.module, schedule_spec=excluded.schedule_spec, tier=excluded.tier, coalesce=excluded.coalesce,
                     timeout_sec=excluded.timeout_sec, max_retries=excluded.max_retries, needs_network=excluded.needs_network, valid_for_min=excluded.valid_for_min,
                     depends_on=excluded.depends_on, command=excluded.command""",
                {"name": j["name"], "module": j.get("module", j["name"]), "schedule": j["schedule"], "tier": j.get("tier", "tier0_python"), "coalesce": int(j.get("coalesce", True)),
                 "timeout_sec": int(j.get("timeout_sec", 300)), "max_retries": int(j.get("max_retries", 0)), "needs_network": int(j.get("needs_network", False)),
                 "valid_for_min": int(j.get("valid_for_min", 0)), "depends_on": json.dumps(j.get("depends_on", [])), "command": json.dumps(j["command"]) if j.get("command") else None})

    def jobs(self, enabled_only=False):
        rows = self.con.execute("SELECT * FROM jobs" + (" WHERE enabled=1" if enabled_only else "") + " ORDER BY job_id").fetchall()
        return [dict(r) | {"depends_on": json.loads(r["depends_on"]), "command": json.loads(r["command"]) if r["command"] else None} for r in rows]

    def job(self, name):
        return next((j for j in self.jobs() if j["name"] == name), None)

    def set_enabled(self, name, on):
        self.con.execute("UPDATE jobs SET enabled=? WHERE name=?", (int(on), name))

    # ---- runs
    def create_run(self, job_id, slot, now, status="PENDING", attempt=1, coalesced=0, **extra):
        cur = self.con.execute("INSERT INTO job_runs (job_id, slot, status, attempt, created_at, coalesced_slots, error_summary, next_attempt_at) VALUES (?,?,?,?,?,?,?,?)",
                               (job_id, iso(slot), status, attempt, iso(now), coalesced, extra.get("error_summary"), iso(extra.get("next_attempt_at"))))
        return cur.lastrowid

    def update_run(self, run_id, **fields):
        if fields.get("status") and fields["status"] not in STATUSES:
            raise ValueError(f"invalid run status {fields['status']}")
        keys = list(fields)
        self.con.execute(f"UPDATE job_runs SET {', '.join(k + '=?' for k in keys)} WHERE run_id=?", [iso(fields[k]) for k in keys] + [run_id])

    def runs(self, job=None, status=None, limit=50, since=None):
        q, args = "SELECT r.*, j.name, j.module FROM job_runs r JOIN jobs j USING (job_id) WHERE 1=1", []
        for cond, val in (("j.name=?", job), ("r.status=?", status), ("r.created_at>=?", iso(since))):
            if val is not None:
                q, args = q + " AND " + cond, args + [val]
        return [dict(r) for r in self.con.execute(q + " ORDER BY r.run_id DESC LIMIT ?", args + [limit])]

    def last_run(self, job, slot_date=None):
        """Latest run of a job, optionally restricted to slots on one calendar date."""
        q, args = "SELECT r.*, j.name FROM job_runs r JOIN jobs j USING (job_id) WHERE j.name=?", [job]
        if slot_date:
            q, args = q + " AND substr(r.slot, 1, 10)=?", args + [str(slot_date)]
        r = self.con.execute(q + " ORDER BY r.run_id DESC LIMIT 1", args).fetchone()
        return dict(r) if r else None

    # ---- heartbeats, kv, tokens
    def beat(self, service, pid, now, status="OK", cpu_pct=None, mem_mb=None):
        self.con.execute("INSERT INTO heartbeats VALUES (?,?,?,?,?,?) ON CONFLICT(service_name) DO UPDATE SET pid=excluded.pid, last_seen_at=excluded.last_seen_at, "
                         "cpu_pct=excluded.cpu_pct, mem_mb=excluded.mem_mb, status=excluded.status", (service, pid, iso(now), cpu_pct, mem_mb, status))

    def heartbeat(self, service):
        r = self.con.execute("SELECT * FROM heartbeats WHERE service_name=?", (service,)).fetchone()
        return dict(r) if r else None

    def get(self, key, default=None):
        r = self.con.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return json.loads(r[0]) if r else default

    def put(self, key, value, now=None):
        self.con.execute("INSERT INTO kv VALUES (?,?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                         (key, json.dumps(value, ensure_ascii=False), iso(now or dt.datetime.now())))

    def add_tokens(self, now, provider, tier, prompt_tokens, completion_tokens, budget_cap=None, job=None):
        self.con.execute("INSERT INTO token_ledger (date, provider, tier, prompt_tokens, completion_tokens, budget_cap, job, at) VALUES (?,?,?,?,?,?,?,?)",
                         (now.date().isoformat(), provider, tier, int(prompt_tokens), int(completion_tokens), budget_cap, job, iso(now)))

    def tokens_used(self, date, tier="tier1_antigravity"):
        r = self.con.execute("SELECT coalesce(sum(prompt_tokens + completion_tokens), 0) FROM token_ledger WHERE date=? AND tier=?", (str(date), tier)).fetchone()
        return int(r[0])
