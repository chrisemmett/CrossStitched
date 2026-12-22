"""Saved patterns as JSON, for the editor."""

import json
import sqlite3
from typing import Annotated, Any

import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile, status
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from app import db, store
from app.api.inventory import shades
from app.core.colour import hexes_to_lab
from app.core.progress import log_stitches
from app.core.reduce import tidy
from app.export.stitch_json import StitchFileError, read_stitch_json

router = APIRouter(prefix="/api")
Conn = Annotated[sqlite3.Connection, Depends(db.get_connection)]

MIN_ZOOM, MAX_ZOOM = 0.25, 8.0
GRID_MIN, GRID_MAX = 5, 1000  # a resized canvas, in stitches each way


class ViewIn(BaseModel):
    zoom: float = Field(ge=MIN_ZOOM, le=MAX_ZOOM)
    symbols: bool
    scroll: tuple[float, float]


class ThreadIn(BaseModel):
    dmc: str = Field(min_length=1, max_length=20)
    symbol: str = Field(min_length=1, max_length=4)


class StitchesIn(BaseModel):
    """The editor's other stitch types, each a whole list in the file's own format.

    Every stitch is checked with the rest of the file before anything is saved, and any
    fields the app doesn't know are kept as sent.
    """

    model_config = ConfigDict(populate_by_name=True)

    half: list[dict[str, Any]] | None = None
    quarter: list[dict[str, Any]] | None = None
    three_quarter: list[dict[str, Any]] | None = Field(None, alias="threeQuarter")
    back: list[dict[str, Any]] | None = None
    knot: list[dict[str, Any]] | None = None

    def given(self) -> dict[str, list[dict[str, Any]]]:
        """{file key: stitches} for the lists that were sent."""
        return {
            key: value
            for key, value in (
                ("half", self.half),
                ("quarter", self.quarter),
                ("threeQuarter", self.three_quarter),
                ("back", self.back),
                ("knot", self.knot),
            )
            if value is not None
        }


class StrandsIn(BaseModel):
    full: int = Field(ge=1, le=6)
    partial: int = Field(ge=1, le=6)
    back: int = Field(ge=1, le=6)
    knot: int = Field(ge=1, le=6)


class GridIn(BaseModel):
    width: int = Field(ge=GRID_MIN, le=GRID_MAX)
    height: int = Field(ge=GRID_MIN, le=GRID_MAX)


class PatternEdit(BaseModel):
    """What the editor changes. Everything else in the file is kept exactly as it was.

    `palette` lists the threads by DMC number in their new order; `full` must come with it,
    using the new indices. Threads already in the pattern keep their stored name, colour and
    any extra fields; new ones take theirs from the shade table (overrides included).

    `grid` resizes the canvas and needs `full` (and every stitch list) at the new size.
    `done` lists the cells whose full stitch is finished; `day` is the stitcher's own date,
    for the progress log. `frame` is where the picture sits after a resize, [x, y, width,
    height] in stitches; null means it covers the grid.
    """

    name: str | None = Field(None, min_length=1, max_length=200)
    full: list[Annotated[int, Field(ge=-1, le=59)]] | None = None
    palette: list[ThreadIn] | None = Field(None, max_length=60)
    view: ViewIn | None = None
    stitches: StitchesIn | None = None
    strands: StrandsIn | None = None
    grid: GridIn | None = None
    done: list[Annotated[int, Field(ge=0)]] | None = None
    frame: tuple[int, int, Annotated[int, Field(ge=1)], Annotated[int, Field(ge=1)]] | None = None
    day: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")


class Saved(BaseModel):
    modified: str


HexColour = Annotated[str, Field(pattern=r"^#[0-9A-Fa-f]{6}$")]


class TidyIn(BaseModel):
    """The editor's full stitches and thread colours, to tidy without saving anything."""

    width: int = Field(ge=1, le=GRID_MAX)
    height: int = Field(ge=1, le=GRID_MAX)
    full: list[Annotated[int, Field(ge=-1, le=59)]]
    hexes: list[HexColour] = Field(min_length=1, max_length=60)
    level: int = Field(1, ge=1, le=2)


