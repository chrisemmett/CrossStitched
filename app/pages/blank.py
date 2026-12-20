"""Start a pattern from a blank canvas: no photo, straight into the editor."""

import sqlite3
from typing import Any

from fastapi import APIRouter, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import ValidationError

from app.api import blank
from app.api.convert import FABRIC_COUNTS, available_threads, form_errors
from app.core.pattern import BLANK_MAX, BLANK_MIN
from app.templating import Conn, templates

router = APIRouter()


def _page(
    request: Request,
    conn: sqlite3.Connection,
    form: dict[str, Any],
    *,
    error: str | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    owned, full_range = available_threads(conn)
    context = {
        "form": form,
        "error": error,
        "fabric_counts": FABRIC_COUNTS,
        "limits": {"min": BLANK_MIN, "max": BLANK_MAX},
        "full_range": full_range,
        "owned": owned,
    }
    return templates.TemplateResponse(request, "blank.html", context, status_code=status_code)


@router.get("/new/blank", response_class=HTMLResponse)
def blank_page(request: Request, conn: Conn) -> HTMLResponse:
    owned, _ = available_threads(conn)
    form = blank.BlankForm(threads=blank.default_threads(owned)).model_dump()
    return _page(request, conn, form)


@router.post("/new/blank", response_model=None)
async def create_blank(request: Request, conn: Conn) -> Response:
    data = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
    try:
        form = blank.BlankForm.model_validate(data)
        created = blank.create(conn, form)
    except ValidationError as e:
        return _page(request, conn, data, error=form_errors(e), status_code=422)
    except ValueError as e:
        return _page(request, conn, data, error=str(e), status_code=422)
    return RedirectResponse(f"/patterns/{created.id}/edit", status.HTTP_303_SEE_OTHER)
