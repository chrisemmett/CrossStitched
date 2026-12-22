"""Re-converting a saved pattern from the picture kept in its file.

Only the full stitches are replaced. Partial stitches, backstitch and knots stay, and so
does the grid size: the picture is resized to exactly the pattern's width and height, or,
once the canvas has been resized, to its frame, with the squares outside it left empty.
"""

import base64
import sqlite3
from dataclasses import dataclass

import numpy as np
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from app import store
from app.api.convert import Conn, available_threads, photo_cache
from app.api.patterns import Saved, not_found
from app.core.convert import (
    MAX_COLOURS,
    MIN_COLOURS,
    RGBA,
    Background,
    ConversionResult,
    ConvertSettings,
    convert,
    load_image,
    place_in_frame,
)
from app.core.pattern import Pattern, reconvert

router = APIRouter(prefix="/api")


class ReconvertForm(BaseModel):
    colours: int = Field(20, ge=MIN_COLOURS, le=MAX_COLOURS)
    tidy: int = Field(0, ge=0, le=2)
    dither: bool = False
    restore_background: bool = False  # stitch the backdrop that was removed when converting

    @classmethod
    def for_pattern(cls, pattern: Pattern) -> "ReconvertForm":
        s = pattern.settings
        return cls(
            colours=min(max(s.colours, MIN_COLOURS), MAX_COLOURS),
            tidy=s.tidy if s.tidy in (0, 1, 2) else 0,
            dither=s.dither,
        )


@dataclass(frozen=True, slots=True)
class Source:
    image: RGBA
    is_photo: bool  # the kept original; otherwise the small thumbnail


def source_image(pattern: Pattern) -> Source:
    """The picture to convert: the original photo if the file kept one, else the thumbnail."""
    uri = pattern.source.image or pattern.source.thumbnail
    key = f"source:{hash(uri)}"
    image = photo_cache.get(key)
    if image is None:
        try:
            data = base64.b64decode(uri.partition(",")[2], validate=False)
            image = load_image(data)
        except ValueError as e:
            raise ValueError("The picture saved in this pattern can't be read.") from e
        photo_cache.put(key, image)
    return Source(image, pattern.source.image is not None)


def has_picture(pattern: Pattern) -> bool:
    """False for a pattern started from a blank canvas: its thumbnail is plain fabric."""
    if pattern.source.image is not None:
        return True
    try:
        image = source_image(pattern).image
    except ValueError:
        return False
    flat = image.reshape(-1, image.shape[-1])
    return bool((flat != flat[0]).any())


def settings_for(pattern: Pattern, form: ReconvertForm) -> ConvertSettings:
    """The conversion that fills the picture's frame exactly, with the form's choices."""
    frame = pattern.source.frame or (0, 0, pattern.width, pattern.height)
    background = None
    if pattern.settings.background and not form.restore_background:
        background = Background.from_dict(pattern.settings.background)
    return ConvertSettings(
        width=frame[2],
        colours=form.colours,
        tidy=form.tidy,
        dither=form.dither,
        height=frame[3],
        background=background,
    )


@dataclass(frozen=True, slots=True)
class Reconverted:
    pattern: Pattern
    result: ConversionResult
    warnings: list[str]
    full_range: bool
    changed: int  # full stitches that will differ from the pattern as it is now


def run(conn: sqlite3.Connection, pattern: Pattern, form: ReconvertForm) -> Reconverted:
    """Raises ValueError with a message the stitcher can act on."""
    if not has_picture(pattern):
        raise ValueError("This pattern was started from a blank canvas: there is no picture.")
    source = source_image(pattern)
    threads, full_range = available_threads(conn)
    frame = pattern.source.frame or (0, 0, pattern.width, pattern.height)
    settings = settings_for(pattern, form)
    result = convert(source.image, threads, settings)
    if pattern.source.frame is not None:
        result = place_in_frame(result, frame, pattern.width, pattern.height)
    new = reconvert(pattern, result, settings)
    warnings = []
    if not source.is_photo:
        warnings.append(
            "This pattern didn't keep its original photo, so it is re-converted from the "
            "small preview picture saved with it. Fine detail may be lost."
        )
    if source.image.shape[1] < frame[2]:
        warnings.append(
            f"The saved picture is only {source.image.shape[1]} pixels wide, fewer than the "
            f"{frame[2]} stitches, so the result will look blocky."
        )
    old_dmc = np.array([t.dmc for t in pattern.palette] + [""], dtype=object)
    new_dmc = np.array([t.dmc for t in new.palette] + [""], dtype=object)
    changed = old_dmc[pattern.full] != new_dmc[new.full]
    return Reconverted(new, result, warnings, full_range, int(np.count_nonzero(changed)))


@router.post("/patterns/{pattern_id}/reconvert")
def api_reconvert(conn: Conn, pattern_id: int, body: ReconvertForm) -> Saved:
    """Replace the full stitches with a fresh conversion of the pattern's own picture."""
    try:
        pattern = store.get(conn, pattern_id)
    except store.NotFound as e:
        raise not_found() from e
    try:
        done = run(conn, pattern, body)
    except ValueError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e
    return Saved(modified=store.save(conn, pattern_id, done.pattern))


def read_form(data: dict[str, object]) -> ReconvertForm:
    """The settings form as posted; unticked boxes are missing, which means False."""
    fields = {k: v for k, v in data.items() if k in ReconvertForm.model_fields and v != ""}
    return ReconvertForm.model_validate(fields)
