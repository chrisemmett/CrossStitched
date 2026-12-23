"""The printable chart: cover, key, page map and chart pages, drawn with ReportLab.

Pure: a Pattern and options in, PDF bytes out. Everything is measured in millimetres
and converted to points at the edge.
"""

import io
from collections.abc import Iterator
from dataclasses import dataclass
from enum import StrEnum
from functools import cache
from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from PIL import Image
from reportlab.lib.colors import Color, black, white
from reportlab.lib.pagesizes import A4, LETTER
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from app.core.colour import hex_to_rgb
from app.core.inventory import DEFAULT_STITCHES_PER_SKEIN
from app.core.pattern import Pattern
from app.core.preview import finished_size, render_grid
from app.core.reduce import NO_STITCH
from app.core.usage import SKEIN_NOTE, preview_grid, thread_use

FONT_DIR = Path(__file__).resolve().parent.parent / "fonts"
FONT, FONT_BOLD = "DejaVuSans", "DejaVuSans-Bold"

OVERLAP = 2  # rows and columns repeated, shaded, from the neighbouring page
TINT = 0.6  # how far a thread colour is lightened towards white behind its symbol
GRID_GREY = Color(0.62, 0.62, 0.62)
OVERLAP_SHADE = Color(0.45, 0.45, 0.45, alpha=0.28)

MARGIN = 8.0
HEADER = 9.0
FOOTER = 5.0
GUTTER = 5.0  # room for row and column numbers on each side
CROSSHAIR_ARM = 2  # cells each way from the middle of a ten by ten block
PT_PER_MM = mm  # ReportLab's mm is points per millimetre


class Paper(StrEnum):
    A4 = "a4"
    LETTER = "letter"


class CellSize(StrEnum):
    SMALL = "small"
    MEDIUM = "medium"
    LARGE = "large"


CELL_MM = {CellSize.SMALL: 2.5, CellSize.MEDIUM: 3.0, CellSize.LARGE: 4.0}
PAGE_MM = {
    Paper.A4: (A4[0] / mm, A4[1] / mm),
    Paper.LETTER: (LETTER[0] / mm, LETTER[1] / mm),
}


@dataclass(frozen=True, slots=True)
class PdfOptions:
    paper: Paper = Paper.A4
    colour: bool = True
    cell: CellSize = CellSize.MEDIUM


@dataclass(frozen=True, slots=True)
class Tile:
    """One chart page: cells x0..x1-1 and y0..y1-1, the first `ox` columns and `oy` rows
    repeated from the page before (shaded)."""

    number: int
    x0: int
    x1: int
    y0: int
    y1: int
    ox: int
    oy: int


def _spans(total: int, per_page: int) -> list[tuple[int, int, int]]:
    """(start, end, overlap) along one axis. Each page after the first repeats OVERLAP cells."""
    if total <= per_page:
        return [(0, total, 0)]
    spans = [(0, per_page, 0)]
    while spans[-1][1] < total:
        start = spans[-1][1] - OVERLAP
        spans.append((start, min(start + per_page, total), OVERLAP))
    return spans


