"""Saved patterns as JSON, for the editor."""

import json
import sqlite3
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app import db
from app.api.inventory import shades
from app.core.pattern import utc_now
from app.export.stitch_json import StitchFileError, read_stitch_json, write_stitch_json

router = APIRouter(prefix="/api")
Conn = Annotated[sqlite3.Connection, Depends(db.get_connection)]

MIN_ZOOM, MAX_ZOOM = 0.25, 8.0


class ViewIn(BaseModel):
    zoom: float = Field(ge=MIN_ZOOM, le=MAX_ZOOM)
    symbols: bool
    scroll: tuple[float, float]


class ThreadIn(BaseModel):
    dmc: str = Field(min_length=1, max_length=20)
    symbol: str = Field(min_length=1, max_length=4)


class PatternEdit(BaseModel):
    """What the editor changes. Everything else in the file is kept exactly as it was.

    `palette` lists the threads by DMC number in their new order; `full` must come with it,
    using the new indices. Threads already in the pattern keep their stored name, colour and
    any extra fields; new ones take hers from the shade table (overrides included).
    """

    full: list[Annotated[int, Field(ge=-1, le=59)]] | None = None
    palette: list[ThreadIn] | None = Field(None, max_length=60)
    view: ViewIn | None = None


class Saved(BaseModel):
    modified: str


class IssueOut(BaseModel):
    path: str
    message: str


PARTIAL_KINDS = {
    "half": "a half stitch",
    "quarter": "a quarter stitch",
    "threeQuarter": "a three-quarter stitch",
    "back": "backstitch",
    "knot": "a French knot",
}


def apply_palette(
    conn: sqlite3.Connection, doc: dict[str, Any], threads: list[ThreadIn]
) -> list[dict[str, str]]:
    """Swap in the new palette and move every non-full stitch to its thread's new index.

    Returns a list of problems; empty means it worked.
    """
    old = doc["palette"]
    old_by_dmc = {t["dmc"]: t for t in old}
    table = shades(conn)
    problems: list[dict[str, str]] = []
    palette = []
    for i, thread in enumerate(threads):
        if thread.dmc in old_by_dmc:
            entry = {**old_by_dmc[thread.dmc], "symbol": thread.symbol}
        elif thread.dmc in table:
            shade = table[thread.dmc]
            entry = {
                "dmc": shade.dmc,
                "name": shade.name,
                "hex": shade.hex,
                "symbol": thread.symbol,
            }
        else:
            problems.append(
                {"path": f"palette[{i}].dmc", "message": f"DMC {thread.dmc} isn't a known shade"}
            )
            continue
        palette.append(entry)
    new_index = {t["dmc"]: i for i, t in enumerate(palette)}
    for kind, label in PARTIAL_KINDS.items():
        for k, stitch in enumerate(doc["stitches"].get(kind, [])):
            t = stitch.get("t")
            if not isinstance(t, int) or not 0 <= t < len(old):
                continue  # the full check below reports it
            dmc = old[t]["dmc"]
            if dmc in new_index:
                stitch["t"] = new_index[dmc]
            else:
                problems.append(
                    {
                        "path": f"stitches.{kind}[{k}].t",
                        "message": f"DMC {dmc} is still used by {label}",
                    }
                )
    doc["palette"] = palette
    return problems


def unsaved(message: str, issues: list[dict[str, str]]) -> HTTPException:
    return HTTPException(
        status.HTTP_422_UNPROCESSABLE_CONTENT, {"message": message, "issues": issues}
    )


def stored_doc(conn: sqlite3.Connection, pattern_id: int) -> tuple[str, str]:
    row = db.get_pattern(conn, pattern_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "There is no pattern with that number.")
    return row["name"], row["data"]


@router.get("/patterns/{pattern_id}")
def get_pattern(conn: Conn, pattern_id: int) -> Response:
    """The pattern's .stitch.json, exactly as stored."""
    _, data = stored_doc(conn, pattern_id)
    return Response(data, media_type="application/json")


@router.patch("/patterns/{pattern_id}")
def edit_pattern(conn: Conn, pattern_id: int, edit: PatternEdit) -> Saved:
    """Apply the editor's changes, check the whole file still holds, and save it."""
    name, data = stored_doc(conn, pattern_id)
    doc: dict[str, Any] = json.loads(data)
    if edit.palette is not None:
        if edit.full is None:
            raise unsaved(
                "A new palette needs the stitches with it.",
                [{"path": "full", "message": "send the stitches with the new palette"}],
            )
        problems = apply_palette(conn, doc, edit.palette)
        if problems:
            raise unsaved(
                "Those changes would break the pattern, so they were not saved.", problems
            )
    if edit.full is not None:
        doc["stitches"]["full"] = edit.full
    if edit.view is not None:
        view = edit.view
        doc["view"] = {
            **doc.get("view", {}),
            "zoom": round(view.zoom, 4),
            "symbols": view.symbols,
            "scroll": [round(v, 2) for v in view.scroll],
        }
    try:
        pattern = read_stitch_json(json.dumps(doc, ensure_ascii=False))
    except StitchFileError as e:
        raise unsaved(
            "Those changes would break the pattern, so they were not saved.",
            [IssueOut(path=i.path, message=i.message).model_dump() for i in e.issues],
        ) from e
    modified = utc_now()
    db.update_pattern(
        conn, pattern_id, name, modified, write_stitch_json(pattern, modified=modified)
    )
    return Saved(modified=modified)
