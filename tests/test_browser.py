"""The editor and stitch mode in a real browser (Chromium, through Playwright).

The JavaScript has no build step and no test runner of its own, so these tests load the
pages from a running copy of the app and call into them: the pure helpers the editor puts
on `window.CrossStitchedEditor`, then painting, undo and autosave, then stitch mode.

They need a Chromium that Playwright can start: `uv run playwright install chromium`, or
point CROSSSTITCHED_CHROMIUM at one. Without a browser they are skipped, except in CI,
where a missing browser is a failure.
"""

import json
import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx2 as httpx
import pytest

sync_api = pytest.importorskip("playwright.sync_api")

ROOT = Path(__file__).resolve().parents[1]
ALL_TYPES = (ROOT / "tests" / "fixtures" / "stitch" / "all_types.stitch.json").read_bytes()
# all_types is 4 × 3: full = [0, 0, 1, -1, 2, -1, -1, 1, 0, 1, 2, -1], with one half stitch,
# two quarters, a three-quarter, a backstitch line four squares long and a French knot.
WIDTH = 4
TOTAL = 17


@pytest.fixture(scope="module")
def server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """The app on a free port, with its own empty database."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "CROSSSTITCHED_DB": str(tmp_path_factory.mktemp("browser") / "test.db")}
    command = [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port)]
    process = subprocess.Popen(command, cwd=ROOT, env=env, stdout=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                httpx.get(url, timeout=1)
                break
            except httpx.HTTPError:
                time.sleep(0.1)
        else:
            pytest.fail("the app did not start")
        yield url
    finally:
        process.terminate()
        process.wait(timeout=10)


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    with sync_api.sync_playwright() as p:
        try:
            chromium = p.chromium.launch(
                executable_path=os.environ.get("CROSSSTITCHED_CHROMIUM") or None
            )
        except sync_api.Error as e:
            if os.environ.get("CI"):
                raise
            pytest.skip(f"no Chromium for Playwright to start: {e.message.splitlines()[0]}")
        yield chromium
        chromium.close()


@pytest.fixture
def pattern_url(server: str) -> str:
    """A fresh copy of the all_types pattern; returns its API address."""
    r = httpx.post(f"{server}/api/patterns/import", files={"file": ("a.stitch.json", ALL_TYPES)})
    assert r.status_code in (200, 201), r.text
    return f"{server}/api/patterns/{r.json()['id']}"


@pytest.fixture
def editor_url(server: str) -> str:
    """The same pattern on a 6 × 5 canvas: the editor's smallest grid is 5 × 5."""
    doc = json.loads(ALL_TYPES)
    rows = [doc["stitches"]["full"][y * WIDTH : (y + 1) * WIDTH] for y in range(3)]
    doc["stitches"]["full"] = [
        v for y in range(5) for v in (rows[y] if y < 3 else [-1] * 4) + [-1, -1]
    ]
    doc["grid"] = {**doc["grid"], "width": 6, "height": 5}
    file = ("a.stitch.json", json.dumps(doc).encode())
    r = httpx.post(f"{server}/api/patterns/import", files={"file": file})
    assert r.status_code in (200, 201), r.text
    return f"{server}/api/patterns/{r.json()['id']}"


@pytest.fixture
def page(browser: Any) -> Iterator[Any]:
    context = browser.new_context(viewport={"width": 1280, "height": 800})
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    yield page
    context.close()
    assert not errors, f"the page threw: {errors}"


def stored(pattern_url: str) -> dict[str, Any]:
    return httpx.get(pattern_url).json()


def open_editor(page: Any, pattern_url: str) -> None:
    page.goto(pattern_url.replace("/api/patterns/", "/patterns/") + "/edit")
    page.wait_for_function("window.crossStitchedEditor && window.crossStitchedEditor.cells")


def open_stitch_mode(page: Any, pattern_url: str) -> None:
    page.goto(pattern_url.replace("/api/patterns/", "/patterns/") + "/stitch")
    page.wait_for_selector(".stitch.is-ready")


def click_cell(page: Any, name: str, x: float, y: float) -> None:
    """Click the middle of a square (or any point, in squares) on a page's chart."""
    at = page.evaluate(
        """([name, x, y]) => {
            const view = window[name];
            const box = view.canvas.getBoundingClientRect();
            const cell = view.cellCss();
            return [box.left + view.ox + x * cell, box.top + view.oy + y * cell];
        }""",
        [name, x, y],
    )
    page.mouse.click(at[0], at[1])


# The editor's pure helpers


def helper(page: Any, expression: str) -> Any:
    return page.evaluate(
        f"(() => {{ const E = window.CrossStitchedEditor; return {expression}; }})()"
    )


