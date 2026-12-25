"""Settings: config/settings.yaml overlaid with .env. Secrets come only from the environment."""
import copy
import datetime as dt
import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
ENV_OVERRIDES = {  # env var -> (section, key, cast)
    "MAX_TIER1_TOKENS_PER_RUN": ("llm", "max_tier1_tokens_per_run", int),
    "TIER1_DAILY_TOKEN_BUDGET": ("llm", "tier1_daily_token_budget", int),
    "AIQ_LLM_PROVIDER": ("llm", "provider", str),
    "PAPER_STARTING_NAV": ("paper", "starting_nav", int),
    "AIQ_MARKET_SOURCE": ("market", "live_source", str),
    "AIQ_CORE_SERVER_URL": ("orchestrator", "core_server_url", str),
}
SCHEDULE_ENV = "AIQ_SCHEDULE_"  # AIQ_SCHEDULE_PREMARKET="mon-fri 08:10" overrides one job's schedule


def load_env(path=None):
    """Read KEY=VALUE lines into os.environ without overriding variables that are already set."""
    path = Path(path or ROOT / ".env")
    if not path.exists() or os.environ.get("AIQ_NO_DOTENV"):        # simulations and tests must never pick up real tokens
        return 0
    n = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            if k.strip() and k.strip() not in os.environ:
                os.environ[k.strip()] = v.strip().strip('"').strip("'")
                n += 1
    return n


def load(path=None, overrides=None):
    """Return the settings dict. AIQ_SETTINGS points at an alternative YAML; AIQ_DATA_DIR relocates every data path (tests, simulation)."""
    load_env()
    path = Path(path or os.environ.get("AIQ_SETTINGS") or ROOT / "config" / "settings.yaml")
    cfg = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
    for env, (section, key, cast) in ENV_OVERRIDES.items():
        if os.environ.get(env):
            cfg[section][key] = cast(os.environ[env])
    for job in cfg["jobs"]:
        spec = os.environ.get(SCHEDULE_ENV + job["name"].upper())
        if spec:
            job["schedule"] = spec
    for section, values in (overrides or {}).items():
        if isinstance(values, dict) and isinstance(cfg.get(section), dict):
            cfg[section] = {**cfg[section], **values}
        else:
            cfg[section] = copy.deepcopy(values)
    base = os.environ.get("AIQ_DATA_DIR")
    cfg["root"] = str(ROOT)
    cfg["handoff_dir"] = str(base or ROOT)          # HANDOFF.md lives at the repo root; relocated with the data dir in tests and simulations
    cfg["resolved"] = {k: str(resolve(v, base)) for k, v in cfg["paths"].items()}
    if os.environ.get("AIQ_RESEARCH_DB"):               # price history is read-only, so a relocated data dir can still point at the real database
        cfg["resolved"]["research_db"] = os.environ["AIQ_RESEARCH_DB"]
    return cfg


def resolve(rel, base=None):
    """Repo-relative path, or the same path relocated under AIQ_DATA_DIR (data/x -> <base>/x, logs/x -> <base>/logs/x)."""
    p = Path(rel)
    if p.is_absolute():
        return p
    if base:
        parts = p.parts[1:] if p.parts[0] == "data" else p.parts
        return Path(base).joinpath(*parts)
    return ROOT / p


def now():
    """Vietnam local time, naive. AIQ_NOW (ISO) pins the clock for simulated runs and worker subprocesses."""
    pinned = os.environ.get("AIQ_NOW")
    if pinned:
        return dt.datetime.fromisoformat(pinned)
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=7))).replace(tzinfo=None, microsecond=0)


def holidays():
    import json
    path = ROOT / "config" / "calendar.json"
    return set(json.loads(path.read_text(encoding="utf-8")).get("holidays", [])) if path.exists() else set()
