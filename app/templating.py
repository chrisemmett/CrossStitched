"""Jinja2 templates and filters shared by every page."""

import sqlite3
from pathlib import Path
from typing import Annotated

from fastapi import Depends, Request
from fastapi.templating import Jinja2Templates
from jinja2 import pass_context
from jinja2.runtime import Context

from app import db

APP_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=APP_DIR / "templates")
Conn = Annotated[sqlite3.Connection, Depends(db.get_connection)]


def format_skeins(quantity: float | None) -> str:
    if quantity is None:
        return "Quantity not set"
    number = f"{quantity:g}"
    return f"{number} skein" if quantity == 1 else f"{number} skeins"


templates.env.filters["skeins"] = format_skeins


@pass_context
def static_url(context: Context, path: str) -> str:
    """A static file's URL with its modified time in it, so that after an update browsers
    fetch the new file rather than pairing a new page with an old cached one."""
    request: Request = context["request"]
    modified = (APP_DIR / "static" / path).stat().st_mtime_ns
    return f"{request.url_for('static', path=path)}?v={modified:x}"


templates.env.globals["static_url"] = static_url
