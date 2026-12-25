"""Shared pytest fixtures for the V5 modules. Every test gets its own data directory; nothing touches data/ of the real system."""
import datetime as dt
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    from orchestrator import settings
    monkeypatch.setenv("AIQ_DATA_DIR", str(tmp_path))
    import os
    for k in list(os.environ):
        if k.startswith(("AIQ_", "TELEGRAM_", "DISCORD_", "DRIVE_", "LIVE_UNLOCK_")) or k in ("MAX_TIER1_TOKENS_PER_RUN", "TIER1_DAILY_TOKEN_BUDGET", "PAPER_STARTING_NAV"):
            monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("AIQ_NO_DOTENV", "1")
    monkeypatch.setenv("AIQ_DATA_DIR", str(tmp_path))
    c = settings.load(overrides={"llm": {"provider": "offline"}})
    c["resolved"]["research_db"] = str(tmp_path / "research.db")
    return c


class Clock:
    """Controllable clock: call it for now, .advance(minutes=..) or .set(datetime) to move."""

    def __init__(self, start):
        self.t = start

    def __call__(self):
        return self.t

    def advance(self, **kw):
        self.t += dt.timedelta(**kw)
        return self.t

    def set(self, t):
        self.t = t
        return t


@pytest.fixture
def clock():
    return Clock(dt.datetime(2025, 7, 21, 7, 0))        # a Monday
