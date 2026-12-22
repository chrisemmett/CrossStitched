"""Converting photos into patterns: the JSON API and the shared steps the pages use."""

import re
import sqlite3
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import PurePath
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from pydantic import BaseModel, Field, ValidationError, model_validator

from app import db, store
from app.api.inventory import shades
from app.core.convert import (
    DEFAULT_TOLERANCE,
    MAX_BACKGROUND_POINTS,
    MAX_COLOURS,
    MAX_TOLERANCE,
    MAX_WIDTH,
    MIN_COLOURS,
    MIN_TOLERANCE,
    MIN_WIDTH,
    RGBA,
    Background,
    ConversionResult,
    ConvertSettings,
    Crop,
    convert,
    load_image,
)
from app.core.dmc import DmcShade
from app.core.pattern import Fabric, Pattern, pattern_from_conversion, utc_now
from app.core.preview import WIDE_GRID_WARNING, chart_pages
from app.core.suggest import Suggestion, suggest_threads
from app.export.stitch_json import (
    IMAGE_MAX,
    THUMBNAIL_MAX,
    encode_image,
    pattern_to_dict,
)

router = APIRouter(prefix="/api")
Conn = Annotated[sqlite3.Connection, Depends(db.get_connection)]

MAX_UPLOAD_BYTES = 25 * 1024 * 1024
WORKING_SIZE = IMAGE_MAX  # photos are shrunk to this on arrival: plenty for a 400-stitch grid
UPLOAD_LIFETIME = timedelta(days=1)
FABRIC_COUNTS = (11, 14, 16, 18)
MAX_TRIM = 95  # percent: at least 5% of the picture is kept each way


class ConvertForm(BaseModel):
    """Everything the user can set before converting, with the spec's defaults."""

    name: str = Field("", max_length=200)
    width: int = Field(100, ge=MIN_WIDTH, le=MAX_WIDTH)
    colours: int = Field(20, ge=MIN_COLOURS, le=MAX_COLOURS)
    tidy: int = Field(0, ge=0, le=2)
    dither: bool = False
    fabric_count: int = 14
    # The crop, as percent of the picture taken off each edge. Fractions are
    # fine: the crop is drawn by dragging a marquee over the photo.
    trim_left: float = Field(0, ge=0, le=MAX_TRIM)
    trim_right: float = Field(0, ge=0, le=MAX_TRIM)
    trim_top: float = Field(0, ge=0, le=MAX_TRIM)
    trim_bottom: float = Field(0, ge=0, le=MAX_TRIM)
    keep_photo: bool = False
    # The backdrop to leave unstitched: the places clicked, as "x,y;x,y" in percent of the
    # whole picture, and how far a colour may be from the clicked one and still go.
    background: str = Field("", max_length=400)
    tolerance: int = Field(DEFAULT_TOLERANCE, ge=MIN_TOLERANCE, le=MAX_TOLERANCE)

    @model_validator(mode="after")
    def _background_is_points(self) -> "ConvertForm":
        self.background_points()
        return self

    def background_points(self) -> list[tuple[float, float]]:
        """The clicked places, in percent of the whole picture. Raises ValueError."""
        points = []
        for part in filter(None, (p.strip() for p in self.background.split(";"))):
            try:
                x, y = (float(v) for v in part.split(","))
            except ValueError:
                raise ValueError("The background places should look like 12.5,40;80,3.") from None
            if not (0 <= x <= 100 and 0 <= y <= 100):
                raise ValueError("A background place must lie inside the picture.")
            points.append((x, y))
        if len(points) > MAX_BACKGROUND_POINTS:
            raise ValueError(f"Pick the background in at most {MAX_BACKGROUND_POINTS} places.")
        return points

    def background_in_crop(self) -> Background | None:
        """The clicked places as fractions of the cropped picture; those cropped away are
        dropped. None when the background stays."""
        wide = 100 - self.trim_left - self.trim_right
        high = 100 - self.trim_top - self.trim_bottom
        inside = [
            ((x - self.trim_left) / wide, (y - self.trim_top) / high)
            for x, y in self.background_points()
        ]
        inside = [(x, y) for x, y in inside if 0 <= x <= 1 and 0 <= y <= 1]
        return Background(tuple(inside), self.tolerance) if inside else None

    @model_validator(mode="after")
    def _crop_keeps_something(self) -> "ConvertForm":
        if (
            self.trim_left + self.trim_right > MAX_TRIM
            or self.trim_top + self.trim_bottom > MAX_TRIM
        ):
            raise ValueError(
                f"The crop must keep at least {100 - MAX_TRIM}% of the picture each way."
            )
        return self

    def settings(self, image_width: int, image_height: int) -> ConvertSettings:
        if self.fabric_count not in FABRIC_COUNTS:
            raise ValueError("Fabric count must be 11, 14, 16 or 18.")
        return ConvertSettings(
            width=self.width,
            colours=self.colours,
            tidy=self.tidy,
            dither=self.dither,
            crop=self.crop(image_width, image_height),
            background=self.background_in_crop(),
        )

    def crop(self, image_width: int, image_height: int) -> Crop | None:
        if not (self.trim_left or self.trim_right or self.trim_top or self.trim_bottom):
            return None
        left = round(image_width * self.trim_left / 100)
        right = image_width - round(image_width * self.trim_right / 100)
        top = round(image_height * self.trim_top / 100)
        bottom = image_height - round(image_height * self.trim_bottom / 100)
        return Crop(left, top, max(right, left + 1), max(bottom, top + 1))


