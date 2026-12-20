"""The pattern: one object that conversion writes, the editor changes and exports read.

Every object carries an `extra` dict holding fields this version doesn't know
about, so files edited by hand or by other tools lose nothing when re-saved.
"""

from dataclasses import dataclass, field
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
    colours: int = 20
    tidy: int = 0
    dither: bool = False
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
    extra: Extra = field(default_factory=dict)


@dataclass
class QuarterStitch:
    x: int
    y: int
    t: int
    corner: Corner
    strands: int | None = None
    extra: Extra = field(default_factory=dict)


@dataclass
class ThreeQuarterStitch:
    x: int
    y: int
    t: int
    dir: Direction
    corner: Corner
    strands: int | None = None
    extra: Extra = field(default_factory=dict)


@dataclass
class BackStitch:
    t: int
    points: list[tuple[Number, Number]]
    strands: int | None = None
    extra: Extra = field(default_factory=dict)


@dataclass
class Knot:
    x: Number
    y: Number
    t: int
    wraps: int
    strands: int | None = None
    extra: Extra = field(default_factory=dict)


@dataclass
class View:
    zoom: Number
    symbols: bool
    scroll: tuple[Number, Number]
    extra: Extra = field(default_factory=dict)


@dataclass
class Source:
    thumbnail: str
    image: str | None = None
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
        settings=Settings(colours=settings.colours, tidy=settings.tidy, dither=settings.dither),
    )


__all__ = ["NO_STITCH", "Pattern", "pattern_from_conversion"]
