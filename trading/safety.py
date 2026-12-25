"""Hard safety lock for the 30-day incubation. These are code constants on purpose: no .env value, flag or config file can change them.

Going live later takes ALL of: editing LIVE_TRADING_ENABLED here (a reviewed code change), two independent unlock keys, and a passing readiness scorecard.
"""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path

TRADING_MODE = "PAPER_DEMO"
LIVE_TRADING_ENABLED = False
UNLOCK_KEYS = ("LIVE_UNLOCK_KEY_OWNER", "LIVE_UNLOCK_KEY_RISK")          # two separate secrets; their SHA-256 digests live in config/live_unlock.json
SCORECARD_MAX_AGE_DAYS = 8


class LiveTradingLockedError(RuntimeError):
    """Raised by every live-broker entry point while the lock holds."""


def live_unlock_status(scorecard_path, env=None, unlock_file=None, now=None):
    """Return (unlocked, reasons). Every gate is evaluated so the caller sees everything that is missing."""
    env = os.environ if env is None else env
    reasons = []
    if TRADING_MODE != "LIVE" or not LIVE_TRADING_ENABLED:
        reasons.append(f"code lock: TRADING_MODE={TRADING_MODE}, LIVE_TRADING_ENABLED={LIVE_TRADING_ENABLED}")
    try:
        digests = json.loads(Path(unlock_file or Path(__file__).resolve().parent.parent / "config" / "live_unlock.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        digests = {}
    for key in UNLOCK_KEYS:
        value = env.get(key, "")
        if not value or not digests.get(key) or hashlib.sha256(value.encode()).hexdigest() != digests[key]:
            reasons.append(f"unlock key {key} missing or not matching config/live_unlock.json")
    try:
        card = json.loads(Path(scorecard_path).read_text(encoding="utf-8"))
        age = ((now or dt.datetime.now()) - dt.datetime.fromisoformat(card["generated_at"])).days
        if card.get("READY_FOR_SSI_INTEGRATION") is not True:
            reasons.append("readiness scorecard verdict is not READY_FOR_SSI_INTEGRATION")
        elif age > SCORECARD_MAX_AGE_DAYS:
            reasons.append(f"readiness scorecard is {age} days old")
    except (OSError, ValueError, KeyError):
        reasons.append("readiness scorecard missing or unreadable")
    return not reasons, reasons


def require_live(scorecard_path, env=None, unlock_file=None, now=None):
    ok, reasons = live_unlock_status(scorecard_path, env, unlock_file, now)
    if not ok:
        raise LiveTradingLockedError("Live trading is locked: " + "; ".join(reasons))
