"""How much of each thread a pattern uses, across every kind of stitch.

Skein estimates are measured in full crosses stitched with two strands, the unit the
"full stitches per skein" setting uses. Every other stitch is scaled to that unit by how
much thread it takes and how many strands it is stitched with.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import pairwise

import numpy as np

from app.core.inventory import skeins_needed
from app.core.pattern import Pattern

REFERENCE_STRANDS = 2

# Thread for one stitch, as a share of a full cross. A half stitch is one leg of a cross,
# a quarter half a leg, and a three-quarter one and a half legs. Backstitch is per square
# of line length (one pass on the front, one behind). A knot takes about as much as a cross.
HALF = 0.5
QUARTER = 0.25
THREE_QUARTER = 0.75
BACK_PER_SQUARE = 0.5
KNOT = 1.0


@dataclass(slots=True)
class ThreadUse:
    full: int = 0
    partial: int = 0
    back: int = 0
    knots: int = 0
    equivalent: float = 0.0  # full crosses at two strands

    @property
    def stitches(self) -> int:
        """Every stitch of this thread: crosses, partials, backstitches and knots."""
        return self.full + self.partial + self.back + self.knots

    @property
    def whole_equivalent(self) -> int:
        """Full crosses at two strands, rounded up (rounding noise aside)."""
        return math.ceil(round(self.equivalent, 6))

    def skeins(self, stitches_per_skein: int) -> int:
        return skeins_needed(self.whole_equivalent, stitches_per_skein)


def back_stitches(points: list[tuple[float, float]]) -> int:
    """Stitches in a backstitch line: one per square or part of a square along each segment."""
    total = 0
    for (x0, y0), (x1, y1) in pairwise(points):
        total += max(1, math.ceil(max(abs(x1 - x0), abs(y1 - y0)) - 1e-9))
    return total


def back_length(points: list[tuple[float, float]]) -> float:
    return sum(math.hypot(x1 - x0, y1 - y0) for (x0, y0), (x1, y1) in pairwise(points))


def thread_use(pattern: Pattern) -> list[ThreadUse]:
    """One entry per palette thread, in palette order."""
    use = [ThreadUse() for _ in pattern.palette]
    defaults = pattern.strands
    full = np.bincount(pattern.full[pattern.full >= 0].ravel(), minlength=len(pattern.palette))
    for u, n in zip(use, full, strict=True):
        u.full = int(n)
        u.equivalent = int(n) * defaults.full / REFERENCE_STRANDS

    def add(t: int, amount: float, strands: int | None, default: int) -> None:
        if 0 <= t < len(use):
            use[t].equivalent += amount * (strands or default) / REFERENCE_STRANDS

    for kind, share in (
        (pattern.half, HALF),
        (pattern.quarter, QUARTER),
        (pattern.three_quarter, THREE_QUARTER),
    ):
        for s in kind:
            if 0 <= s.t < len(use):
                use[s.t].partial += 1
            add(s.t, share, s.strands, defaults.partial)
    for b in pattern.back:
        if 0 <= b.t < len(use):
            use[b.t].back += back_stitches(b.points)
        add(b.t, back_length(b.points) * BACK_PER_SQUARE, b.strands, defaults.back)
    for k in pattern.knot:
        if 0 <= k.t < len(use):
            use[k.t].knots += 1
        add(k.t, KNOT, k.strands, defaults.knot)
    return use


SKEIN_NOTE = (
    "Skeins are a rough guide, at {per_skein:,} full stitches per skein with 2 strands. "
    "Other stitches and strand counts are scaled to match."
)


def preview_grid(pattern: Pattern) -> np.ndarray:
    """`full` with each partial-stitch cell given the colour that covers most of it.

    For small previews only, where one pixel is one stitch: a three-quarter stitch beats a
    half, and a half beats a quarter.
    """
    grid = pattern.full.copy()
    h, w = grid.shape
    for kind in (pattern.quarter, pattern.half, pattern.three_quarter):
        for s in kind:
            if 0 <= s.x < w and 0 <= s.y < h and 0 <= s.t < len(pattern.palette):
                grid[s.y, s.x] = s.t
    return grid
