"""Image to pattern: upload a photo, adjust the settings with a live preview, create the pattern."""

import io
import sqlite3
from typing import Annotated, Any

import numpy as np
from fastapi import APIRouter, File, HTTPException, Request, UploadFile, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from PIL import Image
from pydantic import ValidationError
from starlette.datastructures import UploadFile as StarletteUploadFile

from app import db
from app.api import convert as conv
from app.core.dmc import reference
from app.core.preview import finished_size, png_data_uri, render_grid_clear
from app.templating import Conn, templates

router = APIRouter()

PHOTO_PREVIEW_SIZE = 800
TIDY_CHOICES = (
    (0, "Off"),
    (1, "Remove single stray stitches"),
    (2, "Also remove pairs"),
)


def _form_context(conn: sqlite3.Connection, **extra: object) -> dict[str, Any]:
    return {
        "has_threads": bool(db.get_inventory(conn)),
        "shade_count": len(reference()),
        "error": None,
        "fabric_counts": conv.FABRIC_COUNTS,
        "tidy_choices": TIDY_CHOICES,
        "limits": {
            "min_width": conv.MIN_WIDTH,
            "max_width": conv.MAX_WIDTH,
            "min_colours": conv.MIN_COLOURS,
            "max_colours": conv.MAX_COLOURS,
            "max_trim": conv.MAX_TRIM,
            "min_tolerance": conv.MIN_TOLERANCE,
            "max_tolerance": conv.MAX_TOLERANCE,
        },
    } | extra


async def _read_form(request: Request) -> conv.ConvertForm:
    """The settings form as posted. Unticked boxes are simply missing, which means False."""
    data = await request.form()
    fields = {k: v for k, v in data.items() if k in conv.ConvertForm.model_fields and v != ""}
    return conv.ConvertForm.model_validate(fields)


# Step 1: upload


@router.get("/convert", response_class=HTMLResponse)
def upload_page(request: Request, conn: Conn) -> HTMLResponse:
    return templates.TemplateResponse(request, "convert_upload.html", _form_context(conn))


@router.post("/convert", response_model=None)
async def upload_photo(
    request: Request,
    conn: Conn,
    file: Annotated[UploadFile | str | None, File()] = None,
) -> Response:
    # Browsers send an empty string, not a file, when nothing was chosen.
    if not isinstance(file, StarletteUploadFile) or not file.filename:
        error = "Choose a picture to convert."
    else:
        try:
            upload = conv.store_upload(conn, file.filename, await conv.read_photo(file))
        except HTTPException as e:
            error = str(e.detail)
        else:
            return RedirectResponse(f"/convert/{upload.id}", status.HTTP_303_SEE_OTHER)
    return templates.TemplateResponse(
        request,
        "convert_upload.html",
        _form_context(conn, error=error),
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
    )


# Step 2: settings and live preview


def _settings_page(
    request: Request,
    conn: sqlite3.Connection,
    upload: conv.Upload,
    form: conv.ConvertForm,
    *,
    error: str | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    context = _form_context(conn, upload=upload, form=form, error=error)
    return templates.TemplateResponse(
        request, "convert_settings.html", context, status_code=status_code
    )


@router.get("/convert/{upload_id}", response_class=HTMLResponse)
def settings_page(request: Request, conn: Conn, upload_id: str) -> HTMLResponse:
    upload = conv.get_upload(conn, upload_id)
    form = conv.ConvertForm(name=conv.default_name(upload.filename))
    return _settings_page(request, conn, upload, form)


@router.get("/convert/{upload_id}/photo")
def photo(conn: Conn, upload_id: str) -> Response:
    """The uploaded photo, small, for drawing the crop on."""
    upload = conv.get_upload(conn, upload_id)
    im = Image.fromarray(upload.image, mode="RGBA")
    im.thumbnail((PHOTO_PREVIEW_SIZE, PHOTO_PREVIEW_SIZE), Image.Resampling.LANCZOS)
    background = Image.new("RGBA", im.size, (255, 255, 255, 255))
    buf = io.BytesIO()
    Image.alpha_composite(background, im).convert("RGB").save(buf, "JPEG", quality=85)
    return Response(
        buf.getvalue(), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"}
    )


@router.post("/convert/{upload_id}/preview", response_class=HTMLResponse)
async def preview(request: Request, conn: Conn, upload_id: str) -> HTMLResponse:
    """The preview panel, re-rendered whenever a setting changes."""
    context: dict[str, Any] = {"upload_id": upload_id, "error": None}
    try:
        form = await _read_form(request)
        upload = conv.get_upload(conn, upload_id)
        result = conv.run(conn, upload.image, form)
    except ValidationError as e:
        context["error"] = conv.form_errors(e)
    except HTTPException as e:
        context["error"] = str(e.detail)
    except ValueError as e:
        context["error"] = str(e)
    else:
        r = result.result
        size = finished_size(r.width, r.height, form.fabric_count)
        context |= {
            "result": r,
            "warnings": result.warnings,
            "full_range": result.full_range,
            # See-through where there is no stitch, so a removed background shows as clear.
            "image": png_data_uri(render_grid_clear(r.grid, [t.hex for t in r.palette])),
            "removed": int(np.count_nonzero(r.grid < 0)) if form.background.strip() else None,
            "size": size.describe(),
            "counts": [int(c) for c in r.counts],
            "total": int(np.sum(r.counts)),
            "form": form,
            "suggest_url": None if result.full_range else f"/convert/{upload_id}/suggestions",
        }
    return templates.TemplateResponse(request, "convert_preview.html", context)


@router.post("/convert/{upload_id}/suggestions", response_class=HTMLResponse)
async def suggestions(request: Request, conn: Conn, upload_id: str) -> HTMLResponse:
    """Threads worth buying for this picture, fetched after the preview so it never waits."""
    try:
        form = await _read_form(request)
        upload = conv.get_upload(conn, upload_id)
        h, w = upload.image.shape[:2]
        found = conv.suggestions(conn, upload.image, form.settings(w, h))
    except (ValidationError, HTTPException, ValueError):
        found = []  # the preview has already said what is wrong
    return templates.TemplateResponse(request, "suggestions.html", {"suggestions": found})


# Step 3: create


@router.post("/convert/{upload_id}", response_model=None)
async def create_pattern(request: Request, conn: Conn, upload_id: str) -> Response:
    upload = conv.get_upload(conn, upload_id)
    try:
        form = await _read_form(request)
    except ValidationError as e:
        form = conv.ConvertForm(name=conv.default_name(upload.filename))
        return _settings_page(
            request, conn, upload, form, error=conv.form_errors(e), status_code=422
        )
    try:
        created = conv.create_from_upload(conn, upload, form)
    except ValueError as e:
        return _settings_page(request, conn, upload, form, error=str(e), status_code=422)
    return RedirectResponse(f"/patterns/{created.id}", status.HTTP_303_SEE_OTHER)
