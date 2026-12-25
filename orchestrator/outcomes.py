"""Outcomes a job can signal to the daemon besides plain success or an exception. Exit codes are the wire format between worker and daemon."""
EXIT_DEFERRED, EXIT_ESCALATED = 75, 76


class Deferred(Exception):
    """The job could not do useful work right now (missing fresh data, source offline). Not a failure: retried later, never counted by the breaker."""


class Escalated(Exception):
    """The job stopped cleanly and handed the task to a human / Tier 2 (for example a data volume above the Tier-1 token cap)."""

    def __init__(self, reason, handoff_path=None):
        super().__init__(reason)
        self.handoff_path = handoff_path
