"""Jinja2 templates and filters shared by every page."""

import sqlite3
from pathlib import Path
from typing import Annotated

from fastapi import Depends
from fastapi.templating import Jinja2Templates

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
