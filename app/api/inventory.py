"""JSON endpoints for the inventory, shade colours and settings."""

import sqlite3
from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, UploadFile, status
from pydantic import BaseModel, Field

from app import db
from app.core.dmc import DmcShade, reference
from app.core.inventory import (
    DEFAULT_STITCHES_PER_SKEIN,
    InventoryItem,
    ParseResult,
    apply_overrides,
    closest_dmc,
    dmc_sort_key,
    normalise_hex,
    parse_inventory_csv,
    resolve_dmc,
)

router = APIRouter(prefix="/api")
Conn = Annotated[sqlite3.Connection, Depends(db.get_connection)]

MAX_CSV_BYTES = 1_000_000
STITCHES_PER_SKEIN_KEY = "stitches_per_skein"


class Thread(BaseModel):
    dmc: str
    name: str
    hex: str
    quantity: float | None


class Problem(BaseModel):
    line: int
    text: str
    message: str
    skipped: bool


class InventoryResponse(BaseModel):
    threads: list[Thread]


class ImportResponse(BaseModel):
    threads: list[Thread]
    problems: list[Problem]


MAX_SKEINS = 10_000


class ThreadUpdate(BaseModel):
    """How many skeins of a thread there are; null when that isn't known."""

    quantity: float | None = Field(None, ge=0, le=MAX_SKEINS)


class Shade(BaseModel):
    dmc: str
    name: str
    hex: str
    reference_hex: str
    overridden: bool


class ShadeUpdate(BaseModel):
    hex: str = Field(examples=["#A1B2C3"])


class Settings(BaseModel):
    stitches_per_skein: int = Field(DEFAULT_STITCHES_PER_SKEIN, ge=100, le=20_000)


# Shared helpers, also used by the page routes


def shades(conn: sqlite3.Connection) -> dict[str, DmcShade]:
    """Every DMC shade with the user's overrides applied. Use this, not the raw reference."""
    return apply_overrides(reference(), db.get_overrides(conn))


def inventory_threads(conn: sqlite3.Connection) -> list[Thread]:
    table = shades(conn)
    threads = [
        Thread(dmc=i.dmc, name=table[i.dmc].name, hex=table[i.dmc].hex, quantity=i.quantity)
        for i in db.get_inventory(conn)
        if i.dmc in table
    ]
    return sorted(threads, key=lambda t: dmc_sort_key(t.dmc))


def decode_csv(raw: bytes) -> str:
    """Decode an uploaded CSV: UTF-8 (with or without BOM), else Windows-1252 from older Excel."""
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


async def read_upload(file: UploadFile) -> str:
    raw = await file.read(MAX_CSV_BYTES + 1)
    if len(raw) > MAX_CSV_BYTES:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE, "That file is too big for an inventory (over 1 MB)."
        )
    return decode_csv(raw)


def import_inventory(conn: sqlite3.Connection, text: str) -> ParseResult:
    result = parse_inventory_csv(text, reference())
    db.replace_inventory(conn, result.items)
    return result


def find_shade(raw: str) -> str:
    """The DMC number someone typed, as the table spells it. Raises ValueError with a hint."""
    code = resolve_dmc(raw, reference())
    if code is None:
        hint = closest_dmc(raw, reference())
        suggestion = f" Did you mean {hint}?" if hint else ""
        raise ValueError(f"DMC {raw.strip()} is not a known DMC colour.{suggestion}")
    return code


def set_thread(conn: sqlite3.Connection, raw_code: str, quantity: float | None) -> Thread:
    """Add a thread to the inventory, or change its quantity. Raises ValueError."""
    code = find_shade(raw_code)
    db.set_inventory_item(conn, InventoryItem(code, quantity))
    shade = shades(conn)[code]
    return Thread(dmc=code, name=shade.name, hex=shade.hex, quantity=quantity)


def get_stitches_per_skein(conn: sqlite3.Connection) -> int:
    value = db.get_setting(conn, STITCHES_PER_SKEIN_KEY)
    return int(value) if value is not None else DEFAULT_STITCHES_PER_SKEIN


def resolve_code(code: str) -> str:
    """Find a DMC code whatever its case, or raise 404."""
    table = reference()
    if code in table:
        return code
    for known in table:
        if known.lower() == code.lower():
            return known
    raise HTTPException(status.HTTP_404_NOT_FOUND, f"DMC {code} is not a known DMC colour.")


def shade_out(conn: sqlite3.Connection, code: str) -> Shade:
    ref = reference()[code]
    hex_value = db.get_overrides(conn).get(code, ref.hex)
    return Shade(
        dmc=code,
        name=ref.name,
        hex=hex_value,
        reference_hex=ref.hex,
        overridden=hex_value != ref.hex,
    )


# Endpoints


@router.get("/inventory")
def get_inventory(conn: Conn) -> InventoryResponse:
    return InventoryResponse(threads=inventory_threads(conn))


@router.put("/inventory")
async def put_inventory(file: UploadFile, conn: Conn) -> ImportResponse:
    """Replace the inventory with an uploaded `dmc,quantity` CSV."""
    result = import_inventory(conn, await read_upload(file))
    return ImportResponse(
        threads=inventory_threads(conn),
        problems=[Problem(**asdict(p)) for p in result.problems],
    )


@router.put("/inventory/{code}")
def put_thread(code: str, update: ThreadUpdate, conn: Conn) -> Thread:
    """Add one thread to the inventory, or change how many skeins of it there are."""
    try:
        return set_thread(conn, code, update.quantity)
    except ValueError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e


@router.delete("/inventory/{code}", status_code=status.HTTP_204_NO_CONTENT)
def delete_thread(code: str, conn: Conn) -> None:
    """Take one thread out of the inventory."""
    if not db.delete_inventory_item(conn, resolve_code(code)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"DMC {code} is not in your inventory.")


@router.get("/shades")
def list_shades(conn: Conn) -> list[Shade]:
    codes = sorted(reference(), key=dmc_sort_key)
    return [shade_out(conn, code) for code in codes]


@router.put("/shades/{code}")
def override_shade(code: str, update: ShadeUpdate, conn: Conn) -> Shade:
    """Set the user's own hex for a shade that looks wrong next to the real thread."""
    canonical = resolve_code(code)
    try:
        hex_value = normalise_hex(update.hex)
    except ValueError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e
    db.set_override(conn, canonical, hex_value)
    return shade_out(conn, canonical)


@router.delete("/shades/{code}/override")
def reset_shade(code: str, conn: Conn) -> Shade:
    """Go back to the reference colour."""
    canonical = resolve_code(code)
    db.clear_override(conn, canonical)
    return shade_out(conn, canonical)


@router.get("/settings")
def get_settings(conn: Conn) -> Settings:
    return Settings(stitches_per_skein=get_stitches_per_skein(conn))


@router.put("/settings")
def put_settings(settings: Settings, conn: Conn) -> Settings:
    db.set_setting(conn, STITCHES_PER_SKEIN_KEY, str(settings.stitches_per_skein))
    return settings
