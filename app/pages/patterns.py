"""Saved patterns: the list (home page), the view, the editor page, import and download."""

import sqlite3
from dataclasses import dataclass, replace
from typing import Annotated

import numpy as np
from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from numpy.typing import NDArray
from PIL import Image
from starlette.datastructures import UploadFile as StarletteUploadFile

from app import db, store
from app.api import charts
from app.api import patterns as patterns_api
from app.api import progress as progress_api
from app.api import reconvert as reconvert_api
from app.api.convert import available_threads
from app.api.inventory import get_stitches_per_skein
from app.core.inventory import normalise_hex, shortfalls
from app.core.pattern import Pattern, Thread
from app.core.preview import chart_pages, finished_size, png_data_uri, render_grid
from app.core.realistic import jpeg_bytes, picture_margin, png_bytes, render_realistic
from app.core.reduce import confetti_score
from app.core.symbols import MAX_SYMBOLS, SYMBOLS
from app.core.usage import SKEIN_NOTE, preview_grid, thread_use
from app.export.stitch_json import StitchFileError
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


def load_pattern(conn: sqlite3.Connection, pattern_id: int) -> Pattern:
    try:
        return store.get(conn, pattern_id)
    except store.NotFound as e:
        raise patterns_api.not_found() from e


def full_stitch_counts(pattern: Pattern) -> list[int]:
    counts = np.bincount(pattern.full[pattern.full >= 0].ravel(), minlength=len(pattern.palette))
    return [int(c) for c in counts]


@router.get("/patterns/{pattern_id}", response_class=HTMLResponse)
def pattern_page(request: Request, conn: Conn, pattern_id: int) -> HTMLResponse:
    pattern = load_pattern(conn, pattern_id)
    per_skein = get_stitches_per_skein(conn)
    owned = {item.dmc: item.quantity for item in db.get_inventory(conn)}
    use = thread_use(pattern)
    equivalents = {t.dmc: u.whole_equivalent for t, u in zip(pattern.palette, use, strict=True)}
    short = {s.dmc for s in shortfalls(equivalents, owned, per_skein)}
    key = [
        KeyRow(t, u.stitches, u.skeins(per_skein), owned.get(t.dmc), t.dmc in owned, t.dmc in short)
        for t, u in zip(pattern.palette, use, strict=True)
    ]
    image = render_grid(
        preview_grid(pattern), [t.hex for t in pattern.palette], pattern.fabric.colour
    )
    margin = picture_margin(pattern.width, pattern.height)
    context = {
        "id": pattern_id,
        "pattern": pattern,
        "cloth_width": pattern.width + 2 * margin,
        "cloth_height": pattern.height + 2 * margin,
        "image": png_data_uri(image),
        "has_picture": reconvert_api.has_picture(pattern),
        "size": finished_size(pattern.width, pattern.height, pattern.fabric.count).describe(),
        "pages": chart_pages(pattern.width, pattern.height),
        "confetti": confetti_score(pattern.full),
        "key": key,
        "shortfalls": [row for row in key if row.short],
        "total": sum(u.stitches for u in use),
        "skein_note": SKEIN_NOTE.format(per_skein=per_skein),
        "defaults": charts.get_defaults(conn),
        "meta_author": (pattern.meta.author if pattern.meta else None) or "",
        "meta_copyright": (pattern.meta.copyright if pattern.meta else None) or "",
        "credits_saved": request.query_params.get("done") == "credits",
        "fabric_saved": request.query_params.get("done") == "fabric",
        "is_copy": request.query_params.get("done") == "duplicated",
        "stats": progress_api.pattern_stats(pattern),
    }
    return templates.TemplateResponse(request, "pattern.html", context)


VIEW_SIDE = 1600  # the stitched picture on the pattern's page, pixels on its long edge
DETAIL_SIDE = 3200  # and the one fetched to zoom in on
CARD_SIDE = 800  # the small one on the home page's cards, sharp on a high-density screen


def _stitched(pattern: Pattern, max_side: int) -> NDArray[np.uint8]:
    margin = picture_margin(pattern.width, pattern.height)
    return render_realistic(pattern, margin=margin, max_side=max_side)


@router.get("/patterns/{pattern_id}/stitched.jpg")
def stitched_view(conn: Conn, pattern_id: int, detail: bool = False) -> Response:
    """The pattern drawn as thread on fabric, for the pattern's page: the whole piece, or
    with `detail` the larger picture to zoom in on."""
    pattern = load_pattern(conn, pattern_id)
    data = jpeg_bytes(_stitched(pattern, DETAIL_SIDE if detail else VIEW_SIDE))
    headers = {"Cache-Control": "private, max-age=3600"}  # the page's link changes on save
    return Response(data, media_type="image/jpeg", headers=headers)


