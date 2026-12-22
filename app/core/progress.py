"""How far along a pattern is, and how fast it is going.

A stitch here is what the key counts: a full cross, a part stitch, a French knot, or one
square's length of backstitch. Full stitches are marked in `progress.full`; every other
stitch carries its own `done` flag. The log holds the stitches finished on each day.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import numpy as np

from app.core.pattern import Pattern
from app.core.usage import back_stitches

PACE_DAYS = 14  # the pace is the average over this many days, up to today


@dataclass(frozen=True, slots=True)
class Tally:
    """Stitches done and in all, and the same for each palette thread."""

    done: int
    total: int
    thread_done: list[int]
    thread_total: list[int]

    @property
    def remaining(self) -> int:
        return self.total - self.done

    @property
    def percent(self) -> float:
        return 100 * self.done / self.total if self.total else 0.0


def tally(pattern: Pattern) -> Tally:
    """Count every stitch and every finished one, thread by thread."""
    n = len(pattern.palette)
    flat = pattern.full.ravel()
    total = np.bincount(flat[flat >= 0], minlength=n).astype(np.int64)
    done = np.zeros(n, dtype=np.int64)
    if pattern.progress is not None and pattern.progress.full:
        marked = flat[np.asarray(pattern.progress.full, dtype=np.int64)]
        done += np.bincount(marked[marked >= 0], minlength=n)

    def add(t: int, amount: int, finished: bool | None) -> None:
        if 0 <= t < n:
            total[t] += amount
            if finished:
                done[t] += amount

    for s in (*pattern.half, *pattern.quarter, *pattern.three_quarter, *pattern.knot):
        add(s.t, 1, s.done)
    for b in pattern.back:
        add(b.t, back_stitches(b.points), b.done)
    return Tally(int(done.sum()), int(total.sum()), done.tolist(), total.tolist())


Log = Sequence[dict[str, Any]]


def log_stitches(log: Log | None, day: str, delta: int) -> list[dict[str, Any]]:
    """The log with `delta` stitches added to `day` (ISO date); a new list, oldest day first.

    Unmarking takes stitches off the day, never below zero, and a day left with none is
    dropped unless it holds fields this app doesn't know.
    """
    date.fromisoformat(day)  # raises ValueError for anything that isn't a date
    entries = [dict(e) for e in log or []]
    entry = next((e for e in entries if e["date"] == day), None)
    if entry is None:
        entry = {"date": day, "stitches": 0}
        entries.append(entry)
    entry["stitches"] = max(0, int(entry["stitches"]) + delta)
    entries = [e for e in entries if e["stitches"] > 0 or len(e) > 2]
    return sorted(entries, key=lambda e: e["date"])


@dataclass(frozen=True, slots=True)
class Stats:
    done: int
    total: int
    percent: float
    days_stitched: int
    best_day: int
    per_day: float | None  # the recent pace; None until something is logged
    finish: date | None  # when it would be done at that pace; None if unknown or done

    @property
    def remaining(self) -> int:
        return self.total - self.done

    @property
    def finished(self) -> bool:
        return self.total > 0 and self.done >= self.total


def stats(counts: Tally, log: Log | None, today: date) -> Stats:
    """Progress so far and, from the last fortnight's pace, roughly when it will be finished.

    The pace is stitches per calendar day over the last PACE_DAYS days, or since the first
    logged day if that is more recent, so a rest day slows it as it should.
    """
    days = {date.fromisoformat(e["date"]): int(e["stitches"]) for e in log or []}
    days = {d: n for d, n in days.items() if n > 0 and d <= today}
    per_day = None
    finish = None
    if days:
        start = max(min(days), today - timedelta(days=PACE_DAYS - 1))
        span = (today - start).days + 1
        recent = sum(n for d, n in days.items() if d >= start)
        per_day = recent / span
        if per_day > 0 and counts.remaining > 0:
            finish = today + timedelta(days=math.ceil(counts.remaining / per_day))
    return Stats(
        done=counts.done,
        total=counts.total,
        percent=counts.percent,
        days_stitched=len(days),
        best_day=max(days.values(), default=0),
        per_day=per_day,
        finish=finish,
    )
