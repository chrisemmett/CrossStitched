"""The inventory page: import a CSV, see the threads."""

import sqlite3
from typing import Annotated

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse
from starlette.datastructures import UploadFile as StarletteUploadFile

from app.api import inventory as inv
from app.templating import Conn, templates

router = APIRouter()


def render_inventory(request: Request, conn: sqlite3.Connection, **extra: object) -> HTMLResponse:
    context = {"threads": inv.inventory_threads(conn), "problems": None, "error": None} | extra
    return templates.TemplateResponse(request, "inventory.html", context)


@router.get("/inventory", response_class=HTMLResponse)
def inventory_page(request: Request, conn: Conn) -> HTMLResponse:
    return render_inventory(request, conn)


@router.post("/inventory", response_class=HTMLResponse)
async def inventory_upload(
    request: Request,
    conn: Conn,
    file: Annotated[UploadFile | str | None, File()] = None,
) -> HTMLResponse:
    # Browsers send an empty string, not a file, when nothing was chosen.
    if not isinstance(file, StarletteUploadFile) or not file.filename:
        return render_inventory(request, conn, error="Choose a CSV file to import.")
    try:
        text = await inv.read_upload(file)
    except HTTPException as e:
        return render_inventory(request, conn, error=e.detail)
    result = inv.import_inventory(conn, text)
    return render_inventory(
        request,
        conn,
        problems=result.problems,
        imported=len(result.items),
        filename=file.filename,
    )
