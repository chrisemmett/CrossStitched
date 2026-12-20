"""New patterns from a blank canvas: a grid size, fabric and starting threads, no photo."""

import re
import sqlite3
from dataclasses import dataclass

import numpy as np
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field, field_validator

from app import store
from app.api.convert import FABRIC_COUNTS, available_threads
from app.core.dmc import DmcShade
from app.core.inventory import normalise_hex
from app.core.pattern import (
    BLANK_MAX,
    BLANK_MIN,
    DEFAULT_FABRIC_COLOUR,
    Fabric,
    Pattern,
    blank_pattern,
)
from app.core.symbols import MAX_SYMBOLS
from app.export.stitch_json import encode_image, pattern_to_dict
from app.templating import Conn

router = APIRouter(prefix="/api/patterns")

THUMBNAIL_MAX = 400
DEFAULT_NAME = "Untitled design"
_SPLIT = re.compile(r"[,;\s]+")
_DMC_PREFIX = re.compile(r"^dmc[#:-]?", re.IGNORECASE)


class BlankForm(BaseModel):
    name: str = Field(DEFAULT_NAME, max_length=200)
    width: int = Field(80, ge=BLANK_MIN, le=BLANK_MAX)
    height: int = Field(60, ge=BLANK_MIN, le=BLANK_MAX)
    fabric_count: int = 14
    fabric_colour: str = DEFAULT_FABRIC_COLOUR
    threads: str = Field("", max_length=2000)

    @field_validator("fabric_count")
    @classmethod
    def _known_count(cls, value: int) -> int:
        if value not in FABRIC_COUNTS:
            raise ValueError(f"choose one of {', '.join(map(str, FABRIC_COUNTS))}")
        return value

    @field_validator("fabric_colour")
    @classmethod
    def _colour(cls, value: str) -> str:
        try:
            return normalise_hex(value)
        except ValueError as e:
            raise ValueError("choose a colour like #F5F1E6") from e


def default_threads(owned: list[DmcShade]) -> str:
    """Black and white when available, else the first two threads available."""
    codes = {t.dmc for t in owned}
    picks = [c for c in ("310", "blanc") if c in codes] or [t.dmc for t in owned[:2]]
    return ", ".join(picks)


def parse_threads(text: str, owned: list[DmcShade], full_range: bool) -> list[DmcShade]:
    """DMC numbers separated by commas or spaces, in order, each once. Raises ValueError."""
    by_code = {t.dmc.lower(): t for t in owned}
    if "blanc" in by_code:
        by_code.setdefault("white", by_code["blanc"])
    picked: list[DmcShade] = []
    unknown: list[str] = []
    for raw in _SPLIT.split(text.strip()):
        code = _DMC_PREFIX.sub("", raw).lower()
        if not code:
            continue
        shade = by_code.get(code)
        if shade is None:
            unknown.append(raw)
        elif shade not in picked:
            picked.append(shade)
    if unknown:
        where = "DMC numbers" if full_range else "threads in your inventory"
        raise ValueError(f"Not {where}: {', '.join(unknown)}.")
    if not picked:
        raise ValueError("Choose at least one thread to start with.")
    if len(picked) > MAX_SYMBOLS:
        raise ValueError(f"A pattern can have at most {MAX_SYMBOLS} threads.")
    return picked


def build(form: BlankForm, threads: list[DmcShade]) -> Pattern:
    rgb = tuple(int(form.fabric_colour[i : i + 2], 16) for i in (1, 3, 5))
    scale = THUMBNAIL_MAX / max(form.width, form.height)
    size = (max(1, round(form.height * scale)), max(1, round(form.width * scale)))
    plain = np.empty((*size, 4), dtype=np.uint8)
    plain[...] = (*rgb, 255)
    return blank_pattern(
        name=form.name.strip() or DEFAULT_NAME,
        width=form.width,
        height=form.height,
        threads=[(t.dmc, t.name, t.hex) for t in threads],
        thumbnail=encode_image(plain, THUMBNAIL_MAX),
        fabric=Fabric(count=form.fabric_count, colour=form.fabric_colour),
    )


@dataclass(frozen=True, slots=True)
class Created:
    id: int
    pattern: Pattern


def create(conn: sqlite3.Connection, form: BlankForm) -> Created:
    owned, full_range = available_threads(conn)
    pattern = build(form, parse_threads(form.threads, owned, full_range))
    return Created(store.save_new(conn, pattern), pattern)


class BlankCreated(BaseModel):
    id: int
    pattern: dict


@router.post("/blank", status_code=status.HTTP_201_CREATED)
def api_create_blank(conn: Conn, form: BlankForm) -> BlankCreated:
    """A new empty pattern, as .stitch.json content."""
    try:
        created = create(conn, form)
    except ValueError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e
    return BlankCreated(id=created.id, pattern=pattern_to_dict(created.pattern))
