"""FastAPI app and page routes."""

import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, ValidationError
from starlette.datastructures import UploadFile as StarletteUploadFile

from app import db
from app.api import inventory as inv
from app.core.dmc import reference
from app.core.inventory import dmc_sort_key, normalise_hex

APP_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=APP_DIR / "templates")
Conn = Annotated[sqlite3.Connection, Depends(db.get_connection)]


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    conn = db.connect()
    try:
        db.migrate(conn)
    finally:
        conn.close()
    reference()  # load the DMC table once at startup
    yield


app = FastAPI(title="CrossStitched", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
app.include_router(inv.router)


def format_skeins(quantity: float | None) -> str:
    if quantity is None:
        return "Quantity not set"
    number = f"{quantity:g}"
    return f"{number} skein" if quantity == 1 else f"{number} skeins"


templates.env.filters["skeins"] = format_skeins


class Health(BaseModel):
    status: str
    dmc_shades: int


@app.get("/health")
def health() -> Health:
    return Health(status="ok", dmc_shades=len(reference()))


@app.get("/", response_class=HTMLResponse)
def home(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "index.html", {"shade_count": len(reference())})


# Inventory


def render_inventory(request: Request, conn: sqlite3.Connection, **extra: object) -> HTMLResponse:
    context = {"threads": inv.inventory_threads(conn), "problems": None, "error": None} | extra
    return templates.TemplateResponse(request, "inventory.html", context)


@app.get("/inventory", response_class=HTMLResponse)
def inventory_page(request: Request, conn: Conn) -> HTMLResponse:
    return render_inventory(request, conn)


@app.post("/inventory", response_class=HTMLResponse)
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


# Settings


def render_settings(request: Request, conn: sqlite3.Connection, **extra: object) -> HTMLResponse:
    overrides = db.get_overrides(conn)
    overridden = [inv.shade_out(conn, code) for code in sorted(overrides, key=dmc_sort_key)]
    context = {
        "stitches_per_skein": inv.get_stitches_per_skein(conn),
        "overridden": overridden,
        "reference_shades": sorted(reference().items(), key=lambda kv: dmc_sort_key(kv[0])),
        "message": None,
        "error": None,
    } | extra
    return templates.TemplateResponse(request, "settings.html", context)


@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, conn: Conn) -> HTMLResponse:
    return render_settings(request, conn)


@app.post("/settings/skeins", response_class=HTMLResponse)
def settings_skeins(
    request: Request, conn: Conn, stitches_per_skein: Annotated[str, Form()]
) -> HTMLResponse:
    try:
        settings = inv.Settings(stitches_per_skein=int(stitches_per_skein))
    except (ValueError, ValidationError):
        return render_settings(
            request, conn, error="Stitches per skein must be a whole number from 100 to 20,000."
        )
    db.set_setting(conn, inv.STITCHES_PER_SKEIN_KEY, str(settings.stitches_per_skein))
    return render_settings(request, conn, message="Stitches per skein saved.")


@app.post("/settings/shades", response_class=HTMLResponse)
def settings_override(
    request: Request, conn: Conn, dmc: Annotated[str, Form()], hex: Annotated[str, Form()]
) -> HTMLResponse:
    try:
        code = inv.resolve_code(dmc.strip())
        hex_value = normalise_hex(hex)
    except HTTPException as e:
        return render_settings(request, conn, error=e.detail)
    except ValueError as e:
        return render_settings(request, conn, error=str(e))
    db.set_override(conn, code, hex_value)
    return render_settings(request, conn, message=f"DMC {code} now shows as {hex_value}.")


@app.post("/settings/shades/{code}/reset")
def settings_reset(code: str, conn: Conn) -> RedirectResponse:
    db.clear_override(conn, inv.resolve_code(code))
    return RedirectResponse("/settings", status_code=303)
