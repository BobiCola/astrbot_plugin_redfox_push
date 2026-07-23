from __future__ import annotations

import random
from datetime import datetime, timedelta


def parse_clock(value: str, fallback: tuple[int, int]) -> tuple[int, int]:
    try:
        hour, minute = (int(part) for part in value.strip().split(":", 1))
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return hour, minute
    except (AttributeError, TypeError, ValueError):
        pass
    return fallback


def _at(now: datetime, clock: tuple[int, int], day_offset: int = 0) -> datetime:
    return (now + timedelta(days=day_offset)).replace(
        hour=clock[0], minute=clock[1], second=0, microsecond=0
    )


def next_fixed_time(now: datetime, fixed_times: str) -> datetime:
    clocks = {
        parse_clock(value, (-1, -1))
        for value in str(fixed_times).split(",")
        if value.strip()
    }
    clocks.discard((-1, -1))
    if not clocks:
        clocks = {(9, 0)}
    candidates = [_at(now, clock) for clock in sorted(clocks)]
    future = [candidate for candidate in candidates if candidate > now]
    return min(future) if future else _at(now, min(clocks), 1)


def next_random_time(
    now: datetime,
    active_start: str,
    active_end: str,
    minimum_minutes: int,
    maximum_minutes: int,
    rng: random.Random | None = None,
) -> datetime:
    rng = rng or random
    start_clock = parse_clock(active_start, (8, 0))
    end_clock = parse_clock(active_end, (22, 0))
    low = max(1, int(minimum_minutes))
    high = max(low, int(maximum_minutes))
    candidate = now + timedelta(minutes=rng.randint(low, high))

    start = _at(candidate, start_clock)
    end = _at(candidate, end_clock)
    if end <= start:
        if candidate.time() < end.time():
            start -= timedelta(days=1)
        else:
            end += timedelta(days=1)

    if candidate < start:
        return start + timedelta(seconds=rng.randint(0, max(0, int((end - start).total_seconds()))))
    if candidate > end:
        next_start = _at(candidate, start_clock, 1)
        next_end = _at(candidate, end_clock, 1)
        if next_end <= next_start:
            next_end += timedelta(days=1)
        return next_start + timedelta(
            seconds=rng.randint(0, max(0, int((next_end - next_start).total_seconds())))
        )
    return candidate


def next_run(now: datetime, config: dict) -> datetime:
    if config.get("schedule_mode") == "fixed_times":
        return next_fixed_time(now, str(config.get("fixed_times", "09:00")))
    return next_random_time(
        now,
        str(config.get("active_start", "08:00")),
        str(config.get("active_end", "22:00")),
        int(config.get("min_interval_minutes", 60)),
        int(config.get("max_interval_minutes", 180)),
    )

