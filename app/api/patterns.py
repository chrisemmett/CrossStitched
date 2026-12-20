"""Saved patterns as JSON, for the editor."""

import json
import sqlite3
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app import db
from app.core.pattern import utc_now
from app.export.stitch_json import StitchFileError, read_stitch_json, write_stitch_json

router = APIRouter(prefix="/api")
Conn = Annotated[sqlite3.Connection, Depends(db.get_connection)]

MIN_ZOOM, MAX_ZOOM = 0.25, 8.0


class ViewIn(BaseModel):
    zoom: float = Field(ge=MIN_ZOOM, le=MAX_ZOOM)
    symbols: bool
    scroll: tuple[float, float]


class PatternEdit(BaseModel):
    """What the editor changes. Everything else in the file is kept exactly as it was."""

    full: list[Annotated[int, Field(ge=-1, le=59)]] | None = None
    view: ViewIn | None = None


class Saved(BaseModel):
    modified: str


class IssueOut(BaseModel):
    path: str
    message: str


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
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            {
                "message": "Those changes would break the pattern, so they were not saved.",
                "issues": [IssueOut(path=i.path, message=i.message).model_dump() for i in e.issues],
            },
        ) from e
    modified = utc_now()
    db.update_pattern(
        conn, pattern_id, name, modified, write_stitch_json(pattern, modified=modified)
    )
    return Saved(modified=modified)