def cells_per_page(options: PdfOptions) -> tuple[int, int]:
    """Stitches across and down one chart page."""
    page_w, page_h = PAGE_MM[options.paper]
    cell = CELL_MM[options.cell]
    across = int((page_w - 2 * MARGIN - 2 * GUTTER) // cell)
    down = int((page_h - 2 * MARGIN - HEADER - FOOTER - 2 * GUTTER) // cell)
    return across, down


def tiles(width: int, height: int, options: PdfOptions) -> list[Tile]:
    """Chart pages in reading order: left to right, then top to bottom."""
    across, down = cells_per_page(options)
    out = []
    for y0, y1, oy in _spans(height, down):
        for x0, x1, ox in _spans(width, across):
            out.append(Tile(len(out) + 1, x0, x1, y0, y1, ox, oy))
    return out


def crosshair_centres(t: Tile) -> list[tuple[int, int]]:
    """Grid corners on this page, as (column, row) from its top left, where the fifth lines of
    the whole pattern cross: the middle of each ten by ten block."""
    return [
        (i, j)
        for j in range(t.y1 - t.y0 + 1)
        if (t.y0 + j) % 10 == 5
        for i in range(t.x1 - t.x0 + 1)
        if (t.x0 + i) % 10 == 5
    ]


@dataclass(frozen=True, slots=True)
class KeyEntry:
    symbol: str
    hex: str
    dmc: str
    name: str
    stitches: int
    skeins: int


def key_entries(pattern: Pattern, stitches_per_skein: int) -> list[KeyEntry]:
    return [
        KeyEntry(t.symbol, t.hex, t.dmc, t.name, u.stitches, u.skeins(stitches_per_skein))
        for t, u in zip(pattern.palette, thread_use(pattern), strict=True)
    ]


@cache
def _register_fonts() -> None:
    pdfmetrics.registerFont(TTFont(FONT, str(FONT_DIR / "DejaVuSans.ttf")))
    pdfmetrics.registerFont(TTFont(FONT_BOLD, str(FONT_DIR / "DejaVuSans-Bold.ttf")))


def _rgb(hex_value: str) -> Color:
    r, g, b = hex_to_rgb(hex_value)
    return Color(r / 255, g / 255, b / 255)


def _tint(hex_value: str) -> Color:
    r, g, b = (c / 255 for c in hex_to_rgb(hex_value))
    return Color(r + (1 - r) * TINT, g + (1 - g) * TINT, b + (1 - b) * TINT)


def _plural(n: int, word: str, plural: str | None = None) -> str:
    return f"{n:,} {word if n == 1 else (plural or word + 's')}"


class ChartWriter:
    def __init__(
        self,
        pattern: Pattern,
        options: PdfOptions,
        *,
        stitches_per_skein: int = DEFAULT_STITCHES_PER_SKEIN,
        author: str = "",
        copyright_line: str = "",
    ) -> None:
        _register_fonts()
        self.p = pattern
        self.o = options
        self.page_w, self.page_h = PAGE_MM[options.paper]
        self.cell = CELL_MM[options.cell]
        self.key = key_entries(pattern, stitches_per_skein)
        self.per_skein = stitches_per_skein
        self.author = author.strip()
        self.copyright = copyright_line.strip()
        self.tiles = tiles(pattern.width, pattern.height, options)
        self.buf = io.BytesIO()
        self.c = Canvas(
            self.buf,
            pagesize=(self.page_w * mm, self.page_h * mm),
            pageCompression=1,
            invariant=1,
        )
        self.c.setTitle(pattern.name)
        self.c.setAuthor(self.author)
        self.c.setCreator("CrossStitched")
        self.c.setSubject("Cross stitch chart")
        self.page_no = 0

    # Drawing helpers, all in millimetres from the bottom left

    def text(
        self, x: float, y: float, s: str, size: float, *, bold: bool = False, align: str = "left"
    ) -> None:
        self.c.setFont(FONT_BOLD if bold else FONT, size)
        if align == "centre":
            self.c.drawCentredString(x * mm, y * mm, s)
        elif align == "right":
            self.c.drawRightString(x * mm, y * mm, s)
        else:
            self.c.drawString(x * mm, y * mm, s)

    def fitted(self, s: str, size: float, width_mm: float, *, bold: bool = False) -> str:
        """`s`, cut short with an ellipsis if it would be wider than `width_mm`."""
        font = FONT_BOLD if bold else FONT
        if pdfmetrics.stringWidth(s, font, size) <= width_mm * mm:
            return s
        while s and pdfmetrics.stringWidth(s + "…", font, size) > width_mm * mm:
            s = s[:-1]
        return s.rstrip() + "…"

    def footer(self) -> None:
        self.page_no += 1
        self.c.setFillColor(black)
        bits = [b for b in (self.copyright, self.author and f"Designed by {self.author}") if b]
        left = " · ".join(bits) or self.p.name
        self.text(MARGIN, MARGIN - 2, self.fitted(left, 7, self.page_w - 2 * MARGIN - 30), 7)
        self.text(self.page_w - MARGIN, MARGIN - 2, f"Page {self.page_no}", 7, align="right")

    def new_page(self) -> None:
        self.footer()
        self.c.showPage()

    # Pages

    def cover(self) -> None:
        p = self.p
        top = self.page_h - MARGIN - 4
        self.c.setFillColor(black)
        self.text(MARGIN, top - 6, self.fitted(p.name, 22, self.page_w - 2 * MARGIN), 22, bold=True)
        y = top - 13
        if self.author:
            self.text(MARGIN, y, f"Designed by {self.author}", 11)
            y -= 6

        # The preview, one crisp block per stitch.
        box_w = self.page_w - 2 * MARGIN
        box_h = self.page_h * 0.5
        scale = min(box_w / p.width, box_h / p.height)
        img_w, img_h = p.width * scale, p.height * scale
        rgb = render_grid(preview_grid(p), [t.hex for t in p.palette], p.fabric.colour)
        if not self.o.colour:
            grey = (rgb @ np.array([0.299, 0.587, 0.114])).round().astype(np.uint8)
            rgb = np.repeat(grey[..., None], 3, axis=2)
        self.image(rgb, MARGIN + (box_w - img_w) / 2, y - 4 - img_h, img_w, img_h)
        y -= img_h + 14

        size = finished_size(p.width, p.height, p.fabric.count)
        total = sum(e.stitches for e in self.key)
        facts = [
            ("Grid", f"{p.width} × {p.height} stitches"),
            ("Fabric", f"{p.fabric.count} count"),
            ("Finished size", f"{size.width_cm:.1f} × {size.height_cm:.1f} cm"),
            ("", f"{size.width_in:.1f} × {size.height_in:.1f} in"),
            ("Threads", _plural(len(p.palette), "colour")),
            ("Stitches", f"{total:,} full"),
            ("Chart", _plural(len(self.tiles), "page")),
        ]
        for label, value in facts:
            self.text(MARGIN, y, label, 10, bold=True)
            self.text(MARGIN + 34, y, value, 10)
            y -= 5.5
        if p.meta and p.meta.notes:
            y -= 3
            for line in self.wrap(p.meta.notes, 10, self.page_w - 2 * MARGIN)[:12]:
                self.text(MARGIN, y, line, 10)
                y -= 5
        self.text(
            MARGIN,
            MARGIN + 6,
            "Thread colours on screen and paper are approximations; check against real thread.",
            8,
        )
        self.new_page()

    def wrap(self, s: str, size: float, width_mm: float) -> list[str]:
        lines: list[str] = []
        for para in s.splitlines() or [""]:
            line = ""
            for word in para.split():
                trial = f"{line} {word}".strip()
                if pdfmetrics.stringWidth(trial, FONT, size) <= width_mm * mm or not line:
                    line = trial
                else:
                    lines.append(line)
                    line = word
            lines.append(line)
        return lines

    def image(self, rgb: NDArray[np.uint8], x: float, y: float, w: float, h: float) -> None:
        """Upscaled with nearest neighbour first, so viewers can't blur the stitches together."""
        factor = max(1, min(12, 1600 // max(rgb.shape[:2])))
        im = Image.fromarray(np.ascontiguousarray(rgb), mode="RGB")
        if factor > 1:
            im = im.resize((im.width * factor, im.height * factor), Image.Resampling.NEAREST)
        self.c.drawImage(ImageReader(im), x * mm, y * mm, w * mm, h * mm)

    def key_pages(self) -> None:
        row_h = 6.5
        cols = [
            ("Symbol", 0),
            ("", 16),
            ("DMC", 28),
            ("Name", 48),
            ("Stitches", 0),
            ("Skeins", 0),
        ]
        right_stitches = self.page_w - MARGIN - 22
        right_skeins = self.page_w - MARGIN
        name_width = right_stitches - 22 - (MARGIN + 48)
        entries = list(self.key)
        notes = self.key_notes()
        notes_h = 12 + 4 * len(notes)
        first = True
        while entries or first:
            top = self.page_h - MARGIN - 4
            self.c.setFillColor(black)
            self.text(MARGIN, top - 6, "Key" if first else "Key (continued)", 16, bold=True)
            y = top - 15
            for label, x in cols[:4]:
                self.text(MARGIN + x, y, label, 8, bold=True)
            self.text(right_stitches, y, "Stitches", 8, bold=True, align="right")
            self.text(right_skeins, y, "Skeins", 8, bold=True, align="right")
            y -= 2
            self.c.setStrokeColor(black)
            self.c.setLineWidth(0.6)
            self.c.line(MARGIN * mm, y * mm, (self.page_w - MARGIN) * mm, y * mm)
            y -= row_h
            while entries and y > MARGIN + FOOTER + (notes_h if len(entries) == 1 else 8):
                e = entries.pop(0)
                box = row_h - 1.5
                self.c.setStrokeColor(GRID_GREY)
                self.c.setLineWidth(0.4)
                self.c.setFillColor(_tint(e.hex) if self.o.colour else white)
                self.c.rect(MARGIN * mm, (y - 1.2) * mm, box * mm, box * mm, stroke=1, fill=1)
                self.c.setFillColor(black)
                self.text(MARGIN + box / 2, y + 0.2, e.symbol, 8, align="centre")
                if self.o.colour:
                    self.c.setFillColor(_rgb(e.hex))
                    self.c.rect(
                        (MARGIN + 16) * mm, (y - 1.2) * mm, 8 * mm, box * mm, stroke=1, fill=1
                    )
                    self.c.setFillColor(black)
                self.text(MARGIN + 28, y, e.dmc, 9, bold=True)
                self.text(MARGIN + 48, y, self.fitted(e.name, 9, name_width), 9)
                self.text(right_stitches, y, f"{e.stitches:,}", 9, align="right")
                self.text(right_skeins, y, str(e.skeins), 9, align="right")
                y -= row_h
            if not entries:
                total = sum(e.stitches for e in self.key)
                skeins = sum(e.skeins for e in self.key)
                self.c.setStrokeColor(black)
                self.c.line(
                    MARGIN * mm,
                    (y + row_h - 2) * mm,
                    (self.page_w - MARGIN) * mm,
                    (y + row_h - 2) * mm,
                )
                self.text(MARGIN + 28, y - 1, "Total", 9, bold=True)
                self.text(right_stitches, y - 1, f"{total:,}", 9, bold=True, align="right")
                self.text(right_skeins, y - 1, str(skeins), 9, bold=True, align="right")
                for i, line in enumerate(notes):
                    self.text(MARGIN, y - 9 - 4 * i, line, 8)
            first = False
            self.new_page()

    def key_notes(self) -> list[str]:
        p, s = self.p, self.p.strands
        width = self.page_w - 2 * MARGIN
        parts = [f"Strands: {_plural(s.full, 'strand')} for full stitches"]
        if p.half or p.quarter or p.three_quarter:
            parts.append(f"{s.partial} for partial stitches")
        if p.back:
            parts.append(f"{s.back} for backstitch")
        if p.knot:
            parts.append(f"{s.knot} for French knots")
        text = [", ".join(parts) + ", unless the chart says otherwise."]
        legend = []
        if p.half:
            legend.append("a diagonal line with a small symbol is a half stitch")
        if p.quarter:
            legend.append("a small symbol in a corner is a quarter stitch")
        if p.three_quarter:
            legend.append(
                "a small symbol in a corner with a diagonal line is a three-quarter stitch"
            )
        if p.back:
            legend.append("lines along the grid are backstitch, labelled with their symbol")
        if p.knot:
            legend.append("circles are French knots")
        if legend:
            sentence = "; ".join(legend)
            text.append(sentence[0].upper() + sentence[1:] + ".")
        text.append(
            "Arrows on the edges of the chart, and the dashed lines between them, mark the "
            "centre of the design: a good place to start."
        )
        text.append(SKEIN_NOTE.format(per_skein=self.per_skein))
        return [line for para in text for line in self.wrap(para, 8, width)]

    def page_map(self) -> None:
        if len(self.tiles) <= 1:
            return
        p = self.p
        top = self.page_h - MARGIN - 4
        self.c.setFillColor(black)
        self.text(MARGIN, top - 6, "Page map", 16, bold=True)
        self.text(
            MARGIN, top - 13, "Each numbered area is one chart page, in the order they follow.", 9
        )
        box_w = self.page_w - 2 * MARGIN
        box_h = self.page_h - 2 * MARGIN - 40
        scale = min(box_w / p.width, box_h / p.height)
        x0 = MARGIN + (box_w - p.width * scale) / 2
        y_top = top - 20
        rgb = render_grid(preview_grid(p), [t.hex for t in p.palette], p.fabric.colour)
        faded = (rgb.astype(np.float32) * 0.45 + 255 * 0.55).astype(np.uint8)
        if not self.o.colour:
            grey = (faded @ np.array([0.299, 0.587, 0.114])).round().astype(np.uint8)
            faded = np.repeat(grey[..., None], 3, axis=2)
        self.image(faded, x0, y_top - p.height * scale, p.width * scale, p.height * scale)
        self.c.setStrokeColor(black)
        self.c.setLineWidth(0.6)
        self.c.setDash(2.2, 1.6)
        centre_x = x0 + p.width / 2 * scale
        centre_y = y_top - p.height / 2 * scale
        self.c.line(centre_x * mm, y_top * mm, centre_x * mm, (y_top - p.height * scale) * mm)
        self.c.line(x0 * mm, centre_y * mm, (x0 + p.width * scale) * mm, centre_y * mm)
        self.c.setDash()
        self.c.setLineWidth(1.2)
        for t in self.tiles:
            left, right = x0 + t.x0 * scale, x0 + t.x1 * scale
            upper, lower = y_top - t.y0 * scale, y_top - t.y1 * scale
            self.c.rect(left * mm, lower * mm, (right - left) * mm, (upper - lower) * mm)
            size = max(8.0, min(28.0, min(right - left, upper - lower) * 0.8))
            self.c.setFillColor(black)
            self.text(
                (left + right) / 2,
                (upper + lower) / 2 - size * 0.35 / PT_PER_MM,
                str(t.number),
                size,
                bold=True,
                align="centre",
            )
        self.new_page()

    def chart_pages(self) -> None:
        for t in self.tiles:
            self.chart_page(t)
            self.new_page()

    def chart_page(self, t: Tile) -> None:
        p, c, cell = self.p, self.c, self.cell
        cols, rows = t.x1 - t.x0, t.y1 - t.y0
        # Grid origin: top left of cell (t.x0, t.y0), in mm.
        gx = MARGIN + GUTTER
        gy = self.page_h - MARGIN - HEADER - GUTTER
        c.setFillColor(black)
        self.text(MARGIN, self.page_h - MARGIN - 4, self.fitted(p.name, 11, 110), 11, bold=True)
        self.text(
            self.page_w - MARGIN,
            self.page_h - MARGIN - 4,
            f"Chart page {t.number} of {len(self.tiles)} · columns {t.x0 + 1} to {t.x1}, "
            f"rows {t.y0 + 1} to {t.y1}",
            8,
            align="right",
        )

        block = p.full[t.y0 : t.y1, t.x0 : t.x1]

        # Fills: runs of one thread along each row become one rectangle.
        if self.o.colour:
            tints = [_tint(th.hex) for th in p.palette]
            for r in range(rows):
                row = block[r]
                y = (gy - (r + 1) * cell) * mm
                for v, start, end in _runs(row):
                    if v == NO_STITCH:
                        continue
                    c.setFillColor(tints[v])
                    c.rect((gx + start * cell) * mm, y, (end - start) * cell * mm, cell * mm, 0, 1)

        # Overlap with the previous page, shaded.
        c.setFillColor(OVERLAP_SHADE)
        if t.ox:
            c.rect(gx * mm, (gy - rows * cell) * mm, t.ox * cell * mm, rows * cell * mm, 0, 1)
        if t.oy:
            c.rect(
                (gx + t.ox * cell) * mm,
                (gy - t.oy * cell) * mm,
                (cols - t.ox) * cell * mm,
                t.oy * cell * mm,
                0,
                1,
            )

        # Symbols: one text object for the whole page.
        size = cell * PT_PER_MM * 0.72  # mm to points, then about three quarters of the cell
        symbols = [th.symbol for th in p.palette]
        text = c.beginText()
        text.setFont(FONT, size)
        text.setFillColor(black)
        widths = {s: pdfmetrics.stringWidth(s, FONT, size) for s in symbols}
        baseline = cell * mm / 2 - size * 0.36
        for r in range(rows):
            y = (gy - (r + 1) * cell) * mm + baseline
            for x in np.flatnonzero(block[r] != NO_STITCH):
                s = symbols[block[r, x]]
                cx = (gx + (x + 0.5) * cell) * mm - widths[s] / 2
                text.setTextOrigin(cx, y)
                text.textOut(s)
        c.drawText(text)

        self.draw_layers(t, gx, gy)

        # Gridlines: thin every stitch, bold every ten (counted across the whole pattern).
        left, right = gx * mm, (gx + cols * cell) * mm
        top, bottom = gy * mm, (gy - rows * cell) * mm
        c.setStrokeColor(GRID_GREY)
        c.setLineWidth(0.25)
        for i in range(cols + 1):
            if (t.x0 + i) % 10:
                x = (gx + i * cell) * mm
                c.line(x, bottom, x, top)
        for j in range(rows + 1):
            if (t.y0 + j) % 10:
                y = (gy - j * cell) * mm
                c.line(left, y, right, y)
        c.setStrokeColor(black)
        c.setLineWidth(0.9)
        for i in range(cols + 1):
            if (t.x0 + i) % 10 == 0 or i in (0, cols):
                x = (gx + i * cell) * mm
                c.line(x, bottom, x, top)
        for j in range(rows + 1):
            if (t.y0 + j) % 10 == 0 or j in (0, rows):
                y = (gy - j * cell) * mm
                c.line(left, y, right, y)

        # Fives: a crosshair where the fifth lines cross, in the middle of each block of ten.
        for i, j in crosshair_centres(t):
            x, y = (gx + i * cell) * mm, (gy - j * cell) * mm
            x0 = (gx + max(i - CROSSHAIR_ARM, 0) * cell) * mm
            x1 = (gx + min(i + CROSSHAIR_ARM, cols) * cell) * mm
            y0 = (gy - max(j - CROSSHAIR_ARM, 0) * cell) * mm
            y1 = (gy - min(j + CROSSHAIR_ARM, rows) * cell) * mm
            c.line(x0, y, x1, y)
            c.line(x, y0, x, y1)

        self.centre_marks(t, gx, gy)

        # Numbers on all four edges, at every tenth line.
        c.setFillColor(black)
        for i in range(cols + 1):
            n = t.x0 + i
            if n % 10 == 0 and n:
                x = gx + i * cell
                self.text(x, gy + 1.2, str(n), 6, align="centre")
                self.text(x, gy - rows * cell - 3.2, str(n), 6, align="centre")
        for j in range(rows + 1):
            n = t.y0 + j
            if n % 10 == 0 and n:
                y = gy - j * cell - 0.8
                self.text(gx - 0.8, y, str(n), 6, align="right")
                self.text(gx + cols * cell + 0.8, y, str(n), 6)

    def centre_marks(self, t: Tile, gx: float, gy: float) -> None:
        """The design's centre, where it falls on this page: a dashed line across the chart
        and an arrow at each end, out past the row and column numbers so they never meet."""
        p, c, cell = self.p, self.c, self.cell
        cols, rows = t.x1 - t.x0, t.y1 - t.y0
        cx, cy = p.width / 2, p.height / 2
        across = t.x0 <= cx <= t.x1
        down = t.y0 <= cy <= t.y1
        c.setStrokeColor(black)
        c.setFillColor(black)
        c.setLineWidth(0.6)
        c.setDash(2.2, 1.6)
        if across:
            x = gx + (cx - t.x0) * cell
            c.line(x * mm, gy * mm, x * mm, (gy - rows * cell) * mm)
        if down:
            y = gy - (cy - t.y0) * cell
            c.line(gx * mm, y * mm, (gx + cols * cell) * mm, y * mm)
        c.setDash()

        size = 1.8  # arrow length, mm

        def arrow(tip_x: float, tip_y: float, dx: float, dy: float) -> None:
            """A filled triangle pointing along (dx, dy), its tip at the point, in mm."""
            bx, by = tip_x - dx * size, tip_y - dy * size
            half = size * 0.6
            path = c.beginPath()
            path.moveTo(tip_x * mm, tip_y * mm)
            path.lineTo((bx - dy * half) * mm, (by - dx * half) * mm)
            path.lineTo((bx + dy * half) * mm, (by + dx * half) * mm)
            path.close()
            c.drawPath(path, stroke=0, fill=1)

        if across:
            x = gx + (cx - t.x0) * cell
            arrow(x, gy + 3.8, 0, -1)
            arrow(x, gy - rows * cell - 3.8, 0, 1)
        if down:
            y = gy - (cy - t.y0) * cell
            arrow(gx - 5.2, y, 1, 0)
            arrow(gx + cols * cell + 5.2, y, -1, 0)

    def draw_layers(self, t: Tile, gx: float, gy: float) -> None:
        """Partial stitches, backstitch and knots, in that order, on one chart page."""
        p, c, cell = self.p, self.c, self.cell
        if not (p.half or p.quarter or p.three_quarter or p.back or p.knot):
            return
        cols, rows = t.x1 - t.x0, t.y1 - t.y0

        def px(x: float) -> float:
            return (gx + (x - t.x0) * cell) * mm

        def py(y: float) -> float:
            return (gy - (y - t.y0) * cell) * mm

        def ink(index: int) -> Color:
            return _rgb(p.palette[index].hex) if self.o.colour else black

        def inside(x: float, y: float) -> bool:
            return t.x0 <= x < t.x1 and t.y0 <= y < t.y1

        small = cell * PT_PER_MM * 0.42
        corner_offset = {
            "tl": (0.27, 0.27),
            "tr": (0.73, 0.27),
            "bl": (0.27, 0.73),
            "br": (0.73, 0.73),
        }

        def symbol_at(index: int, x: float, y: float, size: float) -> None:
            s = p.palette[index].symbol
            c.setFillColor(black)
            c.setFont(FONT, size)
            c.drawCentredString(x, y - size * 0.36, s)

        def tint_rect(index: int, x: float, y: float, w: float, h: float) -> None:
            if self.o.colour:
                c.setFillColor(_tint(p.palette[index].hex))
                c.rect(px(x), py(y + h), w * cell * mm, h * cell * mm, 0, 1)

        def diagonal(index: int, x: int, y: int, d: str) -> None:
            c.setStrokeColor(ink(index))
            c.setLineWidth(max(0.6, cell * mm * 0.12))
            c.setLineCap(1)
            ends = ((x, y + 1), (x + 1, y)) if d == "/" else ((x, y), (x + 1, y + 1))
            (ax, ay), (bx, by) = ends
            inset = 0.12
            c.line(
                px(ax + (bx - ax) * inset),
                py(ay + (by - ay) * inset),
                px(bx - (bx - ax) * inset),
                py(by - (by - ay) * inset),
            )

        for h in p.half:
            if inside(h.x, h.y):
                diagonal(h.t, h.x, h.y, h.dir)
                cx, cy = (0.27, 0.27) if h.dir == "/" else (0.73, 0.27)
                symbol_at(h.t, px(h.x + cx), py(h.y + cy), small)
        for q in p.quarter:
            if inside(q.x, q.y):
                ox, oy = corner_offset[q.corner]
                tint_rect(q.t, q.x + (ox > 0.5) / 2, q.y + (oy > 0.5) / 2, 0.5, 0.5)
                symbol_at(q.t, px(q.x + ox), py(q.y + oy), small)
        for q in p.three_quarter:
            if inside(q.x, q.y):
                ox, oy = corner_offset[q.corner]
                tint_rect(q.t, q.x + (ox > 0.5) / 2, q.y + (oy > 0.5) / 2, 0.5, 0.5)
                diagonal(q.t, q.x, q.y, q.dir)
                symbol_at(q.t, px(q.x + ox), py(q.y + oy), small)

        # Backstitch and knots may cross the page edge: clip them to the grid.
        c.saveState()
        clip = c.beginPath()
        clip.rect(px(t.x0), py(t.y1), cols * cell * mm, rows * cell * mm)
        c.clipPath(clip, stroke=0, fill=0)
        c.setLineCap(1)
        c.setLineJoin(1)
        width = max(0.9, cell * mm * 0.22)
        for b in p.back:
            xs = [x for x, _ in b.points]
            ys = [y for _, y in b.points]
            if max(xs) < t.x0 or min(xs) > t.x1 or max(ys) < t.y0 or min(ys) > t.y1:
                continue
            line_w = width * ((b.strands or p.strands.back) ** 0.5)
            path = c.beginPath()
            path.moveTo(px(xs[0]), py(ys[0]))
            for x, y in zip(xs[1:], ys[1:], strict=True):
                path.lineTo(px(x), py(y))
            if self.o.colour:  # a white edge keeps the line clear of stitches the same colour
                c.setStrokeColor(white)
                c.setLineWidth(line_w + 1.2)
                c.drawPath(path, stroke=1, fill=0)
            c.setStrokeColor(ink(b.t))
            c.setLineWidth(line_w)
            c.drawPath(path, stroke=1, fill=0)
            # Label the line with its symbol, on a white disc at the start of its first segment.
            lx = (xs[0] + xs[1]) / 2 if len(xs) > 1 else xs[0]
            ly = (ys[0] + ys[1]) / 2 if len(ys) > 1 else ys[0]
            if t.x0 <= lx <= t.x1 and t.y0 <= ly <= t.y1:
                c.setFillColor(white)
                c.setStrokeColor(ink(b.t))
                c.setLineWidth(0.4)
                c.circle(px(lx), py(ly), cell * mm * 0.28, stroke=1, fill=1)
                symbol_at(b.t, px(lx), py(ly), small)
        for k in p.knot:
            if not (t.x0 <= k.x <= t.x1 and t.y0 <= k.y <= t.y1):
                continue
            c.setFillColor(_rgb(p.palette[k.t].hex) if self.o.colour else white)
            c.setStrokeColor(black)
            c.setLineWidth(0.5)
            c.circle(px(k.x), py(k.y), cell * mm * 0.34, stroke=1, fill=1)
            if not self.o.colour:
                symbol_at(k.t, px(k.x), py(k.y), small)
        c.restoreState()

    def write(self) -> bytes:
        self.cover()
        self.key_pages()
        self.page_map()
        self.chart_pages()
        self.c.save()
        return self.buf.getvalue()


def _runs(row: NDArray[np.integer]) -> Iterator[tuple[int, int, int]]:
    """(value, start, end) for each run of equal values."""
    if not len(row):
        return
    edges = np.flatnonzero(np.diff(row)) + 1
    starts = np.concatenate(([0], edges))
    ends = np.concatenate((edges, [len(row)]))
    for s, e in zip(starts, ends, strict=True):
        yield int(row[s]), int(s), int(e)


def chart_pdf(
    pattern: Pattern,
    options: PdfOptions | None = None,
    *,
    stitches_per_skein: int = DEFAULT_STITCHES_PER_SKEIN,
    author: str = "",
    copyright_line: str = "",
) -> bytes:
    """The whole chart as PDF bytes."""
    return ChartWriter(
        pattern,
        options or PdfOptions(),
        stitches_per_skein=stitches_per_skein,
        author=author,
        copyright_line=copyright_line,
    ).write()


def page_count(width: int, height: int, options: PdfOptions | None = None) -> int:
    return len(tiles(width, height, options or PdfOptions()))
