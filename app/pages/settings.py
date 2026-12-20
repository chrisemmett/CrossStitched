"""The settings page: stitches per skein and the user's own thread colours."""

import sqlite3
from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError

from app import db
from app.api import charts
from app.api import inventory as inv
from app.core.dmc import reference
from app.core.inventory import dmc_sort_key, normalise_hex
from app.templating import Conn, templates

router = APIRouter()


def render_settings(request: Request, conn: sqlite3.Connection, **extra: object) -> HTMLResponse:
    overrides = db.get_overrides(conn)
    overridden = [inv.shade_out(conn, code) for code in sorted(overrides, key=dmc_sort_key)]
    context = {
        "stitches_per_skein": inv.get_stitches_per_skein(conn),
        "chart_defaults": charts.get_defaults(conn),
        "overridden": overridden,
        "reference_shades": sorted(reference().items(), key=lambda kv: dmc_sort_key(kv[0])),
        "message": None,
        "error": None,
    } | extra
    return templates.TemplateResponse(request, "settings.html", context)


@router.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, conn: Conn) -> HTMLResponse:
    return render_settings(request, conn)


@router.post("/settings/skeins", response_class=HTMLResponse)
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


@router.post("/settings/chart", response_class=HTMLResponse)
def settings_chart(
    request: Request,
    conn: Conn,
    author: Annotated[str, Form()] = "",
    copyright: Annotated[str, Form()] = "",
) -> HTMLResponse:
    try:
        defaults = charts.ChartDefaults(author=author, copyright=copyright)
    except ValidationError:
        return render_settings(request, conn, error="That name or copyright line is too long.")
    charts.set_defaults(conn, defaults)
    return render_settings(request, conn, message="Chart name and copyright saved.")


@router.post("/settings/shades", response_class=HTMLResponse)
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


@router.post("/settings/shades/{code}/reset")
def settings_reset(code: str, conn: Conn) -> RedirectResponse:
    db.clear_override(conn, inv.resolve_code(code))
    return RedirectResponse("/settings", status_code=303)
