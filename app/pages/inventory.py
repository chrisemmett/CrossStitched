"""The inventory page: import a CSV, add, change and remove threads, download the list."""

import math
import sqlite3
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from starlette.datastructures import UploadFile as StarletteUploadFile

from app import db
from app.api import inventory as inv
from app.core.dmc import reference
from app.core.inventory import dmc_sort_key, inventory_csv
from app.templating import Conn, templates

router = APIRouter()

NOTICES = {
    "added": "Added DMC {code}.",
    "changed": "DMC {code} is already on your list, so its quantity was changed.",
    "removed": "Removed DMC {code}.",
}


def render_inventory(
    request: Request, conn: sqlite3.Connection, *, status_code: int = 200, **extra: object
) -> HTMLResponse:
    threads = inv.inventory_threads(conn)
    owned = {t.dmc for t in threads}
    done, code = request.query_params.get("done"), request.query_params.get("dmc", "")
    notice = NOTICES[done].format(code=code) if done in NOTICES and code in reference() else None
    addable = [s for s in reference().values() if s.dmc not in owned]
    context = {
        "threads": threads,
        # Shades that can still be added, for the add box's suggestions.
        "addable": sorted(addable, key=lambda s: dmc_sort_key(s.dmc)),
        "notice": notice,
        "problems": None,
        "error": None,
        "add": {"dmc": "", "quantity": ""},
        "max_skeins": inv.MAX_SKEINS,
    } | extra
    return templates.TemplateResponse(request, "inventory.html", context, status_code=status_code)


def parse_quantity(raw: str) -> float | None:
    """Skeins as typed: blank means not known. Raises ValueError with a message."""
    text = raw.strip().replace(",", ".")
    if not text:
        return None
    try:
        value = float(text)
    except ValueError:
        raise ValueError(f"'{raw.strip()}' is not a number of skeins.") from None
    if not math.isfinite(value) or not 0 <= value <= inv.MAX_SKEINS:
        raise ValueError(f"Skeins must be from 0 to {inv.MAX_SKEINS:,}.")
    return value


def back(done: str, code: str) -> RedirectResponse:
    return RedirectResponse(f"/inventory?done={done}&dmc={code}", status.HTTP_303_SEE_OTHER)


@router.get("/inventory", response_class=HTMLResponse)
def inventory_page(request: Request, conn: Conn) -> HTMLResponse:
    return render_inventory(request, conn)


@router.get("/inventory/download")
def download(conn: Conn) -> Response:
    """The list as a CSV, to keep or to import somewhere else."""
    return Response(
        inventory_csv(db.get_inventory(conn)),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="dmc-inventory.csv"'},
    )


@router.post("/inventory/add", response_model=None)
def add_thread(
    request: Request,
    conn: Conn,
    dmc: Annotated[str, Form(max_length=40)] = "",
    quantity: Annotated[str, Form(max_length=20)] = "",
) -> Response:
    if not dmc.strip():
        return render_inventory(request, conn, status_code=422, error="Type a DMC number to add.")
    try:
        code = inv.find_shade(dmc)
        known = any(item.dmc == code for item in db.get_inventory(conn))
        inv.set_thread(conn, code, parse_quantity(quantity))
    except ValueError as e:
        return render_inventory(
            request, conn, status_code=422, error=str(e), add={"dmc": dmc, "quantity": quantity}
        )
    return back("changed" if known else "added", code)


@router.post("/inventory/{code}/quantity", response_model=None)
def change_quantity(
    request: Request,
    conn: Conn,
    code: str,
    quantity: Annotated[str, Form(max_length=20)] = "",
) -> Response:
    try:
        inv.set_thread(conn, code, parse_quantity(quantity))
    except ValueError as e:
        return render_inventory(request, conn, status_code=422, error=str(e))
    return RedirectResponse("/inventory", status.HTTP_303_SEE_OTHER)


@router.post("/inventory/{code}/remove")
def remove_thread(conn: Conn, code: str) -> Response:
    canonical = inv.resolve_code(code)
    db.delete_inventory_item(conn, canonical)
    return back("removed", canonical)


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