class TidyOut(BaseModel):
    full: list[int]
    changed: int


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
    conn: sqlite3.Connection,
    doc: dict[str, Any],
    threads: list[ThreadIn],
    replaced: frozenset[str] = frozenset(),
) -> list[dict[str, str]]:
    """Swap in the new palette and move every non-full stitch to its thread's new index.

    Stitch types in `replaced` are left alone: the editor is sending them already numbered
    for the new palette. Returns a list of problems; empty means it worked.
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
        if kind in replaced:
            continue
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


def broken(e: StitchFileError, message: str) -> HTTPException:
    return unsaved(
        message, [IssueOut(path=i.path, message=i.message).model_dump() for i in e.issues]
    )


def not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, "There is no pattern with that number.")


def stored_text(conn: sqlite3.Connection, pattern_id: int) -> str:
    try:
        return store.get_text(conn, pattern_id)
    except store.NotFound as e:
        raise not_found() from e


class PatternListItem(BaseModel):
    id: int
    name: str
    created: str
    modified: str
    width: int
    height: int
    colours: int
    stitches: int


class Created(BaseModel):
    id: int


@router.get("/patterns")
def list_patterns(conn: Conn) -> list[PatternListItem]:
    items = []
    for row in db.list_patterns(conn):
        s = store.summary(conn, row)
        items.append(
            PatternListItem(
                id=row["id"], name=row["name"], created=row["created"], modified=row["modified"],
                width=s.width, height=s.height, colours=s.colours, stitches=s.stitches,
            )
        )  # fmt: skip
    return items


@router.get("/patterns/{pattern_id}")
def get_pattern(conn: Conn, pattern_id: int) -> Response:
    """The pattern's .stitch.json, exactly as stored."""
    return Response(stored_text(conn, pattern_id), media_type="application/json")


@router.put("/patterns/{pattern_id}")
async def put_pattern(conn: Conn, pattern_id: int, request: Request) -> Saved:
    """Replace a pattern with a whole .stitch.json document, checked first."""
    stored_text(conn, pattern_id)
    body = await request.body()
    if len(body) > store.MAX_IMPORT_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "That file is over 30 MB.")
    try:
        pattern = read_stitch_json(body)
    except StitchFileError as e:
        raise broken(e, "That file isn't a pattern this app can open, so nothing was saved.") from e
    return Saved(modified=store.save(conn, pattern_id, pattern))


@router.patch("/patterns/{pattern_id}")
def edit_pattern(conn: Conn, pattern_id: int, edit: PatternEdit) -> Saved:
    """Apply the editor's changes, check the whole file still holds, and save it."""
    doc: dict[str, Any] = json.loads(stored_text(conn, pattern_id))
    if edit.palette is not None:
        if edit.full is None:
            raise unsaved(
                "A new palette needs the stitches with it.",
                [{"path": "full", "message": "send the stitches with the new palette"}],
            )
        given = edit.stitches.given() if edit.stitches else {}
        problems = apply_palette(conn, doc, edit.palette, frozenset(given))
        if problems:
            raise unsaved(
                "Those changes would break the pattern, so they were not saved.", problems
            )
    if edit.grid is not None:
        if edit.full is None:
            raise unsaved(
                "A new canvas size needs the stitches with it.",
                [{"path": "full", "message": "send the stitches at the new size"}],
            )
        resized = (edit.grid.width, edit.grid.height) != (
            doc["grid"]["width"],
            doc["grid"]["height"],
        )
        doc["grid"] = {**doc["grid"], "width": edit.grid.width, "height": edit.grid.height}
        if resized and "progress" in doc:
            doc["progress"].pop("parked", None)  # the bookmark's square has moved
    if "frame" in edit.model_fields_set:
        if edit.frame is None:
            doc["source"].pop("frame", None)
        else:
            doc["source"]["frame"] = list(edit.frame)
    if edit.done is not None:
        progress = {**doc.get("progress", {}), "full": sorted(edit.done)}
        log_marks(doc, progress, edit)
        if edit.done or len(progress) > 1:
            doc["progress"] = progress
        else:
            doc.pop("progress", None)
    if edit.name is not None:
        doc["name"] = edit.name.strip() or doc["name"]
    if edit.full is not None:
        doc["stitches"]["full"] = edit.full
    if edit.stitches is not None:
        for key, stitches in edit.stitches.given().items():
            doc["stitches"][key] = stitches
    if edit.strands is not None:
        doc["strands"] = {**doc["strands"], **edit.strands.model_dump()}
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
        raise broken(e, "Those changes would break the pattern, so they were not saved.") from e
    return Saved(modified=store.save(conn, pattern_id, pattern))


