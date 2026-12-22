"""Re-convert from the editor: new settings, live preview, then replace the full stitches."""

import sqlite3
from typing import Any

from fastapi import APIRouter, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import ValidationError

from app import store
from app.api import patterns as patterns_api
from app.api import reconvert as rc
from app.api.convert import form_errors, suggestions
from app.core.convert import MAX_COLOURS, MIN_COLOURS
from app.core.pattern import Pattern
from app.core.preview import png_data_uri, render_grid
from app.core.usage import preview_grid
from app.pages.convert import TIDY_CHOICES
from app.templating import Conn, templates

router = APIRouter()


def _load(conn: sqlite3.Connection, pattern_id: int) -> Pattern:
    try:
        return store.get(conn, pattern_id)
    except store.NotFound as e:
        raise patterns_api.not_found() from e


def _image(pattern: Pattern) -> str:
    return png_data_uri(
        render_grid(preview_grid(pattern), [t.hex for t in pattern.palette], pattern.fabric.colour)
    )


def _page(
    request: Request,
    pattern_id: int,
    pattern: Pattern,
    form: rc.ReconvertForm,
    *,
    error: str | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    others = len(pattern.half) + len(pattern.quarter) + len(pattern.three_quarter)
    context = {
        "id": pattern_id,
        "pattern": pattern,
        "form": form,
        "error": error,
        "tidy_choices": TIDY_CHOICES,
        "limits": {"min_colours": MIN_COLOURS, "max_colours": MAX_COLOURS},
        "kept": {
            "partial": others,
            "back": len(pattern.back),
            "knot": len(pattern.knot),
        },
        "has_photo": pattern.source.image is not None,
        "has_picture": rc.has_picture(pattern),
        "image": _image(pattern),
    }
    return templates.TemplateResponse(request, "reconvert.html", context, status_code=status_code)


@router.get("/patterns/{pattern_id}/reconvert", response_class=HTMLResponse)
def reconvert_page(request: Request, conn: Conn, pattern_id: int) -> HTMLResponse:
    pattern = _load(conn, pattern_id)
    return _page(request, pattern_id, pattern, rc.ReconvertForm.for_pattern(pattern))


@router.post("/patterns/{pattern_id}/reconvert/preview", response_class=HTMLResponse)
async def reconvert_preview(request: Request, conn: Conn, pattern_id: int) -> HTMLResponse:
    pattern = _load(conn, pattern_id)
    context: dict[str, Any] = {"error": None}
    try:
        form = rc.read_form(dict(await request.form()))
        done = rc.run(conn, pattern, form)
    except ValidationError as e:
        context["error"] = form_errors(e)
    except ValueError as e:
        context["error"] = str(e)
    else:
        new = done.pattern
        counts = [0] * len(new.palette)
        for v in new.full.ravel():
            if v >= 0:
                counts[v] += 1
        context |= {
            "before": _image(pattern),
            "after": _image(new),
            "pattern": new,
            "counts": counts,
            "changed": done.changed,
            "result": done.result,
            "warnings": done.warnings,
            "full_range": done.full_range,
            "suggest_url": None
            if done.full_range
            else f"/patterns/{pattern_id}/reconvert/suggestions",
        }
    return templates.TemplateResponse(request, "reconvert_preview.html", context)


@router.post("/patterns/{pattern_id}/reconvert/suggestions", response_class=HTMLResponse)
async def reconvert_suggestions(request: Request, conn: Conn, pattern_id: int) -> HTMLResponse:
    """Threads worth buying for this pattern's picture, fetched after the preview."""
    pattern = _load(conn, pattern_id)
    try:
        form = rc.read_form(dict(await request.form()))
        found = suggestions(conn, rc.source_image(pattern).image, rc.settings_for(pattern, form))
    except (ValidationError, ValueError):
        found = []  # the preview has already said what is wrong
    return templates.TemplateResponse(request, "suggestions.html", {"suggestions": found})


@router.post("/patterns/{pattern_id}/reconvert", response_model=None)
async def reconvert_apply(request: Request, conn: Conn, pattern_id: int) -> Response:
    pattern = _load(conn, pattern_id)
    try:
        form = rc.read_form(dict(await request.form()))
    except ValidationError as e:
        form = rc.ReconvertForm.for_pattern(pattern)
        return _page(request, pattern_id, pattern, form, error=form_errors(e), status_code=422)
    try:
        done = rc.run(conn, pattern, form)
    except ValueError as e:
        return _page(request, pattern_id, pattern, form, error=str(e), status_code=422)
    store.save(conn, pattern_id, done.pattern)
    return RedirectResponse(f"/patterns/{pattern_id}/edit", status.HTTP_303_SEE_OTHER)
