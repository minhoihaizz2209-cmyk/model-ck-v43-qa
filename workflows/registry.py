"""Job name -> callable(ctx, slot). The worker process looks jobs up here; imports are lazy so one broken module cannot break the others."""
import importlib

JOBS = {
    "news_learn": ("knowledge.daily_learner", "run"),
    "premarket": ("workflows.weekly_pipeline", "premarket"),
    "execute": ("workflows.weekly_pipeline", "execute"),
    "market_data": ("workflows.weekly_pipeline", "market_data"),
    "eod": ("workflows.weekly_pipeline", "eod"),
    "self_check": ("workflows.self_check", "run"),
    "friday_audit": ("workflows.friday_audit", "run"),
    "weekend_evolution": ("workflows.weekend_evolution", "run"),
    "drive_sync": ("workflows.weekly_pipeline", "drive_sync"),
}


def run(name, ctx, slot):
    if name not in JOBS:
        raise KeyError(f"unknown job {name!r}; known jobs: {', '.join(sorted(JOBS))}")
    module, func = JOBS[name]
    return getattr(importlib.import_module(module), func)(ctx, slot)