def form_errors(error: ValidationError) -> str:
    """One readable line per bad field."""
    labels = {
        "width": "Grid width",
        "colours": "Colours",
        "tidy": "Tidy",
        "fabric_count": "Fabric count",
        "name": "Name",
        "tolerance": "How much background to remove",
    }
    lines = []
    for e in error.errors():
        field = str(e["loc"][-1]) if e["loc"] else ""
        if not field:  # a rule across fields, such as the crop: its message stands alone
            lines.append(e["msg"].removeprefix("Value error, "))
            continue
        label = labels.get(field, field.replace("_", " ").capitalize())
        lines.append(f"{label}: {e['msg'].removeprefix('Input should be ').lower()}")
    return "; ".join(lines)


# Uploads


class _Cache:
    """The last few decoded photos, so the live preview doesn't decode on every change."""

    def __init__(self, size: int = 4) -> None:
        self.size = size
        self.items: OrderedDict[str, RGBA] = OrderedDict()

    def get(self, key: str) -> RGBA | None:
        if key in self.items:
            self.items.move_to_end(key)
        return self.items.get(key)

    def put(self, key: str, value: RGBA) -> None:
        self.items[key] = value
        self.items.move_to_end(key)
        while len(self.items) > self.size:
            self.items.popitem(last=False)

    def drop(self, key: str) -> None:
        self.items.pop(key, None)


photo_cache = _Cache()


@dataclass(frozen=True, slots=True)
class Upload:
    id: str
    filename: str
    image: RGBA


def default_name(filename: str) -> str:
    stem = re.sub(r"[_\-.]+", " ", PurePath(filename).stem).strip()
    return (stem[:1].upper() + stem[1:]) if stem else "Untitled pattern"


async def read_photo(file: UploadFile) -> bytes:
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "That picture is over 25 MB.")
    if not data:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Choose a picture to convert.")
    return data


def store_upload(conn: sqlite3.Connection, filename: str, data: bytes) -> Upload:
    """Check the photo opens, then keep it until it becomes a pattern. Clears out stale ones."""
    try:
        image = load_image(data, max_side=WORKING_SIZE)
    except ValueError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e
    cutoff = (datetime.now(UTC) - UPLOAD_LIFETIME).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.delete_uploads_before(conn, cutoff)
    upload_id = uuid.uuid4().hex
    db.add_upload(conn, upload_id, filename or "photo", data, utc_now())
    photo_cache.put(upload_id, image)
    return Upload(upload_id, filename or "photo", image)


def get_upload(conn: sqlite3.Connection, upload_id: str) -> Upload:
    row = db.get_upload(conn, upload_id)
    if row is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "That photo is no longer here. Photos are kept for a day; please upload it again.",
        )
    image = photo_cache.get(upload_id)
    if image is None:
        image = load_image(row["data"], max_side=WORKING_SIZE)
        photo_cache.put(upload_id, image)
    return Upload(row["id"], row["filename"], image)


def discard_upload(conn: sqlite3.Connection, upload_id: str) -> None:
    db.delete_upload(conn, upload_id)
    photo_cache.drop(upload_id)


# Converting


def available_threads(conn: sqlite3.Connection) -> tuple[list[DmcShade], bool]:
    """The inventory with the user's colour overrides applied, and whether it is the full DMC range.

    With no inventory imported, every DMC shade is available (the owner's decision), so a
    newcomer can try the app before typing in their threads.
    """
    table = shades(conn)
    owned = [table[item.dmc] for item in db.get_inventory(conn) if item.dmc in table]
    if owned:
        return owned, False
    return list(table.values()), True


def suggestions(
    conn: sqlite3.Connection, image: RGBA, settings: ConvertSettings
) -> list[Suggestion]:
    """Threads not in the inventory that would each bring this conversion closer to the
    picture. None while every shade counts as owned: there is nothing left to buy."""
    owned, full_range = available_threads(conn)
    if full_range:
        return []
    have = {t.dmc for t in owned}
    others = [t for t in shades(conn).values() if t.dmc not in have]
    return suggest_threads(image, owned, others, settings)


