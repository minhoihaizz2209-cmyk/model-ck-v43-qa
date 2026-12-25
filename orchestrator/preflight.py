"""Preflight readiness gate. A job starts only when every gate passes; otherwise the run is DEFERRED with a reason, never crashed."""
import shutil
import socket
import sqlite3
import urllib.request
from pathlib import Path


def network_ok(probes, timeout=3.0, connect=socket.create_connection):
    """TCP reachability of any probe host:port. No payload is sent."""
    for probe in probes:
        host, port = probe.rsplit(":", 1)
        try:
            connect((host, int(port)), timeout=timeout).close()
            return True
        except OSError:
            continue
    return False


def db_ok(path):
    try:
        con = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True, timeout=5)
        try:
            return con.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        finally:
            con.close()
    except sqlite3.Error:
        return False


def server_ok(url, timeout=3.0, opener=urllib.request.urlopen):
    if not url:
        return True
    try:
        with opener(url, timeout=timeout) as f:
            return f.status == 200
    except Exception:
        return False


class Preflight:
    """checks: dict of overridable callables so tests and the simulation can force any gate to fail deterministically."""

    def __init__(self, store, cfg, checks=None):
        self.store, self.cfg, o = store, cfg, cfg["orchestrator"]
        self.checks = {
            "network": lambda: network_ok(o["network_probes"]),
            "disk_free_mb": lambda: shutil.disk_usage(Path(cfg["resolved"]["state_db"]).parent).free / 1e6,
            "state_db": lambda: db_ok(cfg["resolved"]["state_db"]),
            "core_server": lambda: server_ok(o.get("core_server_url")),
        } | (checks or {})

    def check(self, job, slot, now, heartbeat=True):
        """Return (ok, reason). Gate order: database and server health, disk, network, upstream state, token budget."""
        o = self.cfg["orchestrator"]
        if not self.checks["state_db"]():
            return False, "state database failed its integrity check"
        hb = self.store.heartbeat("daemon")
        if heartbeat and hb and (now - _dt(hb["last_seen_at"])).total_seconds() > o["heartbeat_stale_sec"]:
            return False, "daemon heartbeat is stale"
        if not self.checks["core_server"]():
            return False, "core server health check failed"
        if self.checks["disk_free_mb"]() < o["min_free_disk_mb"]:
            return False, f"free disk below {o['min_free_disk_mb']} MB"
        if job["needs_network"] and not self.checks["network"]():
            return False, "no network"
        for up in job["depends_on"]:
            last = self.store.last_run(up, slot.date())
            if not last or last["status"] != "DONE":
                return False, f"upstream {up} is {last['status'] if last else 'not run'} for {slot.date()}"
        if job["tier"] == "tier1_antigravity":
            cap = self.cfg["llm"]["tier1_daily_token_budget"]
            if self.store.tokens_used(now.date()) >= cap:
                return False, f"daily Tier-1 token budget exhausted ({cap})"
        return True, None


def _dt(s):
    import datetime as dt
    return dt.datetime.fromisoformat(s)
