"""The printable PDF chart, and the name and copyright line printed on it."""

import sqlite3
from dataclasses import replace

from fastapi import APIRouter
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app import db, store
from app.api.convert import Conn
from app.api.inventory import get_stitches_per_skein
from app.api.patterns import Saved, not_found
from app.core.pattern import Meta, Pattern
from app.export.pdf import CellSize, Paper, PdfOptions, chart_pdf

router = APIRouter(prefix="/api")

AUTHOR_KEY = "chart_author"
COPYRIGHT_KEY = "chart_copyright"


class ChartDefaults(BaseModel):
    """Printed on every chart unless a pattern sets its own."""

    author: str = Field("", max_length=200)
    copyright: str = Field("", max_length=300)


def get_defaults(conn: sqlite3.Connection) -> ChartDefaults:
    return ChartDefaults(
        author=db.get_setting(conn, AUTHOR_KEY) or "",
        copyright=db.get_setting(conn, COPYRIGHT_KEY) or "",
    )


def set_defaults(conn: sqlite3.Connection, defaults: ChartDefaults) -> None:
    db.set_setting(conn, AUTHOR_KEY, defaults.author.strip())
    db.set_setting(conn, COPYRIGHT_KEY, defaults.copyright.strip())


def credits(conn: sqlite3.Connection, pattern: Pattern) -> tuple[str, str]:
    """(author, copyright line): the pattern's own, else the defaults from settings."""
    defaults = get_defaults(conn)
    meta = pattern.meta or Meta()
    return (meta.author or defaults.author, meta.copyright or defaults.copyright)


def render(conn: sqlite3.Connection, pattern: Pattern, options: PdfOptions) -> bytes:
    author, copyright_line = credits(conn, pattern)
    return chart_pdf(
        pattern,
        options,
        stitches_per_skein=get_stitches_per_skein(conn),
        author=author,
        copyright_line=copyright_line,
    )


def pdf_name(name: str) -> str:
    return store.download_name(name).removesuffix(".stitch.json") + ".pdf"


@router.get("/patterns/{pattern_id}/pdf")
def download_pdf(
    conn: Conn,
    pattern_id: int,
    paper: Paper = Paper.A4,
    colour: bool = True,
    cell: CellSize = CellSize.MEDIUM,
) -> Response:
    """The chart: cover, key, page map and chart pages."""
    try:
        pattern = store.get(conn, pattern_id)
    except store.NotFound as e:
        raise not_found() from e
    data = render(conn, pattern, PdfOptions(paper=paper, colour=colour, cell=cell))
    return Response(
        data,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{pdf_name(pattern.name)}"'},
    )


class CreditsIn(BaseModel):
    """Blank means "use the default from settings"."""

    author: str = Field("", max_length=200)
    copyright: str = Field("", max_length=300)


def save_credits(conn: sqlite3.Connection, pattern_id: int, body: CreditsIn) -> str:
    pattern = store.get(conn, pattern_id)
    old = pattern.meta or Meta()
    meta = replace(
        old,
        author=body.author.strip() or None,
        copyright=body.copyright.strip() or None,
        extra=dict(old.extra),
    )
    return store.save(conn, pattern_id, replace(pattern, meta=meta))


@router.put("/patterns/{pattern_id}/credits")
def put_credits(conn: Conn, pattern_id: int, body: CreditsIn) -> Saved:
    try:
        return Saved(modified=save_credits(conn, pattern_id, body))
    except store.NotFound as e:
        raise not_found() from e