def test_editor_helpers(page: Any, pattern_url: str) -> None:
    open_editor(page, pattern_url)
    # A line leaves no gaps, whichever way it is drawn.
    assert helper(page, "E.lineCells(0, 0, 3, 3)") == [[0, 0], [1, 1], [2, 2], [3, 3]]
    assert helper(page, "E.lineCells(3, 0, 0, 1)") == [[3, 0], [2, 0], [1, 1], [0, 1]]
    # A brush is clipped at the edge of the grid.
    assert helper(page, "E.brushCells(0, 0, 3, 10, 10)") == [0, 1, 10, 11]
    assert len(helper(page, "E.brushCells(5, 5, 3, 10, 10)")) == 9
    # Fill stops at other colours and does not leak round the end of a row.
    cells = "Int16Array.from([0, 0, 1,  1, 0, 1,  0, 1, 1])"
    assert sorted(helper(page, f"E.floodRegion({cells}, 3, 3, 0)")) == [0, 1, 4]
    assert sorted(helper(page, f"E.floodRegion({cells}, 3, 3, 2)")) == [2, 5, 7, 8]
    assert helper(page, f"E.floodRegion({cells}, 3, 3, 6)") == [6]
    # Shapes: a 4 × 3 rectangle has 10 squares in its outline and 12 filled.
    assert len(helper(page, "E.shapeCells('rect', 0, 0, 3, 2, false)")) == 10
    assert len(helper(page, "E.shapeCells('rect', 3, 2, 0, 0, true)")) == 12
    assert helper(page, "E.shapeCells('ellipse', 0, 0, 0, 0, true)") == [[0, 0]]
    # Holding Shift: lines snap to 45 degrees, boxes to squares.
    assert helper(page, "E.constrainEnd('line', 0, 0, 9, 1)") == [9, 0]
    assert helper(page, "E.constrainEnd('line', 0, 0, 5, 4)") == [5, 5]
    assert helper(page, "E.constrainEnd('rect', 2, 2, 6, 3)") == [6, 6]
    # Flipping a part stitch moves it and turns its leg and corner over.
    flipped = helper(
        page, "E.flipStitch('threeQuarter', {x: 0, y: 1, t: 2, dir: '/', corner: 'tl'}, true, 4, 3)"
    )
    assert flipped == {"x": 3, "y": 1, "t": 2, "dir": "\\", "corner": "tr"}
    assert helper(page, "E.flipStitch('knot', {x: 0.5, y: 1, t: 0}, false, 4, 3)") == {
        "x": 0.5,
        "y": 2,
        "t": 0,
    }
    turned = helper(page, "E.rotateStitch('back', {t: 0, points: [[0, 0], [4, 0]]}, true, 4, 3)")
    assert turned["points"] == [[3, 0], [3, 4]]


def test_editor_colour_helpers_match_the_python_ones(page: Any, pattern_url: str) -> None:
    open_editor(page, pattern_url)
    assert helper(page, "[E.inkFor('#FFFFFF'), E.inkFor('#000000'), E.inkFor('#8C3C14')]") == [
        "#000000",
        "#FFFFFF",
        "#FFFFFF",
    ]
    # CIEDE2000 against the published test pair (Sharma et al., pair 1: 2.0425).
    delta = helper(page, "E.deltaE2000([50, 2.6772, -79.7751], [50, 0, -82.7485])")
    assert delta == pytest.approx(2.0425, abs=1e-4)
    assert helper(page, "E.deltaE2000(E.hexToLab('#3A6EA5'), E.hexToLab('#3A6EA5'))") == 0
    lab = helper(page, "E.hexToLab('#FFFFFF')")
    assert lab == pytest.approx([100, 0, 0], abs=0.01)


# The editor itself


def editor_cell(page: Any, i: int) -> int:
    return page.evaluate("i => window.crossStitchedEditor.cells[i]", i)


def test_editor_paints_undoes_and_saves_by_itself(page: Any, editor_url: str) -> None:
    open_editor(page, editor_url)
    empty = 4 * 6 + 5  # the bottom right square
    assert editor_cell(page, empty) == -1
    colour = page.evaluate("window.crossStitchedEditor.colour")
    assert colour >= 0

    click_cell(page, "crossStitchedEditor", 5.5, 4.5)
    assert editor_cell(page, empty) == colour

    page.keyboard.press("Control+z")
    assert editor_cell(page, empty) == -1
    page.keyboard.press("Control+Shift+z")
    assert editor_cell(page, empty) == colour

    # Nothing is clicked to save: the editor does it a moment after the change.
    page.wait_for_function(
        "window.crossStitchedEditor.edits === window.crossStitchedEditor.savedEdits",
        timeout=10_000,
    )
    saved = stored(editor_url)
    assert saved["stitches"]["full"][empty] == colour
    # and the other stitch types came through the save untouched
    before = json.loads(ALL_TYPES)["stitches"]
    for kind in ("half", "quarter", "threeQuarter", "back", "knot"):
        assert saved["stitches"][kind] == before[kind]