@dataclass(frozen=True, slots=True)
class Preview:
    result: ConversionResult
    settings: ConvertSettings
    cropped: RGBA
    warnings: list[str]
    full_range: bool


def cropped_image(image: RGBA, crop: Crop | None) -> RGBA:
    if crop is None:
        return image
    return image[crop.top : crop.bottom, crop.left : crop.right]


def run(conn: sqlite3.Connection, image: RGBA, form: ConvertForm) -> Preview:
    """Convert with the owned threads, or every DMC shade if none are listed.

    Raises ValueError with a message the user can act on.
    """
    threads, full_range = available_threads(conn)
    h, w = image.shape[:2]
    settings = form.settings(w, h)
    cropped = cropped_image(image, settings.crop)
    result = convert(image, threads, settings)

    warnings = []
    if result.width > WIDE_GRID_WARNING:
        pages = chart_pages(result.width, result.height)
        warnings.append(
            f"A grid over {WIDE_GRID_WARNING} stitches wide makes a big chart (about {pages} "
            "pages) and the editor may feel slower."
        )
    if cropped.shape[1] < result.width:
        warnings.append(
            f"The picture is only {cropped.shape[1]} pixels wide, fewer than the "
            f"{result.width} stitches asked for, so the pattern will look blocky."
        )
    return Preview(result, settings, cropped, warnings, full_range)


def build_pattern(upload: Upload, form: ConvertForm, preview: Preview) -> Pattern:
    return pattern_from_conversion(
        preview.result,
        name=form.name.strip() or default_name(upload.filename),
        settings=preview.settings,
        thumbnail=encode_image(preview.cropped, THUMBNAIL_MAX),
        image=encode_image(preview.cropped, IMAGE_MAX) if form.keep_photo else None,
        fabric=Fabric(count=form.fabric_count),
    )


@dataclass(frozen=True, slots=True)
class Created:
    id: int
    pattern: Pattern
    preview: Preview


def create_from_upload(conn: sqlite3.Connection, upload: Upload, form: ConvertForm) -> Created:
    """Convert, save the pattern, and drop the photo (unless chosen to be kept in the file)."""
    preview = run(conn, upload.image, form)
    pattern = build_pattern(upload, form, preview)
    pattern_id = store.save_new(conn, pattern)
    discard_upload(conn, upload.id)
    return Created(pattern_id, pattern, preview)


# JSON API


class ConvertResponse(BaseModel):
    id: int
    name: str
    width: int
    height: int
    colours: int
    confetti: int
    notes: list[str]
    warnings: list[str]
    full_range: bool
    pattern: dict[str, Any]


@router.post("/convert")
async def api_convert(
    conn: Conn,
    file: Annotated[UploadFile, File()],
    name: Annotated[str, Form()] = "",
    width: Annotated[int, Form()] = 100,
    colours: Annotated[int, Form()] = 20,
    tidy: Annotated[int, Form()] = 0,
    dither: Annotated[bool, Form()] = False,
    fabric_count: Annotated[int, Form()] = 14,
    trim_left: Annotated[float, Form()] = 0,
    trim_right: Annotated[float, Form()] = 0,
    trim_top: Annotated[float, Form()] = 0,
    trim_bottom: Annotated[float, Form()] = 0,
    keep_photo: Annotated[bool, Form()] = False,
    background: Annotated[str, Form()] = "",
    tolerance: Annotated[int, Form()] = DEFAULT_TOLERANCE,
) -> ConvertResponse:
    """Image and settings in, a new saved pattern out (as .stitch.json content)."""
    try:
        form = ConvertForm(
            name=name, width=width, colours=colours, tidy=tidy, dither=dither,
            fabric_count=fabric_count, trim_left=trim_left, trim_right=trim_right,
            trim_top=trim_top, trim_bottom=trim_bottom, keep_photo=keep_photo,
            background=background, tolerance=tolerance,
        )  # fmt: skip
    except ValidationError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, form_errors(e)) from e
    upload = store_upload(conn, file.filename or "photo", await read_photo(file))
    try:
        created = create_from_upload(conn, upload, form)
    except ValueError as e:
        discard_upload(conn, upload.id)
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e
    result = created.preview.result
    return ConvertResponse(
        id=created.id,
        name=created.pattern.name,
        width=result.width,
        height=result.height,
        colours=len(result.palette),
        confetti=result.confetti,
        notes=result.notes,
        warnings=created.preview.warnings,
        full_range=created.preview.full_range,
        pattern=pattern_to_dict(created.pattern),
    )