def log_marks(doc: dict[str, Any], progress: dict[str, Any], edit: PatternEdit) -> None:
    """Move today's entry in the progress log by what the editor's Stitched tool marked.

    Squares newly marked count; so do squares unmarked that still hold a stitch. A square
    whose stitch was removed is not un-stitched work. Nothing is logged across a resize,
    where the squares are numbered afresh.
    """
    from app.api.progress import valid_day  # imported here: that module builds on this one

    old = set(doc.get("progress", {}).get("full", []))
    new = set(edit.done or [])
    full = edit.full if edit.full is not None else doc["stitches"]["full"]
    if len(full) != len(doc["stitches"]["full"]):
        return
    unmarked = sum(1 for i in old - new if i < len(full) and full[i] >= 0)
    delta = len(new - old) - unmarked
    if not delta:
        return
    try:
        log = log_stitches(progress.get("log"), valid_day(edit.day), delta)
    except (KeyError, TypeError, ValueError):
        return  # a log this app can't read is left as it is
    if log:
        progress["log"] = log
    else:
        progress.pop("log", None)


@router.post("/tidy")
def tidy_stitches(body: TidyIn) -> TidyOut:
    """Stray stitches merged into their surroundings, as conversion's tidy does.

    Level 1 merges single stitches, 2 also pairs. Nothing is saved: the editor applies the
    result as one step it can undo.
    """
    if len(body.full) != body.width * body.height:
        raise unsaved(
            "The stitches don't fit the grid.",
            [{"path": "full", "message": f"needs {body.width * body.height} cells"}],
        )
    grid = np.asarray(body.full, dtype=np.int16).reshape(body.height, body.width)
    if grid.max(initial=-1) >= len(body.hexes):
        raise unsaved(
            "A stitch uses a thread that isn't listed.",
            [{"path": "full", "message": "uses a palette index past the end of hexes"}],
        )
    out = tidy(grid, body.level, hexes_to_lab(body.hexes))
    return TidyOut(full=out.ravel().tolist(), changed=int(np.count_nonzero(out != grid)))


@router.delete("/patterns/{pattern_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_pattern(conn: Conn, pattern_id: int) -> None:
    try:
        store.delete(conn, pattern_id)
    except store.NotFound as e:
        raise not_found() from e


@router.post("/patterns/{pattern_id}/duplicate", status_code=status.HTTP_201_CREATED)
def duplicate_pattern(conn: Conn, pattern_id: int) -> Created:
    try:
        return Created(id=store.duplicate(conn, pattern_id))
    except store.NotFound as e:
        raise not_found() from e


@router.get("/patterns/{pattern_id}/json")
def download_pattern(conn: Conn, pattern_id: int, photo: bool = True) -> Response:
    """The .stitch.json as a download, with or without the original photo."""
    try:
        text = store.export_text(conn, pattern_id, photo=photo)
    except store.NotFound as e:
        raise not_found() from e
    name = store.download_name(json.loads(text)["name"])
    return Response(
        text,
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


async def read_import(file: UploadFile) -> bytes:
    data = await file.read(store.MAX_IMPORT_BYTES + 1)
    if len(data) > store.MAX_IMPORT_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "That file is over 30 MB.")
    if not data:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "That file is empty.")
    return data


@router.post("/patterns/import", status_code=status.HTTP_201_CREATED)
async def import_pattern(conn: Conn, file: UploadFile) -> Created:
    """A .stitch.json file in, a new pattern out. Every problem is listed if it won't open."""
    data = await read_import(file)
    try:
        return Created(id=store.import_file(conn, data))
    except StitchFileError as e:
        raise broken(e, "That file can't be opened. Nothing was imported.") from e