def test_editor_cannot_paint_outside_the_grid(page: Any, editor_url: str) -> None:
    open_editor(page, editor_url)
    before = page.evaluate("Array.from(window.crossStitchedEditor.cells)")
    click_cell(page, "crossStitchedEditor", -0.5, 0.5)
    click_cell(page, "crossStitchedEditor", 6.5, 1.5)
    assert page.evaluate("Array.from(window.crossStitchedEditor.cells)") == before
    assert page.evaluate("window.crossStitchedEditor.edits") == 0


# Stitch mode


def wait_saved(page: Any) -> None:
    page.wait_for_function(
        "!window.crossStitchedStitch.pending() && !window.crossStitchedStitch.saving",
        timeout=10_000,
    )


def test_stitch_mode_helpers(page: Any, pattern_url: str) -> None:
    open_stitch_mode(page, pattern_url)
    stitch = "window.CrossStitchedStitch"
    assert page.evaluate(f"{stitch}.backStitches([[0, 0], [2, 0], [3.5, 1.5]])") == 4
    assert page.evaluate(f"{stitch}.backStitches([[0, 0], [0.5, 0.5]])") == 1
    assert page.evaluate(f"{stitch}.lineCells(0, 0, 2, 1)") == [[0, 0], [1, 0], [2, 1]]
    assert page.evaluate(f"{stitch}.segmentDistance(1, 1, 0, 0, 2, 0)") == 1
    assert page.evaluate(f"{stitch}.localDay(new Date(2026, 0, 5, 23, 59))") == "2026-01-05"


def test_stitch_mode_marks_stitches_and_saves_them(page: Any, pattern_url: str) -> None:
    open_stitch_mode(page, pattern_url)
    assert f"0 of {TOTAL} stitches" in page.inner_text("[data-progress-text]")

    click_cell(page, "crossStitchedStitch", 0.5, 2.5)  # cell 8: a full stitch
    click_cell(page, "crossStitchedStitch", 1.5, 2.5)  # cell 9
    assert f"2 of {TOTAL} stitches" in page.inner_text("[data-progress-text]")
    wait_saved(page)
    progress = stored(pattern_url)["progress"]
    assert progress["full"] == [8, 9]
    assert [e["stitches"] for e in progress["log"]] == [2]

    # A second tap takes the mark back, and Undo puts it on again.
    click_cell(page, "crossStitchedStitch", 1.5, 2.5)
    wait_saved(page)
    assert stored(pattern_url)["progress"]["full"] == [8]
    page.click('[data-action="undo"]')
    wait_saved(page)
    assert stored(pattern_url)["progress"]["full"] == [8, 9]

    # The page comes back as it was left.
    page.reload()
    page.wait_for_selector(".stitch.is-ready")
    assert f"2 of {TOTAL} stitches" in page.inner_text("[data-progress-text]")


def test_stitch_mode_marks_knots_and_backstitch(page: Any, pattern_url: str) -> None:
    before = stored(pattern_url)
    knot = before["stitches"]["knot"][0]
    open_stitch_mode(page, pattern_url)
    click_cell(page, "crossStitchedStitch", knot["x"], knot["y"])
    click_cell(page, "crossStitchedStitch", 1, 0.05)  # on the backstitch line along the top
    wait_saved(page)
    after = stored(pattern_url)
    assert after["stitches"]["knot"][0]["done"] is True
    assert after["stitches"]["back"][0]["done"] is True
    assert after["progress"]["log"][0]["stitches"] == 5  # the knot and four squares of line
    # nothing else about the stitches has changed
    for kind in ("knot", "back"):
        after["stitches"][kind][0].pop("done")
    assert after["stitches"] == before["stitches"]


def test_stitch_mode_lights_one_thread_and_only_marks_that_thread(
    page: Any, pattern_url: str
) -> None:
    open_stitch_mode(page, pattern_url)
    page.click('[data-thread="1"]')  # the second thread: cells 2, 7 and 9
    click_cell(page, "crossStitchedStitch", 0.5, 2.5)  # cell 8 is the first thread
    click_cell(page, "crossStitchedStitch", 1.5, 2.5)  # cell 9 is the second
    wait_saved(page)
    assert stored(pattern_url)["progress"]["full"] == [9]
    page.click('[data-action="all"]')
    click_cell(page, "crossStitchedStitch", 0.5, 2.5)
    wait_saved(page)
    assert stored(pattern_url)["progress"]["full"] == [8, 9]


