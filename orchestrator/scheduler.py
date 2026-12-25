"""Schedule specs and sleep/wake coalescing. Pure functions: given the last evaluated instant and now, which slots are due?

Spec grammar: "<days> HH:MM[,HH:MM...]" where <days> is daily, a range (mon-fri, sat-sun) or a comma list (mon,wed,fri).
"""
import datetime as dt

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
MAX_LOOKBACK_DAYS = 14          # never enumerate more than two weeks of missed slots


def parse(spec):
    """Return (set of weekday indexes, sorted list of datetime.time)."""
    try:
        days_part, times_part = spec.strip().lower().split(None, 1)
        if days_part == "daily":
            days = set(range(7))
        elif "-" in days_part:
            a, b = (DAYS.index(x) for x in days_part.split("-"))
            days = {(a + i) % 7 for i in range((b - a) % 7 + 1)}
        else:
            days = {DAYS.index(x) for x in days_part.split(",")}
        times = sorted(dt.time.fromisoformat(t.strip()) for t in times_part.split(","))
        if not times:
            raise ValueError
        return days, times
    except (ValueError, IndexError):
        raise ValueError(f"invalid schedule spec: {spec!r}") from None


def slots_between(spec, after, until):
    """All scheduled instants t with after < t <= until, ascending."""
    days, times = parse(spec)
    start = max(after, until - dt.timedelta(days=MAX_LOOKBACK_DAYS))
    out, day = [], start.date()
    while day <= until.date():
        if day.weekday() in days:
            for t in times:
                slot = dt.datetime.combine(day, t)
                if start < slot <= until:
                    out.append(slot)
        day += dt.timedelta(days=1)
    return out


def due(spec, last_evaluated, now, coalesce=True, valid_for_min=0):
    """Decide what to run after a (possibly long) gap.

    Returns (slots_to_run, skipped): with coalesce, at most ONE slot (the latest) is returned and every earlier missed slot is counted as skipped.
    A slot older than valid_for_min minutes is stale and skipped too (a pre-market brief must not run after the open).
    """
    missed = slots_between(spec, last_evaluated, now)
    if not missed:
        return [], 0
    fresh = [s for s in missed if not valid_for_min or (now - s).total_seconds() <= valid_for_min * 60]
    if coalesce:
        run = fresh[-1:]
    else:
        run = fresh
    return run, len(missed) - len(run)


def next_slot(spec, now):
    days, times = parse(spec)
    for add in range(8):
        day = now.date() + dt.timedelta(days=add)
        if day.weekday() in days:
            for t in times:
                slot = dt.datetime.combine(day, t)
                if slot > now:
                    return slot
    return None
