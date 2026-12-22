"""The pattern: one object that conversion writes, the editor changes and exports read.

Every object carries an `extra` dict holding fields this version doesn't know
about, so files edited by hand or by other tools lose nothing when re-saved.
"""

from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, Literal

import numpy as np
from numpy.typing import NDArray

from app.core.convert import ConversionResult, ConvertSettings
from app.core.reduce import NO_STITCH
from app.core.symbols import assign_symbols

Number = int | float
Direction = Literal["/", "\\"]
Corner = Literal["tl", "tr", "bl", "br"]
Extra = dict[str, Any]

DEFAULT_FABRIC_COUNT = 14
DEFAULT_FABRIC_COLOUR = "#F5F1E6"


def utc_now() -> str:
    """The current time as the file stores it: ISO 8601 UTC to the second, ending in Z."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class Meta:
    author: str | None = None
    notes: str | None = None
    copyright: str | None = None
    extra: Extra = field(default_factory=dict)


@dataclass
class Fabric:
    count: Number = DEFAULT_FABRIC_COUNT
    colour: str = DEFAULT_FABRIC_COLOUR
    extra: Extra = field(default_factory=dict)


@dataclass
class Settings:
    """How the pattern was converted. `background`, when set, is the file's own object:
    {"points": [[x, y], ...], "tolerance": n}, the places clicked to remove the backdrop
    (as fractions of the picture) and how far a colour may differ from them."""

    colours: int = 20
    tidy: int = 0
    dither: bool = False
    background: dict[str, Any] | None = None
    extra: Extra = field(default_factory=dict)


@dataclass
class Strands:
    full: int = 2
    partial: int = 2
    back: int = 1
    knot: int = 2
    extra: Extra = field(default_factory=dict)


@dataclass
class Thread:
    """A palette entry. Name and hex are stored as at export, so files render without the table."""

    dmc: str
    name: str
    hex: str
    symbol: str
    extra: Extra = field(default_factory=dict)


@dataclass
class HalfStitch:
    x: int
    y: int
    t: int
    dir: Direction
    strands: int | None = None
    done: bool | None = None  # stitched already; None when the file doesn't say
    extra: Extra = field(default_factory=dict)


@dataclass
class QuarterStitch:
    x: int
    y: int
    t: int
    corner: Corner
    strands: int | None = None
    done: bool | None = None  # stitched already; None when the file doesn't say
    extra: Extra = field(default_factory=dict)


@dataclass
class ThreeQuarterStitch:
    x: int
    y: int
    t: int
    dir: Direction
    corner: Corner
    strands: int | None = None
    done: bool | None = None  # stitched already; None when the file doesn't say
    extra: Extra = field(default_factory=dict)


@dataclass
class BackStitch:
    t: int
    points: list[tuple[Number, Number]]
    strands: int | None = None
    done: bool | None = None  # stitched already; None when the file doesn't say
    extra: Extra = field(default_factory=dict)


@dataclass
class Knot:
    x: Number
    y: Number
    t: int
    wraps: int
    strands: int | None = None
    done: bool | None = None  # stitched already; None when the file doesn't say
    extra: Extra = field(default_factory=dict)


@dataclass
class View:
    zoom: Number
    symbols: bool
    scroll: tuple[Number, Number]
    extra: Extra = field(default_factory=dict)


@dataclass
class Source:
    """The picture. `frame` is where it sits in stitches, (x, y, width, height) from the grid's
    top left; None means it covers the grid exactly, as it does until the canvas is resized."""

    thumbnail: str
    image: str | None = None
    frame: tuple[int, int, int, int] | None = None
    extra: Extra = field(default_factory=dict)


@dataclass
class Progress:
    """What has been stitched. `full` holds the flat indices of finished full stitches; the
    other stitches carry their own `done` flag. `parked` is the bookmarked square (x, y), and
    `log` the stitches finished on each day: {"date": "2026-12-22", "stitches": 140}."""

    full: list[int] = field(default_factory=list)
    parked: tuple[int, int] | None = None
    log: list[dict[str, Any]] | None = None
    extra: Extra = field(default_factory=dict)


@dataclass
class Pattern:
    """`full` is an (height, width) int16 array of palette indices, NO_STITCH (-1) for none."""

    name: str
    created: str
    modified: str
    full: NDArray[np.int16]
    palette: list[Thread]
    source: Source
    fabric: Fabric = field(default_factory=Fabric)
    settings: Settings = field(default_factory=Settings)
    strands: Strands = field(default_factory=Strands)
    half: list[HalfStitch] = field(default_factory=list)
    quarter: list[QuarterStitch] = field(default_factory=list)
    three_quarter: list[ThreeQuarterStitch] = field(default_factory=list)
    back: list[BackStitch] = field(default_factory=list)
    knot: list[Knot] = field(default_factory=list)
    meta: Meta | None = None
    view: View | None = None
    progress: Progress | None = None
    extra: Extra = field(default_factory=dict)
    grid_extra: Extra = field(default_factory=dict)
    stitches_extra: Extra = field(default_factory=dict)

    @property
    def width(self) -> int:
        return int(self.full.shape[1])

    @property
    def height(self) -> int:
        return int(self.full.shape[0])


def pattern_from_conversion(
    result: ConversionResult,
    *,
    name: str,
    settings: ConvertSettings,
    thumbnail: str,
    image: str | None = None,
    fabric: Fabric | None = None,
    now: str | None = None,
) -> Pattern:
    """A new pattern from a conversion, with chart symbols assigned in palette order."""
    stamp = now or utc_now()
    symbols = assign_symbols(len(result.palette))
    return Pattern(
        name=name,
        created=stamp,
        modified=stamp,
        full=np.asarray(result.grid, dtype=np.int16).copy(),
        palette=[
            Thread(dmc=t.dmc, name=t.name, hex=t.hex, symbol=s)
            for t, s in zip(result.palette, symbols, strict=True)
        ],
        source=Source(thumbnail=thumbnail, image=image),
        fabric=fabric or Fabric(),
        settings=Settings(
            colours=settings.colours,
            tidy=settings.tidy,
            dither=settings.dither,
            background=settings.background.as_dict() if settings.background else None,
        ),
    )


def reconvert(
    pattern: Pattern,
    result: ConversionResult,
    settings: ConvertSettings,
    *,
    now: str | None = None,
) -> Pattern:
    """Replace a pattern's full stitches with a new conversion, keeping everything else.

    Partial stitches, backstitch and knots stay. Their threads stay in the
    palette even if the new conversion doesn't use them, and every thread
    keeps its symbol. Cells holding partial stitches are left empty in `full`,
    as the format requires. The grid size must not change.
    """
    if result.grid.shape != pattern.full.shape:
        raise ValueError(
            f"The new conversion is {result.width} × {result.height} but the pattern is "
            f"{pattern.width} × {pattern.height}; re-convert at the same width."
        )
    old = pattern.palette
    kept_t = {s.t for s in (*pattern.half, *pattern.quarter, *pattern.three_quarter)}
    kept_t |= {s.t for s in pattern.back} | {s.t for s in pattern.knot}

    # New palette: the conversion's threads, then any thread only the other stitches use.
    new_palette: list[Thread] = []
    by_dmc: dict[str, int] = {}
    old_by_dmc = {t.dmc: t for t in old}
    for shade in result.palette:
        previous = old_by_dmc.get(shade.dmc)
        symbol = previous.symbol if previous else ""
        extra = dict(previous.extra) if previous else {}
        by_dmc[shade.dmc] = len(new_palette)
        new_palette.append(Thread(shade.dmc, shade.name, shade.hex, symbol, extra))
    for t in sorted(kept_t):
        thread = old[t]
        if thread.dmc not in by_dmc:
            by_dmc[thread.dmc] = len(new_palette)
            new_palette.append(
                Thread(thread.dmc, thread.name, thread.hex, thread.symbol, dict(thread.extra))
            )
    if len(new_palette) > 60:
        raise ValueError(
            f"That would need {len(new_palette)} threads, counting those used by partial "
            "stitches, backstitch and knots; the limit is 60. Choose fewer colours."
        )
    missing = [t for t in new_palette if not t.symbol]
    for thread, symbol in zip(
        missing, assign_symbols(len(missing), {t.symbol for t in new_palette}), strict=True
    ):
        thread.symbol = symbol

    remap = {i: by_dmc[t.dmc] for i, t in enumerate(old) if t.dmc in by_dmc}
    full = np.asarray(result.grid, dtype=np.int16).copy()
    for s in (*pattern.half, *pattern.quarter, *pattern.three_quarter):
        full[s.y, s.x] = NO_STITCH

    def moved(stitch: Any) -> Any:
        return replace(stitch, t=remap[stitch.t], extra=dict(stitch.extra))

    # Progress stays only where the cell still holds the same thread.
    progress = pattern.progress
    if progress is not None:
        old_full = pattern.full.ravel()
        new_full = full.ravel()
        same = [
            i
            for i in progress.full
            if new_full[i] != NO_STITCH and old[old_full[i]].dmc == new_palette[new_full[i]].dmc
        ]
        progress = replace(progress, full=same, extra=dict(progress.extra))

    return replace(
        pattern,
        modified=now or utc_now(),
        full=full,
        palette=new_palette,
        settings=Settings(
            colours=settings.colours,
            tidy=settings.tidy,
            dither=settings.dither,
            background=settings.background.as_dict() if settings.background else None,
            extra=dict(pattern.settings.extra),
        ),
        half=[moved(s) for s in pattern.half],
        quarter=[moved(s) for s in pattern.quarter],
        three_quarter=[moved(s) for s in pattern.three_quarter],
        back=[
            replace(s, t=remap[s.t], points=list(s.points), extra=dict(s.extra))
            for s in pattern.back
        ],
        knot=[moved(s) for s in pattern.knot],
        progress=progress,
    )


__all__ = ["NO_STITCH", "Pattern", "pattern_from_conversion", "reconvert"]


BLANK_MIN, BLANK_MAX = 5, 400


def blank_pattern(
    *,
    name: str,
    width: int,
    height: int,
    threads: list[tuple[str, str, str]],
    thumbnail: str,
    fabric: Fabric | None = None,
    now: str | None = None,
) -> Pattern:
    """A new pattern with no stitches, from (dmc, name, hex) threads, for drawing by hand."""
    if not (BLANK_MIN <= width <= BLANK_MAX and BLANK_MIN <= height <= BLANK_MAX):
        raise ValueError(f"Width and height must be {BLANK_MIN} to {BLANK_MAX} stitches.")
    if not threads:
        raise ValueError("Choose at least one thread to start with.")
    stamp = now or utc_now()
    symbols = assign_symbols(len(threads))
    return Pattern(
        name=name,
        created=stamp,
        modified=stamp,
        full=np.full((height, width), NO_STITCH, dtype=np.int16),
        palette=[
            Thread(dmc=d, name=n, hex=h, symbol=s)
            for (d, n, h), s in zip(threads, symbols, strict=True)
        ],
        source=Source(thumbnail=thumbnail),
        fabric=fabric or Fabric(),
        settings=Settings(colours=len(threads)),
    )