def test_stitch_mode_bookmark(page: Any, pattern_url: str) -> None:
    open_stitch_mode(page, pattern_url)
    page.click('[data-action="park"]')
    click_cell(page, "crossStitchedStitch", 2.5, 1.5)
    wait_saved(page)
    assert stored(pattern_url)["progress"] == {"full": [], "parked": [2, 1]}
    assert page.is_visible('[data-action="goto"]')
    page.click('[data-action="unpark"]')
    wait_saved(page)
    assert "progress" not in stored(pattern_url)


def test_stitch_mode_reloads_when_the_pattern_changed_elsewhere(
    page: Any, pattern_url: str
) -> None:
    open_stitch_mode(page, pattern_url)
    # Someone edits the pattern in another tab: the stitch page's copy is now out of date.
    doc = stored(pattern_url)
    r = httpx.patch(pattern_url, json={"name": "Renamed"})
    assert r.status_code == 200 and r.json()["modified"] != doc["modified"]
    time.sleep(1.1)  # `modified` is to the second
    httpx.patch(pattern_url, json={"name": "Renamed again"})
    click_cell(page, "crossStitchedStitch", 0.5, 2.5)
    page.wait_for_selector("[data-message]:not([hidden])", timeout=10_000)
    assert "changed somewhere else" in page.inner_text("[data-message]")
    assert "progress" not in stored(pattern_url)
    # After the reload the same tap saves.
    click_cell(page, "crossStitchedStitch", 0.5, 2.5)
    wait_saved(page)
    assert stored(pattern_url)["progress"]["full"] == [8]


def test_stitched_picture_zooms_in_and_fetches_the_detail(page: Any, pattern_url: str) -> None:
    page.goto(pattern_url.replace("/api/patterns/", "/patterns/"))
    assert page.evaluate(
        """() => {
            const { zoomAbout, keepInside } = window.CrossStitchedStage;
            const box = { width: 400, height: 300 };
            const view = zoomAbout({ zoom: 1, x: 0, y: 0, most: 8 }, box, 2, 100, 60);
            const far = keepInside({ zoom: 2, x: -900, y: 50, most: 8 }, box);
            // The point under the pointer stays put; the picture never leaves its box.
            return [view.zoom, view.x, view.y, far.x, far.y, zoomAbout(view, box, 99, 0, 0).zoom];
        }"""
    ) == [2, -100, -60, -400, 0, 8]

    # Each view shows its own picture and hides the others.
    shown = """() => [".frame-preview", ".frame-realistic"].map(
        (name) => getComputedStyle(document.querySelector(name)).opacity)"""
    assert page.evaluate(shown) == ["1", "0"]
    page.click('[data-view-button="realistic"]')
    page.wait_for_function(f"({shown})().join() === '0,1'")
    cloth = page.locator("[data-zoom]")
    picture = cloth.locator("img")
    page.wait_for_function("document.querySelector('[data-zoom] img').naturalWidth > 0")
    assert "detail" not in picture.get_attribute("src")
    assert page.locator("[data-zoom-out]").is_disabled()

    cloth.click(position={"x": 30, "y": 30})
    assert cloth.get_attribute("data-zoom-level") == "2"
    page.wait_for_function("document.querySelector('[data-zoom] img').src.includes('detail=true')")
    page.keyboard.press("0")
    assert cloth.get_attribute("data-zoom-level") == "1"
    page.click("[data-zoom-in]")
    page.click("[data-zoom-fit]")
    assert cloth.get_attribute("data-zoom-level") == "1"


def test_the_pattern_page_fits_the_window(page: Any, pattern_url: str) -> None:
    page.goto(pattern_url.replace("/api/patterns/", "/patterns/"))
    page.wait_for_selector(".workbench .stage[data-ready]")
    # Like the editor: only the side panels scroll, never the page.
    fits = "() => document.documentElement.scrollHeight <= window.innerHeight"
    assert page.evaluate(fits)
    key = page.locator(".workbench-result .key-list .swatch-card")
    assert key.count() == len(stored(pattern_url)["palette"])

    # The Download menu closes on a click elsewhere, and on Escape.
    menu = page.locator("details[data-page-menu]")
    menu.locator("summary").click()
    assert menu.locator("a").first.is_visible()
    page.click("h1")
    assert menu.get_attribute("open") is None
    menu.locator("summary").click()
    page.keyboard.press("Escape")
    assert menu.get_attribute("open") is None
