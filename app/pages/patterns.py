"""Saved patterns: a read-only view (the editor comes later) and the .stitch.json download."""

import re
import sqlite3
from dataclasses import dataclass

import numpy as np
from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import HTMLResponse, Response

from app import db
from app.api.convert import available_threads
from app.api.inventory import get_stitches_per_skein
from app.core.inventory import shortfalls, skeins_needed
from app.core.pattern import Pattern, Thread
from app.core.preview import chart_pages, finished_size, png_data_uri, render_grid
from app.core.reduce import confetti_score
from app.core.symbols import MAX_SYMBOLS, SYMBOLS
from app.export.stitch_json import read_stitch_json
from app.templating import Conn, templates

router = APIRouter()


@dataclass(frozen=True, slots=True)
class KeyRow:
    thread: Thread
    stitches: int
    skeins: int
    owned: float | None
    in_inventory: bool
    short: bool


def load_pattern(conn: sqlite3.Connection, pattern_id: int) -> tuple[str, Pattern]:
    row = db.get_pattern(conn, pattern_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "There is no pattern with that number.")
    return row["data"], read_stitch_json(row["data"])


def full_stitch_counts(pattern: Pattern) -> list[int]:
    counts = np.bincount(pattern.full[pattern.full >= 0].ravel(), minlength=len(pattern.palette))
    return [int(c) for c in counts]


@router.get("/patterns/{pattern_id}", response_class=HTMLResponse)
def pattern_page(request: Request, conn: Conn, pattern_id: int) -> HTMLResponse:
    _, pattern = load_pattern(conn, pattern_id)
    per_skein = get_stitches_per_skein(conn)
    owned = {item.dmc: item.quantity for item in db.get_inventory(conn)}
    counts = full_stitch_counts(pattern)
    short = {
        s.dmc
        for s in shortfalls(
            {t.dmc: c for t, c in zip(pattern.palette, counts, strict=True)}, owned, per_skein
        )
    }
    key = [
        KeyRow(t, c, skeins_needed(c, per_skein), owned.get(t.dmc), t.dmc in owned, t.dmc in short)
        for t, c in zip(pattern.palette, counts, strict=True)
    ]
    image = render_grid(pattern.full, [t.hex for t in pattern.palette], pattern.fabric.colour)
    context = {
        "id": pattern_id,
        "pattern": pattern,
        "image": png_data_uri(image),
        "size": finished_size(pattern.width, pattern.height, pattern.fabric.count).describe(),
        "pages": chart_pages(pattern.width, pattern.height),
        "confetti": confetti_score(pattern.full),
        "key": key,
        "shortfalls": [row for row in key if row.short],
        "total": sum(counts),
    }
    return templates.TemplateResponse(request, "pattern.html", context)


def download_name(name: str) -> str:
    """Plain ASCII, so every browser and file system takes it."""
    stem = re.sub(r"[^A-Za-z0-9\- ]+", "", name).strip() or "pattern"
    return f"{stem}.stitch.json"


@router.get("/patterns/{pattern_id}/download")
def download(conn: Conn, pattern_id: int) -> Response:
    """The saved file exactly as stored."""
    data, pattern = load_pattern(conn, pattern_id)
    filename = download_name(pattern.name)
    return Response(
        data,
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/patterns/{pattern_id}/edit", response_class=HTMLResponse)
def editor_page(request: Request, conn: Conn, pattern_id: int) -> HTMLResponse:
    """The editor. editor.js loads the stitches from the API and builds the thread list."""
    _, pattern = load_pattern(conn, pattern_id)
    counts = full_stitch_counts(pattern)
    owned, full_range = available_threads(conn)
    context = {
        "id": pattern_id,
        "pattern": pattern,
        "used": sum(1 for c in counts if c),
        "total": sum(counts),
        "size": finished_size(pattern.width, pattern.height, pattern.fabric.count).describe(),
        "editor_data": {
            # Threads she can add: her inventory, or every shade when she has none listed.
            "addable": [{"dmc": t.dmc, "name": t.name, "hex": t.hex} for t in owned],
            "owned": None if full_range else [t.dmc for t in owned],
            "symbols": list(SYMBOLS),
            "maxThreads": MAX_SYMBOLS,
        },
    }
    return templates.TemplateResponse(request, "editor.html", context)


def ink_for(hex_colour: str) -> str:
    """Black or white, whichever reads better on the thread colour (WCAG relative luminance)."""
    r, g, b = (int(hex_colour[i : i + 2], 16) / 255 for i in (1, 3, 5))

    def linear(c: float) -> float:
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    luminance = 0.2126 * linear(r) + 0.7152 * linear(g) + 0.0722 * linear(b)
    return "#000000" if luminance > 0.179 else "#FFFFFF"
