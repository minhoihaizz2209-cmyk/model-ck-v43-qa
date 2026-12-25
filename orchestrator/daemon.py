"""Non-blocking daemon. Every job runs in its own subprocess with a hard timeout; the loop only polls, so a stalled job can never freeze it.

One tick: heartbeat -> reap finished/timed-out workers -> retries that are due -> newly due slots (coalesced) -> preflight -> launch.
"""
import json
import logging
import os
import random
import subprocess
import sys
import time
from pathlib import Path

from . import scheduler, settings
from .circuit_breaker import CircuitBreaker
from .outcomes import EXIT_DEFERRED, EXIT_ESCALATED
from .preflight import Preflight
from .state_store import StateStore

log = logging.getLogger("daemon")


def kill_tree(proc):
    """Terminate a worker and every child it spawned (no zombies left behind)."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
    else:
        import signal
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()


def tail(path, lines=50):
    try:
        return "\n".join(Path(path).read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
    except OSError:
        return ""


class Daemon:
    def __init__(self, cfg, store=None, clock=settings.now, preflight=None, notifier=None, on_escalate=None, pin_clock=False, env=None, rng=random.random):
        self.cfg, self.clock, self.rng, self.pin_clock, self.env = cfg, clock, rng, pin_clock, dict(env or {})
        self.store = store or StateStore(cfg["resolved"]["state_db"])
        self.store.register_jobs(cfg["jobs"])
        o = cfg["orchestrator"]
        self.breaker = CircuitBreaker(self.store, o["breaker_threshold"], o["breaker_cooldown_min"])
        self.preflight = preflight or Preflight(self.store, cfg)
        self.notifier, self.on_escalate = notifier, on_escalate
        self.runs_dir = Path(cfg["resolved"]["runs_dir"])
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self.running = {}                 # run_id -> {"proc", "job", "t0", "log", "result"}
        self._recover_orphans()

    # ---- helpers
    def _recover_orphans(self):
        """Runs left RUNNING by a daemon that died: their workers are gone or unknown, so close them as FAILED instead of waiting forever."""
        now = self.clock()
        for r in self.store.runs(status="RUNNING", limit=1000):
            self.store.update_run(r["run_id"], status="FAILED", ended_at=now, error_summary="daemon restarted while this run was in flight")

    def _notify(self, severity, title, body):
        if self.notifier:
            try:
                self.notifier.send(severity, title, body, now=self.clock())
            except Exception:                                   # alerting must never take the daemon down
                log.exception("notifier failed")

    def _backoff(self, attempt):
        o = self.cfg["orchestrator"]
        return min(o["backoff_cap_sec"], o["backoff_base_sec"] * 2 ** (attempt - 1)) * (0.5 + self.rng() / 2)

    def _expired(self, job, slot, now):
        return bool(job["valid_for_min"]) and (now - slot).total_seconds() > job["valid_for_min"] * 60

    def _defer(self, job, slot, now, reason, run_id=None, attempt=1, coalesced=0, retry=True):
        import datetime as dt
        if run_id is None:
            run_id = self.store.create_run(job["job_id"], slot, now, "DEFERRED", attempt, coalesced)
        defers = self.store.get(f"defers:{run_id}", 0) + 1          # deferrals back off on their own counter; `attempt` counts real failures only
        self.store.put(f"defers:{run_id}", defers, now)
        nxt = now + dt.timedelta(seconds=self._backoff(defers)) if retry else None
        if nxt and job["valid_for_min"] and (nxt - slot).total_seconds() > job["valid_for_min"] * 60:
            nxt, reason = None, reason + " (slot expired, waiting for the next one)"
        self.store.update_run(run_id, status="DEFERRED", attempt=attempt, error_summary=reason, next_attempt_at=nxt, ended_at=now)
        log.info("DEFERRED %s slot %s: %s", job["name"], slot, reason)
        self._notify("WARN", f"Hoãn tác vụ {job['name']}", f"Lý do: {reason}. Thử lại: {nxt.isoformat(' ') if nxt else 'ở lượt lịch kế tiếp'}.")
        return run_id

    # ---- launching
    def _consider(self, job, slot, now, run_id=None, attempt=1, coalesced=0, manual=False):
        if any(r["job"]["name"] == job["name"] for r in self.running.values()):
            return self._defer(job, slot, now, "previous run of this job is still running", run_id, attempt, coalesced)
        if not self.breaker.allows(job["module"], now):
            return self._defer(job, slot, now, f"circuit breaker OPEN for module {job['module']}", run_id, attempt, coalesced, retry=False)
        ok, reason = self.preflight.check(job, slot, now, heartbeat=not manual)
        if not ok:
            return self._defer(job, slot, now, reason, run_id, attempt, coalesced)
        if len(self.running) >= self.cfg["orchestrator"]["max_parallel"]:
            return self._defer(job, slot, now, "worker pool is full", run_id, attempt, coalesced)
        return self._launch(job, slot, now, run_id, attempt, coalesced)

    def _launch(self, job, slot, now, run_id, attempt, coalesced):
        if run_id is None:
            run_id = self.store.create_run(job["job_id"], slot, now, "PENDING", attempt, coalesced)
        logf, result = self.runs_dir / f"{run_id}.log", self.runs_dir / f"{run_id}.json"
        result.unlink(missing_ok=True)
        cmd = list(job["command"] or [sys.executable, "-m", "orchestrator.worker", job["name"]]) + ["--slot", slot.isoformat(), "--run-id", str(run_id), "--result", str(result)]
        env = os.environ | {"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"} | self.env | ({"AIQ_NOW": now.isoformat()} if self.pin_clock else {})
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        with open(logf, "w", encoding="utf-8") as out:
            proc = subprocess.Popen(cmd, cwd=self.cfg["root"], env=env, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=flags, start_new_session=os.name != "nt")
        self.running[run_id] = {"proc": proc, "job": job, "t0": time.monotonic(), "log": logf, "result": result, "attempt": attempt, "slot": slot}
        self.store.update_run(run_id, status="RUNNING", started_at=now, attempt=attempt, pid=proc.pid, error_summary=None, next_attempt_at=None, ended_at=None)
        log.info("RUNNING %s slot %s (run %s, pid %s, attempt %s, coalesced %s)", job["name"], slot, run_id, proc.pid, attempt, coalesced)
        return run_id

    # ---- reaping
    def _reap(self, now):
        for run_id, r in list(self.running.items()):
            rc, job = r["proc"].poll(), r["job"]
            elapsed = time.monotonic() - r["t0"]
            if rc is None and elapsed <= job["timeout_sec"]:
                continue
            del self.running[run_id]
            base = {"ended_at": now, "duration_ms": int(elapsed * 1000)}
            if rc is None:
                kill_tree(r["proc"])
                self._failed(run_id, r, now, "TIMED_OUT", f"killed after {job['timeout_sec']} s timeout", base)
                continue
            try:
                res = json.loads(r["result"].read_text(encoding="utf-8"))
            except (OSError, ValueError):
                res = {}
            base |= {"tokens_used_est": int(res.get("tokens") or 0), "artifact_path": res.get("artifact")}
            if rc == 0:
                self.store.update_run(run_id, status="DONE", error_summary=res.get("summary"), **base)
                self.breaker.success(job["module"], now)
                log.info("DONE %s (run %s, %.1f s)", job["name"], run_id, elapsed)
            elif rc == EXIT_DEFERRED:
                self.store.update_run(run_id, **base)
                self._defer(job, r["slot"], now, res.get("reason") or "job deferred itself", run_id, r["attempt"])
            elif rc == EXIT_ESCALATED:
                self.store.update_run(run_id, status="ESCALATED", error_summary=res.get("reason"), **base)
                self.breaker.trip(job["module"], now, res.get("reason") or "escalated")      # the job already wrote HANDOFF.md and sent the alert
                log.warning("ESCALATED %s (run %s): %s", job["name"], run_id, res.get("reason"))
            else:
                self._failed(run_id, r, now, "FAILED", f"exit code {rc}\n" + tail(r["log"]), base)

    def _failed(self, run_id, r, now, status, error, base):
        import datetime as dt
        job, attempt = r["job"], r["attempt"]
        tripped = self.breaker.failure(job["module"], now, error)
        retry = not tripped and attempt <= job["max_retries"] and self.breaker.allows(job["module"], now)
        nxt = now + dt.timedelta(seconds=self._backoff(attempt)) if retry else None
        self.store.update_run(run_id, status="ESCALATED" if tripped else status, error_summary=error[-4000:], next_attempt_at=nxt, **base)
        log.warning("%s %s (run %s, attempt %s)%s", status, job["name"], run_id, attempt, " -> circuit breaker OPEN" if tripped else "")
        if tripped:
            if self.on_escalate:
                try:
                    self.on_escalate(module=job["module"], job=job, run_id=run_id, error=error, now=now)
                except Exception:
                    log.exception("escalation handler failed")
        else:
            self._notify("WARN", f"Tác vụ {job['name']} lỗi lần {attempt}", f"{status}. " + ("Sẽ thử lại." if retry else "Không thử lại ở lượt này.") + f"\n{error[-300:]}")

    # ---- the loop
    def _retries(self, job, now):
        last = self.store.last_run(job["name"])
        if not last or last["status"] not in ("DEFERRED", "FAILED", "TIMED_OUT") or not last["next_attempt_at"] or last["next_attempt_at"] > now.isoformat():
            return
        import datetime as dt
        slot = dt.datetime.fromisoformat(last["slot"])
        if self._expired(job, slot, now):
            self.store.update_run(last["run_id"], next_attempt_at=None, error_summary=(last["error_summary"] or "") + " (slot expired)")
            return
        attempt = last["attempt"] + (0 if last["status"] == "DEFERRED" else 1)
        self._consider(job, slot, now, run_id=last["run_id"], attempt=attempt, coalesced=last["coalesced_slots"])

    def tick(self, now=None):
        """One scheduling pass. Never raises: an unexpected error is logged and the next tick carries on."""
        now = now or self.clock()
        try:
            self.store.beat("daemon", os.getpid(), now, "PAUSED" if self.store.get("paused") else "OK")
            self._reap(now)
            if self.store.get("paused"):
                return
            for job in self.store.jobs(enabled_only=True):
                self._retries(job, now)
                key = f"last_eval:{job['name']}"
                last = self.store.get(key)
                self.store.put(key, now.isoformat(), now)
                if last is None:                                  # first sight of this job: start from now, never replay history
                    continue
                import datetime as dt
                slots, skipped = scheduler.due(job["schedule_spec"], dt.datetime.fromisoformat(last), now, bool(job["coalesce"]), job["valid_for_min"])
                if skipped:
                    log.info("%s: %s missed slot(s) skipped%s", job["name"], skipped, ", one catch-up run kept" if slots else "")
                for i, slot in enumerate(slots):
                    self._consider(job, slot, now, coalesced=skipped if i == len(slots) - 1 else 0)
        except Exception:
            log.exception("tick failed; continuing")

    def drain(self, now=None, timeout=3600):
        """Wait (polling) until no worker is running. Used by run-once, tests and the simulation; the timeouts still apply."""
        t0 = time.monotonic()
        while self.running and time.monotonic() - t0 < timeout:
            self._reap(now or self.clock())
            time.sleep(0.05)
        return not self.running

    def run_now(self, name, now=None):
        """Run one job immediately through the same gates (preflight, breaker, isolation)."""
        now = now or self.clock()
        job = self.store.job(name)
        if job is None:
            raise KeyError(name)
        return self._consider(job, now.replace(second=0, microsecond=0), now, manual=True)

    def run_forever(self):
        log.info("daemon started (pid %s), %s jobs", os.getpid(), len(self.store.jobs()))
        try:
            while True:
                self.tick()
                time.sleep(self.cfg["orchestrator"]["tick_seconds"])
        except KeyboardInterrupt:
            log.info("stopping")
        finally:
            for r in self.running.values():
                kill_tree(r["proc"])
            self.store.beat("daemon", os.getpid(), self.clock(), "STOPPED")
