"""The printable PDF chart (epic #11)."""

import base64
import re
import zlib
from dataclasses import replace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.core.pattern import Meta, Pattern, Source, Thread
from app.core.symbols import SYMBOLS
from app.export.pdf import (
    OVERLAP,
    CellSize,
    Paper,
    PdfOptions,
    cells_per_page,
    chart_pdf,
    crosshair_centres,
    key_entries,
    page_count,
    tiles,
)
from tests.test_editor import current
from tests.test_saving import convert, import_threads


def make_pattern(width: int = 30, height: int = 20, colours: int = 3) -> Pattern:
    palette = [
        Thread(str(300 + i), f"Shade {i}", f"#{(40 * i) % 256:02X}6080", SYMBOLS[i])
        for i in range(colours)
    ]
    full = (np.arange(width * height).reshape(height, width) // 7 % colours).astype(np.int16)
    full[0, 0] = -1
    return Pattern(
        name="Garden sunset",
        created="2026-12-20T00:00:00Z",
        modified="2026-12-20T00:00:00Z",
        full=full,
        palette=palette,
        source=Source(thumbnail="data:image/png;base64,"),
    )


def page_total(pdf: bytes) -> int:
    return len(re.findall(rb"/Type /Page\b", pdf))


def all_text(pdf: bytes) -> bytes:
    """Every decompressed content stream joined, for checking what is printed."""
    out = []
    for m in re.finditer(rb"stream\r?\n(.*?)endstream", pdf, re.S):
        raw = m.group(1).strip()
        if raw.endswith(b"~>"):  # ReportLab wraps compressed streams in ASCII85
            raw = base64.a85decode(raw, adobe=True)
        try:
            out.append(zlib.decompress(raw))
        except zlib.error:
            out.append(raw)
    return b"\n".join(out)


# Layout


def test_default_page_holds_about_sixty_by_eighty_five() -> None:
    assert cells_per_page(PdfOptions()) == (61, 85)
    small = cells_per_page(PdfOptions(cell=CellSize.SMALL))
    large = cells_per_page(PdfOptions(cell=CellSize.LARGE))
    assert small[0] > 61 > large[0]
    letter = cells_per_page(PdfOptions(paper=Paper.LETTER))
    assert letter[0] > 61 and letter[1] < 85  # wider, shorter paper


def test_tiles_cover_the_grid_with_two_cell_overlap() -> None:
    w, h = 200, 150
    ts = tiles(w, h, PdfOptions())
    across, down = cells_per_page(PdfOptions())
    covered = np.zeros((h, w), int)
    for t in ts:
        assert t.x1 - t.x0 <= across and t.y1 - t.y0 <= down
        covered[t.y0 : t.y1, t.x0 : t.x1] += 1
        assert t.ox == (OVERLAP if t.x0 else 0) and t.oy == (OVERLAP if t.y0 else 0)
    assert covered.min() >= 1
    # Reading order, numbered from 1.
    assert [t.number for t in ts] == list(range(1, len(ts) + 1))
    assert ts[1].x0 == ts[0].x1 - OVERLAP and ts[1].y0 == 0


def test_small_pattern_is_one_page_without_overlap() -> None:
    [t] = tiles(40, 30, PdfOptions())
    assert (t.x0, t.x1, t.y0, t.y1, t.ox, t.oy) == (0, 40, 0, 30, 0, 0)


def test_key_counts_and_skeins_round_up() -> None:
    p = make_pattern(40, 40, 2)
    entries = key_entries(p, stitches_per_skein=500)
    assert sum(e.stitches for e in entries) == 40 * 40 - 1
    for e in entries:
        assert e.skeins == -(-e.stitches // 500)


# Whole documents


def test_pdf_has_cover_key_and_chart() -> None:
    pdf = chart_pdf(make_pattern(), author="Chris", copyright_line="© 2026 Chris")
    assert pdf.startswith(b"%PDF")
    assert page_total(pdf) == 3  # cover, key, one chart page (no page map for one page)
    assert b"/Title" in pdf


def test_big_pattern_adds_page_map_and_chart_pages() -> None:
    p = make_pattern(150, 100, 5)
    pdf = chart_pdf(p)
    assert page_total(pdf) == 1 + 1 + 1 + page_count(150, 100)


@pytest.mark.parametrize("paper", list(Paper))
@pytest.mark.parametrize("cell", list(CellSize))
@pytest.mark.parametrize("colour", [True, False])
def test_every_option_combination_renders(paper: Paper, cell: CellSize, colour: bool) -> None:
    options = PdfOptions(paper, colour, cell)
    charts = page_count(70, 90, options)
    page_map = 1 if charts > 1 else 0
    assert page_total(chart_pdf(make_pattern(70, 90), options)) == 2 + page_map + charts


def test_sixty_threads_spill_the_key_onto_a_second_page() -> None:
    p = make_pattern(60, 60, 60)
    assert page_total(chart_pdf(p)) == 1 + 2 + 1


def test_black_and_white_has_no_tinted_cells() -> None:
    p = make_pattern(20, 10, 2)
    colour = all_text(chart_pdf(p, PdfOptions(colour=True)))
    mono = all_text(chart_pdf(p, PdfOptions(colour=False)))
    fills = re.compile(rb"[\d.]+ [\d.]+ [\d.]+ rg")
    tinted = {f for f in fills.findall(colour)}
    plain = {f for f in fills.findall(mono)}
    assert len(tinted) > len(plain)  # every thread's tint, on top of black, white and greys
    assert len(plain) <= 4


def test_pdf_is_deterministic() -> None:
    p = replace(make_pattern(), meta=Meta(notes="Start in the middle."))
    assert chart_pdf(p) == chart_pdf(p)


def test_large_pattern_is_quick_enough() -> None:
    import time

    p = make_pattern(400, 400, 60)
    start = time.perf_counter()
    chart_pdf(p)
    assert time.perf_counter() - start < 15


# Web


def test_pdf_download(client: TestClient) -> None:
    import_threads(client)
    pid = convert(client)
    r = client.get(f"/api/patterns/{pid}/pdf?paper=letter&colour=false&cell=large")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"].endswith('.pdf"')
    assert r.content.startswith(b"%PDF")
    assert client.get(f"/api/patterns/{pid}/pdf?paper=a3").status_code == 422
    assert client.get("/api/patterns/999/pdf").status_code == 404


def test_pattern_page_offers_the_chart(client: TestClient) -> None:
    import_threads(client)
    pid = convert(client)
    html = client.get(f"/patterns/{pid}").text
    assert f'action="/api/patterns/{pid}/pdf"' in html
    for value in ("a4", "letter", "small", "medium", "large"):
        assert f'value="{value}"' in html


def test_credits_default_from_settings_and_pattern_wins(client: TestClient) -> None:
    import_threads(client)
    pid = convert(client)
    r = client.post("/settings/chart", data={"author": "Chris", "copyright": "© 2026 Chris"})
    assert "Chart name and copyright saved." in r.text
    assert 'value="Chris"' in client.get("/settings").text
    page = client.get(f"/patterns/{pid}").text
    assert 'placeholder="Chris"' in page  # the default shows through

    from app import db
    from app.api import charts

    def credits() -> tuple[str, str]:
        conn = db.connect()
        try:
            from app import store

            return charts.credits(conn, store.get(conn, pid))
        finally:
            conn.close()

    assert credits() == ("Chris", "© 2026 Chris")
    r = client.post(f"/patterns/{pid}/credits", data={"author": "Sam", "copyright": ""})
    assert r.status_code == 200 and "Saved." in r.text
    assert current(client, pid)["meta"]["author"] == "Sam"
    assert credits() == ("Sam", "© 2026 Chris")
    # The API does the same; blank goes back to the default.
    assert client.put(f"/api/patterns/{pid}/credits", json={}).status_code == 200
    assert credits() == ("Chris", "© 2026 Chris")
    assert "author" not in current(client, pid).get("meta", {})


def test_page_size_matches_the_paper() -> None:
    letter = chart_pdf(make_pattern(), PdfOptions(paper=Paper.LETTER))
    assert b"/MediaBox [ 0 0 612 792 ]" in letter
    a4 = chart_pdf(make_pattern(), PdfOptions(paper=Paper.A4))
    assert b"/MediaBox [ 0 0 595.2756 841.8898 ]" in a4


# Partial stitches, backstitch and knots (epic #13)


def layered_pattern() -> Pattern:
    from app.core.pattern import BackStitch, HalfStitch, Knot, QuarterStitch, ThreeQuarterStitch

    p = make_pattern(70, 20, 3)
    for x in (2, 3, 4, 5):
        p.full[2, x] = -1
    return replace(
        p,
        half=[HalfStitch(2, 2, 0, "/"), HalfStitch(3, 2, 1, "\\")],
        quarter=[QuarterStitch(4, 2, 2, "br")],
        three_quarter=[ThreeQuarterStitch(5, 2, 0, "/", "tl")],
        # Crosses the page edge at column 61, so it shows on both pages.
        back=[BackStitch(1, [(55, 5), (66, 5), (66, 9.5)])],
        knot=[Knot(10.5, 10, 2, 2)],
    )


def test_other_stitches_print_on_the_chart_and_in_the_key() -> None:
    p = layered_pattern()
    for colour in (True, False):
        text = all_text(chart_pdf(p, PdfOptions(colour=colour)))
        assert b"half stitch" in text and b"French knots" in text
        assert b"1 for backstitch" in text
        assert b"Strands: 2 strands for full stitches, 2 for partial stitches" in text
    plain = all_text(chart_pdf(make_pattern(70, 20, 3)))
    assert b"half stitch" not in plain and b"partial stitches" not in plain


def test_key_counts_every_kind_of_stitch() -> None:
    p = layered_pattern()
    entries = key_entries(p, 1600)
    base = key_entries(make_pattern(70, 20, 3), 1600)
    added = [e.stitches - b.stitches for e, b in zip(entries, base, strict=True)]
    # Four full stitches became four partials, plus 11 + 5 backstitches and a knot.
    assert sum(added) == -4 + 4 + 16 + 1


def test_chart_marks_the_centre() -> None:
    text = all_text(chart_pdf(make_pattern(30, 20, 3)))
    assert b"Arrows on the edges" in text
    # One chart page, so one dashed centre line each way, drawn in one dash setting.
    assert len(re.findall(rb"\[2\.2 1\.6\] 0 d", text)) == 1


def test_chart_marks_the_fives_with_crosshairs(monkeypatch: pytest.MonkeyPatch) -> None:
    # Counted across the whole pattern, so the second page marks column 65, not five in from its own edge.
    [first, second] = tiles(70, 20, PdfOptions())
    assert crosshair_centres(first) == [(x, y) for y in (5, 15) for x in (5, 15, 25, 35, 45, 55)]
    assert crosshair_centres(second) == [(65 - second.x0, y) for y in (5, 15)]

    def lines(pdf: bytes) -> int:
        return len(re.findall(rb" l\b", all_text(pdf)))

    p = make_pattern(30, 20, 3)
    with_marks = lines(chart_pdf(p))
    monkeypatch.setattr("app.export.pdf.crosshair_centres", lambda t: [])
    # Three across and two down, two lines each.
    assert with_marks - lines(chart_pdf(p)) == 12
