"""Three-strike circuit breaker per module. An OPEN breaker isolates only its own module; every other module keeps running."""
import datetime as dt

from .state_store import iso


class CircuitBreaker:
    def __init__(self, store, threshold=3, cooldown_min=240):
        self.store, self.threshold, self.cooldown = store, threshold, dt.timedelta(minutes=cooldown_min)

    def _row(self, module):
        r = self.store.con.execute("SELECT * FROM circuit_breakers WHERE module_name=?", (module,)).fetchone()
        if r is None:
            self.store.con.execute("INSERT INTO circuit_breakers (module_name) VALUES (?)", (module,))
            r = self.store.con.execute("SELECT * FROM circuit_breakers WHERE module_name=?", (module,)).fetchone()
        return dict(r)

    def _event(self, module, now, event, detail=None):
        self.store.con.execute("INSERT INTO circuit_events (module_name, at, event, detail) VALUES (?,?,?,?)", (module, iso(now), event, detail))

    def state(self, module, now):
        """Current state; an OPEN breaker whose cooldown has passed becomes HALF_OPEN (one trial run allowed)."""
        r = self._row(module)
        if r["state"] == "OPEN" and r["cooldown_until"] and iso(now) >= r["cooldown_until"]:
            self.store.con.execute("UPDATE circuit_breakers SET state='HALF_OPEN' WHERE module_name=?", (module,))
            self._event(module, now, "HALF_OPEN", "cooldown elapsed")
            return "HALF_OPEN"
        return r["state"]

    def allows(self, module, now):
        return self.state(module, now) != "OPEN"

    def success(self, module, now):
        r = self._row(module)
        if r["state"] != "CLOSED" or r["consecutive_failures"]:
            self.store.con.execute("UPDATE circuit_breakers SET consecutive_failures=0, state='CLOSED', opened_at=NULL, cooldown_until=NULL WHERE module_name=?", (module,))
            if r["state"] != "CLOSED":
                self._event(module, now, "CLOSED", "trial run succeeded")

    def failure(self, module, now, error):
        """Record one failure. Returns True exactly when this failure trips the breaker to OPEN."""
        r = self._row(module)
        n = r["consecutive_failures"] + 1
        trip = n >= self.threshold or r["state"] == "HALF_OPEN"
        already_open = r["state"] == "OPEN"
        if trip and not already_open:
            self.store.con.execute("UPDATE circuit_breakers SET consecutive_failures=?, state='OPEN', opened_at=?, cooldown_until=?, last_error=? WHERE module_name=?",
                                   (n, iso(now), iso(now + self.cooldown), str(error)[:2000], module))
            self._event(module, now, "OPEN", str(error)[:500])
            return True
        self.store.con.execute("UPDATE circuit_breakers SET consecutive_failures=?, last_error=? WHERE module_name=?", (n, str(error)[:2000], module))
        return False

    def trip(self, module, now, reason):
        """Open the breaker at once (a job escalated to Tier 2: the module waits for a human or for the cooldown)."""
        self._row(module)
        self.store.con.execute("UPDATE circuit_breakers SET state='OPEN', opened_at=?, cooldown_until=?, last_error=? WHERE module_name=?", (iso(now), iso(now + self.cooldown), str(reason)[:2000], module))
        self._event(module, now, "OPEN", "escalated: " + str(reason)[:400])

    def reset(self, module, now, by="human"):
        self._row(module)
        self.store.con.execute("UPDATE circuit_breakers SET consecutive_failures=0, state='CLOSED', opened_at=NULL, cooldown_until=NULL WHERE module_name=?", (module,))
        self._event(module, now, "RESET", by)

    def all(self):
        return [dict(r) for r in self.store.con.execute("SELECT * FROM circuit_breakers ORDER BY module_name")]

    def opened_since(self, since):
        return [dict(r) for r in self.store.con.execute("SELECT * FROM circuit_events WHERE event='OPEN' AND at>=? ORDER BY at", (iso(since),))]