@router.get("/patterns/{pattern_id}/card.jpg")
def card_picture(conn: Conn, pattern_id: int) -> Response:
    """The stitched picture again, small, for the pattern's card on the home page."""
    pattern = load_pattern(conn, pattern_id)
    headers = {"Cache-Control": "private, max-age=3600"}  # the card's link changes on save
    picture = Image.fromarray(_stitched(pattern, CARD_SIDE), mode="RGB")
    picture.thumbnail((CARD_SIDE, CARD_SIDE))  # a very big pattern is drawn larger than asked
    return Response(jpeg_bytes(np.asarray(picture)), media_type="image/jpeg", headers=headers)


@router.get("/patterns/{pattern_id}/stitched.png")
def stitched_picture(conn: Conn, pattern_id: int, download: bool = False) -> Response:
    """The same picture without loss, at its largest; with `download` it comes as a file."""
    pattern = load_pattern(conn, pattern_id)
    headers = {"Cache-Control": "private, max-age=3600"}
    if download:
        name = store.download_name(pattern.name).removesuffix(".stitch.json") + ".png"
        headers = {"Content-Disposition": f'attachment; filename="{name}"'}
    data = png_bytes(_stitched(pattern, DETAIL_SIDE))
    return Response(data, media_type="image/png", headers=headers)


@router.post("/patterns/{pattern_id}/fabric")
def save_fabric(
    conn: Conn, pattern_id: int, colour: Annotated[str, Form(max_length=20)]
) -> RedirectResponse:
    """Change the fabric colour the pattern is shown and drawn on."""
    pattern = load_pattern(conn, pattern_id)
    try:
        hex_colour = normalise_hex(colour)
    except ValueError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e
    store.save(
        conn, pattern_id, replace(pattern, fabric=replace(pattern.fabric, colour=hex_colour))
    )
    return RedirectResponse(f"/patterns/{pattern_id}?done=fabric", status.HTTP_303_SEE_OTHER)


@router.post("/patterns/{pattern_id}/credits")
def save_credits(
    conn: Conn,
    pattern_id: int,
    author: Annotated[str, Form(max_length=200)] = "",
    copyright: Annotated[str, Form(max_length=300)] = "",
) -> RedirectResponse:
    try:
        charts.save_credits(conn, pattern_id, charts.CreditsIn(author=author, copyright=copyright))
    except store.NotFound as e:
        raise patterns_api.not_found() from e
    return RedirectResponse(f"/patterns/{pattern_id}?done=credits", status.HTTP_303_SEE_OTHER)


@router.get("/patterns/{pattern_id}/download")
def download(conn: Conn, pattern_id: int, photo: bool = True) -> Response:
    """The file to keep or share; `?photo=false` leaves out the original photo."""
    return patterns_api.download_pattern(conn, pattern_id, photo)


@router.get("/patterns/{pattern_id}/thumbnail")
def thumbnail(conn: Conn, pattern_id: int) -> Response:
    try:
        data, media = store.thumbnail_bytes(conn, pattern_id)
    except store.NotFound as e:
        raise patterns_api.not_found() from e
    return Response(data, media_type=media, headers={"Cache-Control": "no-cache"})


# The pattern list (the home page) and what can be done from it


@dataclass(frozen=True, slots=True)
class ListedPattern:
    id: int
    name: str
    modified: str
    summary: store.Summary


def render_home(
    request: Request, conn: sqlite3.Connection, *, status_code: int = 200, **extra: object
) -> HTMLResponse:
    patterns = [
        ListedPattern(row["id"], row["name"], row["modified"], store.summary(conn, row))
        for row in db.list_patterns(conn)
    ]
    context = {
        "patterns": patterns,
        "has_threads": bool(db.get_inventory(conn)),
        "import_error": None,
        "import_issues": [],
        "notice": request.query_params.get("done"),
    } | extra
    return templates.TemplateResponse(request, "index.html", context, status_code=status_code)


NOTICES = {"renamed": "Renamed.", "duplicated": "Copy made.", "deleted": "Pattern deleted."}


@router.get("/", response_class=HTMLResponse)
def home(request: Request, conn: Conn) -> HTMLResponse:
    done = request.query_params.get("done")
    return render_home(request, conn, notice=NOTICES.get(done or ""))


def back_home(done: str) -> RedirectResponse:
    return RedirectResponse(f"/?done={done}", status.HTTP_303_SEE_OTHER)


