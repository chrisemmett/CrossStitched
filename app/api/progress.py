"""Stitching progress, saved from stitch mode: what is done, the bookmark and the daily log."""

from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from app import store
from app.api.patterns import Conn, not_found
from app.core.pattern import Pattern, Progress
from app.core.progress import Stats, log_stitches, stats, tally

router = APIRouter(prefix="/api")

Index = Annotated[int, Field(ge=0)]
Day = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")]


class ProgressIn(BaseModel):
    """Everything stitched so far. `full` lists cells; the other lists hold positions in the
    pattern's own stitch lists. `base` is the `modified` time of the pattern the page loaded:
    if the pattern has changed since, nothing is saved, as the positions may have moved.
    `day` is the stitcher's own date, so the log follows their clock rather than the server's.
    """

    model_config = ConfigDict(populate_by_name=True)

    base: str | None = None
    full: list[Index] = []
    half: list[Index] = []
    quarter: list[Index] = []
    three_quarter: list[Index] = Field([], alias="threeQuarter")
    back: list[Index] = []
    knot: list[Index] = []
    parked: tuple[Index, Index] | None = None
    day: Day | None = None


class ProgressOut(BaseModel):
    modified: str
    done: int
    total: int


def today() -> date:
    return datetime.now(UTC).date()


def valid_day(day: str | None) -> str:
    """The stitcher's date if it is a real one, else today in UTC."""
    if day is not None:
        try:
            return date.fromisoformat(day).isoformat()
        except ValueError:
            pass
    return today().isoformat()


def _marked(stitches: list[Any], done: list[int], name: str) -> list[Any]:
    chosen = set(done)
    if chosen and max(chosen) >= len(stitches):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"There is no {name} number {max(chosen)} in this pattern.",
        )
    return [
        replace(s, done=True if i in chosen else (None if s.done else s.done))
        for i, s in enumerate(stitches)
    ]


def apply_progress(pattern: Pattern, body: ProgressIn) -> Pattern:
    """The pattern with its progress replaced, and today's log moved by the difference."""
    cells = pattern.full.ravel()
    full = sorted({i for i in body.full if i < len(cells) and cells[i] >= 0})
    parked = body.parked
    if parked is not None and (parked[0] >= pattern.width or parked[1] >= pattern.height):
        parked = None
    old = pattern.progress or Progress()
    new = replace(
        pattern,
        half=_marked(pattern.half, body.half, "half stitch"),
        quarter=_marked(pattern.quarter, body.quarter, "quarter stitch"),
        three_quarter=_marked(pattern.three_quarter, body.three_quarter, "three-quarter stitch"),
        back=_marked(pattern.back, body.back, "backstitch line"),
        knot=_marked(pattern.knot, body.knot, "French knot"),
        progress=replace(old, full=full, parked=parked),
    )
    delta = tally(new).done - tally(pattern).done
    progress = new.progress
    assert progress is not None
    if delta:
        log = log_stitches(old.log, valid_day(body.day), delta)
        progress = replace(progress, log=log or None)
    if not (progress.full or progress.parked or progress.log or progress.extra):
        return replace(new, progress=None)
    return replace(new, progress=progress)


def pattern_stats(pattern: Pattern) -> Stats:
    """Progress and pace as of today, or of the last day logged if the stitcher is ahead of UTC."""
    log = pattern.progress.log if pattern.progress else None
    now = today()
    if log:
        now = max(now, date.fromisoformat(log[-1]["date"]))
    return stats(tally(pattern), log, now)


@router.put("/patterns/{pattern_id}/progress")
def put_progress(conn: Conn, pattern_id: int, body: ProgressIn) -> ProgressOut:
    try:
        pattern = store.get(conn, pattern_id)
    except store.NotFound as e:
        raise not_found() from e
    if body.base is not None and body.base != pattern.modified:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This pattern has been changed somewhere else since it was opened here.",
        )
    new = apply_progress(pattern, body)
    counts = tally(new)
    return ProgressOut(
        modified=store.save(conn, pattern_id, new), done=counts.done, total=counts.total
    )
