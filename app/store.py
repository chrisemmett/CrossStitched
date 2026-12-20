"""Saved patterns: the one place that writes them, so the list summary always matches the file."""

import base64
import json
import sqlite3
from dataclasses import dataclass, replace

import numpy as np

from app import db
from app.core.pattern import Pattern, utc_now
from app.export.stitch_json import read_stitch_json, write_stitch_json

MAX_IMPORT_BYTES = 30 * 1024 * 1024
COPY_PREFIX = "Copy of "


class NotFound(LookupError):
    pass


@dataclass(frozen=True, slots=True)
class Summary:
    width: int
    height: int
    colours: int
    stitches: int
    has_photo: bool
    thumbnail: str


def summarise(pattern: Pattern) -> Summary:
    return Summary(
        width=pattern.width,
        height=pattern.height,
        colours=len(pattern.palette),
        stitches=int(np.count_nonzero(pattern.full >= 0)),
        has_photo=pattern.source.image is not None,
        thumbnail=pattern.source.thumbnail,
    )


def _summary_json(pattern: Pattern) -> str:
    s = summarise(pattern)
    return json.dumps(
        {
            "width": s.width,
            "height": s.height,
            "colours": s.colours,
            "stitches": s.stitches,
            "has_photo": s.has_photo,
            "thumbnail": s.thumbnail,
        }
    )


def get_text(conn: sqlite3.Connection, pattern_id: int) -> str:
    row = db.get_pattern(conn, pattern_id)
    if row is None:
        raise NotFound(pattern_id)
    return str(row["data"])


def get(conn: sqlite3.Connection, pattern_id: int) -> Pattern:
    return read_stitch_json(get_text(conn, pattern_id))


def save_new(conn: sqlite3.Connection, pattern: Pattern) -> int:
    """Store a pattern as it is, `modified` included."""
    return db.add_pattern(
        conn,
        pattern.name,
        pattern.created,
        pattern.modified,
        write_stitch_json(pattern, modified=pattern.modified),
        _summary_json(pattern),
    )


def save(conn: sqlite3.Connection, pattern_id: int, pattern: Pattern) -> str:
    """Store a changed pattern, stamping it modified now. Returns the new `modified`."""
    modified = utc_now()
    found = db.update_pattern(
        conn,
        pattern_id,
        pattern.name,
        modified,
        write_stitch_json(pattern, modified=modified),
        _summary_json(replace(pattern, modified=modified)),
    )
    if not found:
        raise NotFound(pattern_id)
    return modified


def summary(conn: sqlite3.Connection, row: sqlite3.Row) -> Summary:
    """A listed pattern's summary, worked out (and kept) the first time it is needed."""
    raw = row["summary"]
    if raw is None:
        pattern = get(conn, int(row["id"]))
        raw = _summary_json(pattern)
        db.set_pattern_summary(conn, int(row["id"]), raw)
    return Summary(**json.loads(raw))


def thumbnail_bytes(conn: sqlite3.Connection, pattern_id: int) -> tuple[bytes, str]:
    """The thumbnail image and its media type, from the summary rather than the whole file."""
    row = db.get_pattern(conn, pattern_id)
    if row is None:
        raise NotFound(pattern_id)
    uri = summary(conn, row).thumbnail
    header, _, data = uri.partition(",")
    media = header.removeprefix("data:").split(";")[0] or "image/jpeg"
    return base64.b64decode(data), media


def rename(conn: sqlite3.Connection, pattern_id: int, name: str) -> str:
    pattern = get(conn, pattern_id)
    return save(conn, pattern_id, replace(pattern, name=name))


def duplicate(conn: sqlite3.Connection, pattern_id: int) -> int:
    pattern = get(conn, pattern_id)
    now = utc_now()
    name = pattern.name if pattern.name.startswith(COPY_PREFIX) else COPY_PREFIX + pattern.name
    return save_new(conn, replace(pattern, name=name[:200], created=now, modified=now))


def delete(conn: sqlite3.Connection, pattern_id: int) -> None:
    if not db.delete_pattern(conn, pattern_id):
        raise NotFound(pattern_id)


def import_file(conn: sqlite3.Connection, data: bytes) -> int:
    """Check a .stitch.json file and store it as a new pattern. Raises StitchFileError.

    The file is stored as read, `modified` included: importing is not an edit, so exporting
    it again gives the same file.
    """
    return save_new(conn, read_stitch_json(data))


def export_text(conn: sqlite3.Connection, pattern_id: int, *, photo: bool = True) -> str:
    """The file to download. Without the photo, `source.image` is left out (the thumbnail stays)."""
    text = get_text(conn, pattern_id)
    if photo:
        return text
    pattern = read_stitch_json(text)
    if pattern.source.image is None:
        return text
    trimmed = replace(pattern, source=replace(pattern.source, image=None))
    return write_stitch_json(trimmed, modified=pattern.modified)


def download_name(name: str) -> str:
    """Plain ASCII, so every browser and file system takes it."""
    stem = "".join(c for c in name if c.isascii() and (c.isalnum() or c in " -")).strip()
    return f"{stem or 'pattern'}.stitch.json"