@router.post("/patterns/{pattern_id}/rename")
def rename(conn: Conn, pattern_id: int, name: Annotated[str, Form(max_length=200)]) -> Response:
    if not name.strip():
        return back_home("unchanged")
    try:
        store.rename(conn, pattern_id, name.strip())
    except store.NotFound as e:
        raise patterns_api.not_found() from e
    return back_home("renamed")


@router.post("/patterns/{pattern_id}/duplicate")
def duplicate(
    conn: Conn, pattern_id: int, then: Annotated[str, Form(max_length=10)] = ""
) -> Response:
    """Copy a pattern. From its own page (`then=view`) the copy opens; from the list, the list."""
    try:
        copy_id = store.duplicate(conn, pattern_id)
    except store.NotFound as e:
        raise patterns_api.not_found() from e
    if then == "view":
        return RedirectResponse(f"/patterns/{copy_id}?done=duplicated", status.HTTP_303_SEE_OTHER)
    return back_home("duplicated")


@router.post("/patterns/{pattern_id}/delete")
def delete(conn: Conn, pattern_id: int) -> Response:
    try:
        store.delete(conn, pattern_id)
    except store.NotFound as e:
        raise patterns_api.not_found() from e
    return back_home("deleted")


@router.post("/patterns/import", response_model=None)
async def import_page(
    request: Request,
    conn: Conn,
    file: Annotated[UploadFile | str | None, File()] = None,
) -> Response:
    """Open a .stitch.json file: straight into the editor, or every problem listed."""
    if not isinstance(file, StarletteUploadFile) or not file.filename:
        return render_home(
            request, conn, status_code=422, import_error="Choose a .stitch.json file to open."
        )
    try:
        pattern_id = store.import_file(conn, await patterns_api.read_import(file))
    except HTTPException as e:
        return render_home(request, conn, status_code=e.status_code, import_error=str(e.detail))
    except StitchFileError as e:
        return render_home(
            request,
            conn,
            status_code=422,
            import_error=f"{file.filename} can't be opened, so nothing was imported.",
            import_issues=e.issues,
        )
    return RedirectResponse(f"/patterns/{pattern_id}/edit", status.HTTP_303_SEE_OTHER)


@router.get("/patterns/{pattern_id}/edit", response_class=HTMLResponse)
def editor_page(request: Request, conn: Conn, pattern_id: int) -> HTMLResponse:
    """The editor. editor.js loads the stitches from the API and builds the thread list."""
    pattern = load_pattern(conn, pattern_id)
    counts = full_stitch_counts(pattern)
    owned, full_range = available_threads(conn)
    margin = picture_margin(pattern.width, pattern.height)
    context = {
        "id": pattern_id,
        "pattern": pattern,
        "cloth_width": pattern.width + 2 * margin,
        "cloth_height": pattern.height + 2 * margin,
        "has_picture": reconvert_api.has_picture(pattern),
        "used": sum(1 for c in counts if c),
        "total": sum(counts),
        "size": finished_size(pattern.width, pattern.height, pattern.fabric.count).describe(),
        "editor_data": {
            # Threads that can be added: the inventory, or every shade when none are listed.
            "addable": [{"dmc": t.dmc, "name": t.name, "hex": t.hex} for t in owned],
            "owned": None if full_range else [t.dmc for t in owned],
            "symbols": list(SYMBOLS),
            "maxThreads": MAX_SYMBOLS,
            "fabricCount": pattern.fabric.count,
            "gridMin": patterns_api.GRID_MIN,
            "gridMax": patterns_api.GRID_MAX,
        },
    }
    return templates.TemplateResponse(request, "editor.html", context)


@router.get("/patterns/{pattern_id}/stitch", response_class=HTMLResponse)
def stitch_page(request: Request, conn: Conn, pattern_id: int) -> HTMLResponse:
    """Stitch mode: the chart to work from. stitch.js loads the pattern and saves progress."""
    pattern = load_pattern(conn, pattern_id)
    context = {"id": pattern_id, "pattern": pattern, "stats": progress_api.pattern_stats(pattern)}
    return templates.TemplateResponse(request, "stitch.html", context)


def ink_for(hex_colour: str) -> str:
    """Black or white, whichever reads better on the thread colour (WCAG relative luminance)."""
    r, g, b = (int(hex_colour[i : i + 2], 16) / 255 for i in (1, 3, 5))

    def linear(c: float) -> float:
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    luminance = 0.2126 * linear(r) + 0.7152 * linear(g) + 0.0722 * linear(b)
    return "#000000" if luminance > 0.179 else "#FFFFFF"
