"""The editor's page and the pattern API it uses."""

import json
import re

import pytest
from fastapi.testclient import TestClient

from app.export.stitch_json import read_stitch_json
from app.pages.patterns import ink_for
from tests.test_convert_pages import import_threads, photo, upload


@pytest.fixture
def pattern_id(client: TestClient) -> int:
    import_threads(client)
    upload_id = upload(client, photo(200, 120))
    r = client.post(
        f"/convert/{upload_id}", data={"width": "20", "colours": "3"}, follow_redirects=False
    )
    return int(r.headers["location"].rsplit("/", 1)[1])


def current(client: TestClient, pattern_id: int) -> dict:
    r = client.get(f"/api/patterns/{pattern_id}")
    assert r.status_code == 200
    return r.json()


def test_editor_page_has_tools_threads_and_script(client: TestClient, pattern_id: int) -> None:
    r = client.get(f"/patterns/{pattern_id}/edit")
    assert r.status_code == 200
    html = r.text
    assert f'data-pattern-url="/api/patterns/{pattern_id}"' in html
    assert "/static/editor.js" in html
    for tool in ("paint", "erase", "fill", "picker"):
        assert f'data-tool="{tool}"' in html
    for n in (1, 2, 3):
        assert f'data-brush="{n}"' in html
    # editor.js builds one row per thread from this template.
    assert "data-thread-template" in html and "data-thread-list" in html
    assert 'data-control="add-thread"' in html
    assert 'hx-boost="true"' not in html  # the editor's listeners must not outlive a boosted swap


def test_pattern_page_links_to_the_editor(client: TestClient, pattern_id: int) -> None:
    assert f'href="/patterns/{pattern_id}/edit"' in client.get(f"/patterns/{pattern_id}").text


def test_get_returns_the_stored_file(client: TestClient, pattern_id: int) -> None:
    r = client.get(f"/api/patterns/{pattern_id}")
    assert r.headers["content-type"] == "application/json"
    assert r.text == client.get(f"/patterns/{pattern_id}/download").text
    assert client.get("/api/patterns/999").status_code == 404


def test_patch_saves_stitches_and_view(client: TestClient, pattern_id: int) -> None:
    doc = current(client, pattern_id)
    full = doc["stitches"]["full"]
    full[0] = -1
    full[1] = len(doc["palette"]) - 1
    view = {"zoom": 2.5, "symbols": True, "scroll": [3.25, 4]}
    r = client.patch(f"/api/patterns/{pattern_id}", json={"full": full, "view": view})
    assert r.status_code == 200, r.text
    saved = current(client, pattern_id)
    assert saved["stitches"]["full"] == full
    assert saved["view"] == {"zoom": 2.5, "symbols": True, "scroll": [3.25, 4.0]}
    assert saved["modified"] == r.json()["modified"]
    # Everything else is untouched.
    for key in ("name", "created", "palette", "fabric", "settings", "source", "grid"):
        assert saved[key] == doc[key]


def test_patch_view_only_keeps_stitches(client: TestClient, pattern_id: int) -> None:
    doc = current(client, pattern_id)
    r = client.patch(
        f"/api/patterns/{pattern_id}",
        json={"view": {"zoom": 1, "symbols": False, "scroll": [0, 0]}},
    )
    assert r.status_code == 200
    assert current(client, pattern_id)["stitches"]["full"] == doc["stitches"]["full"]


def test_patch_keeps_unknown_fields(client: TestClient, pattern_id: int) -> None:
    from app import db

    doc = current(client, pattern_id)
    doc["myNotes"] = {"thread": "from the market"}
    doc["view"] = {"zoom": 1, "symbols": False, "scroll": [0, 0], "theme": "dark"}
    conn = db.connect()
    db.update_pattern(conn, pattern_id, doc["name"], doc["modified"], json.dumps(doc))
    conn.close()
    client.patch(
        f"/api/patterns/{pattern_id}",
        json={"view": {"zoom": 3, "symbols": True, "scroll": [1, 1]}},
    )
    saved = current(client, pattern_id)
    assert saved["myNotes"] == {"thread": "from the market"}
    assert saved["view"]["theme"] == "dark"
    assert saved["view"]["zoom"] == 3


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (lambda full, n: full.__setitem__(0, n), "stitches.full[0]"),  # outside the palette
        (lambda full, n: full.pop(), "stitches.full"),  # wrong length
    ],
    ids=["outside-palette", "wrong-length"],
)
def test_patch_refuses_a_broken_grid(
    client: TestClient, pattern_id: int, change, expected: str
) -> None:
    doc = current(client, pattern_id)
    full = list(doc["stitches"]["full"])
    change(full, len(doc["palette"]))
    r = client.patch(f"/api/patterns/{pattern_id}", json={"full": full})
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert detail["message"].startswith("Those changes would break the pattern")
    assert detail["issues"][0]["path"] == expected
    assert current(client, pattern_id) == doc  # nothing saved


def test_patch_refuses_impossible_values(client: TestClient, pattern_id: int) -> None:
    doc = current(client, pattern_id)
    full = doc["stitches"]["full"]
    full[0] = -2
    assert client.patch(f"/api/patterns/{pattern_id}", json={"full": full}).status_code == 422
    bad_zoom = {"zoom": 20, "symbols": True, "scroll": [0, 0]}
    assert client.patch(f"/api/patterns/{pattern_id}", json={"view": bad_zoom}).status_code == 422
    assert client.patch("/api/patterns/999", json={}).status_code == 404


def test_saved_file_still_reads(client: TestClient, pattern_id: int) -> None:
    doc = current(client, pattern_id)
    full = [-1] * len(doc["stitches"]["full"])
    client.patch(f"/api/patterns/{pattern_id}", json={"full": full})
    pattern = read_stitch_json(client.get(f"/api/patterns/{pattern_id}").content)
    assert (pattern.full == -1).all()
    # The pattern page copes with an empty pattern.
    assert client.get(f"/patterns/{pattern_id}").status_code == 200


@pytest.mark.parametrize(
    ("hex_colour", "ink"),
    [
        ("#FFFFFF", "#000000"),
        ("#000000", "#FFFFFF"),
        ("#F7C95C", "#000000"),
        ("#3A2A24", "#FFFFFF"),
    ],
)
def test_ink_for(hex_colour: str, ink: str) -> None:
    assert ink_for(hex_colour) == ink


# Palette changes (epic 9)


def store(pattern_id: int, doc: dict) -> None:
    from app import db

    conn = db.connect()
    db.update_pattern(conn, pattern_id, doc["name"], doc["modified"], json.dumps(doc))
    conn.close()


def threads_of(doc: dict) -> list[dict]:
    return [{"dmc": t["dmc"], "symbol": t["symbol"]} for t in doc["palette"]]


def test_editor_page_offers_the_inventory(client: TestClient, pattern_id: int) -> None:
    html = client.get(f"/patterns/{pattern_id}/edit").text
    data = json.loads(html.split("data-editor-data>")[1].split("</script>")[0])
    assert sorted(data["owned"]) == ["310", "321", "820", "blanc"]
    assert {t["dmc"] for t in data["addable"]} == {"310", "321", "820", "blanc"}
    assert data["maxThreads"] == 60
    assert len(data["symbols"]) == 60


def test_editor_page_offers_every_shade_with_no_inventory(client: TestClient) -> None:
    upload_id = upload(client)
    client.post(f"/convert/{upload_id}", data={"width": "20", "colours": "2"})
    html = client.get("/patterns/1/edit").text
    data = json.loads(html.split("data-editor-data>")[1].split("</script>")[0])
    assert data["owned"] is None
    assert len(data["addable"]) == 454


def test_patch_adds_a_thread_with_the_user_colour(client: TestClient, pattern_id: int) -> None:
    client.put("/api/shades/310", json={"hex": "#101820"})
    doc = current(client, pattern_id)
    palette = [*threads_of(doc), {"dmc": "310", "symbol": "✿"}]
    full = list(doc["stitches"]["full"])
    full[0] = len(palette) - 1
    r = client.patch(f"/api/patterns/{pattern_id}", json={"palette": palette, "full": full})
    assert r.status_code == 200, r.text
    saved = current(client, pattern_id)
    assert saved["palette"][-1] == {"dmc": "310", "name": "Black", "hex": "#101820", "symbol": "✿"}
    assert saved["stitches"]["full"][0] == len(palette) - 1


def test_patch_removes_and_reorders_keeping_stored_threads(
    client: TestClient, pattern_id: int
) -> None:
    doc = current(client, pattern_id)
    assert len(doc["palette"]) == 3
    doc["palette"][2]["extra"] = "kept"  # an unknown field on a thread
    # A backstitch and a knot on threads 2 and 0, which must follow their threads.
    doc["stitches"]["back"] = [{"t": 2, "points": [[0, 0], [1, 1]]}]
    doc["stitches"]["knot"] = [{"x": 1, "y": 1, "t": 0, "wraps": 2}]
    store(pattern_id, doc)
    # Drop thread 1 (repaint its cells with thread 0) and swap the other two round.
    old_full = doc["stitches"]["full"]
    new_index = {0: 1, 1: 1, 2: 0, -1: -1}
    full = [new_index[v] for v in old_full]
    palette = [threads_of(doc)[2], threads_of(doc)[0]]
    r = client.patch(f"/api/patterns/{pattern_id}", json={"palette": palette, "full": full})
    assert r.status_code == 200, r.text
    saved = current(client, pattern_id)
    assert [t["dmc"] for t in saved["palette"]] == [
        doc["palette"][2]["dmc"],
        doc["palette"][0]["dmc"],
    ]
    assert saved["palette"][0]["extra"] == "kept"
    assert saved["palette"][0]["name"] == doc["palette"][2]["name"]
    assert saved["stitches"]["back"][0]["t"] == 0
    assert saved["stitches"]["knot"][0]["t"] == 1


def test_patch_refuses_removing_a_thread_other_stitches_use(
    client: TestClient, pattern_id: int
) -> None:
    doc = current(client, pattern_id)
    doc["stitches"]["back"] = [{"t": 1, "points": [[0, 0], [1, 1]]}]
    store(pattern_id, doc)
    full = [0 if v == 1 else (1 if v == 2 else v) for v in doc["stitches"]["full"]]
    palette = [threads_of(doc)[0], threads_of(doc)[2]]
    r = client.patch(f"/api/patterns/{pattern_id}", json={"palette": palette, "full": full})
    assert r.status_code == 422
    issue = r.json()["detail"]["issues"][0]
    assert issue["path"] == "stitches.back[0].t"
    assert "still used by backstitch" in issue["message"]


@pytest.mark.parametrize(
    ("make", "path"),
    [
        (lambda pal: [*pal, {"dmc": "99999", "symbol": "✿"}], "palette[3].dmc"),
        (lambda pal: [*pal, {"dmc": "310", "symbol": pal[0]["symbol"]}], "palette[3].symbol"),
        (lambda pal: [*pal, dict(pal[0])], "palette[3].dmc"),
    ],
    ids=["unknown-dmc", "symbol-twice", "thread-twice"],
)
def test_patch_refuses_a_bad_palette(client: TestClient, pattern_id: int, make, path: str) -> None:
    doc = current(client, pattern_id)
    palette = make(threads_of(doc))
    r = client.patch(
        f"/api/patterns/{pattern_id}", json={"palette": palette, "full": doc["stitches"]["full"]}
    )
    assert r.status_code == 422
    assert r.json()["detail"]["issues"][0]["path"] == path
    assert current(client, pattern_id) == doc


def test_patch_palette_needs_the_stitches(client: TestClient, pattern_id: int) -> None:
    doc = current(client, pattern_id)
    r = client.patch(f"/api/patterns/{pattern_id}", json={"palette": threads_of(doc)})
    assert r.status_code == 422
    assert r.json()["detail"]["issues"][0]["path"] == "full"


def test_patch_refuses_more_than_60_threads(client: TestClient, pattern_id: int) -> None:
    doc = current(client, pattern_id)
    palette = [{"dmc": str(n), "symbol": "x"} for n in range(61)]
    r = client.patch(
        f"/api/patterns/{pattern_id}", json={"palette": palette, "full": doc["stitches"]["full"]}
    )
    assert r.status_code == 422


def test_editor_page_has_selection_tools(client: TestClient, pattern_id: int) -> None:
    html = client.get(f"/patterns/{pattern_id}/edit").text
    assert 'data-tool="select"' in html and 'aria-keyshortcuts="S"' in html
    assert "data-selection-bar" in html
    for control in ("copy", "cut", "delete", "paste", "flip-h", "flip-v", "place", "cancel"):
        assert f'data-control="sel-{control}"' in html
    assert 'data-control="paste-erases"' in html
    assert "data-message" in html


# Partial stitches, backstitch and knots (epic #13)


def test_editor_page_has_the_other_stitch_tools(client: TestClient, pattern_id: int) -> None:
    html = client.get(f"/patterns/{pattern_id}/edit").text
    for tool, key in (
        ("half", "H"),
        ("quarter", "Q"),
        ("three", "T"),
        ("back", "B"),
        ("knot", "K"),
    ):
        assert f'data-tool="{tool}"' in html and f'aria-keyshortcuts="{key}"' in html
    assert 'data-half-dir="/"' in html and 'data-control="wraps"' in html
    assert 'data-control="strands-override"' in html
    for kind in ("full", "partial", "back", "knot"):
        assert f'data-strands="{kind}"' in html


def test_patch_saves_partials_backstitch_knots_and_strands(
    client: TestClient, pattern_id: int
) -> None:
    doc = current(client, pattern_id)
    full = doc["stitches"]["full"]
    full[0] = full[1] = -1  # cells holding partial stitches have no full stitch
    stitches = {
        "half": [{"x": 0, "y": 0, "t": 0, "dir": "/"}],
        "quarter": [{"x": 1, "y": 0, "t": 1, "corner": "tl", "strands": 1}],
        "threeQuarter": [],
        "back": [{"t": 2, "points": [[0, 0], [3, 0], [3, 2.5]], "note": "kept"}],
        "knot": [{"x": 4.5, "y": 1, "t": 0, "wraps": 3}],
    }
    strands = {"full": 3, "partial": 2, "back": 2, "knot": 1}
    r = client.patch(
        f"/api/patterns/{pattern_id}",
        json={"full": full, "stitches": stitches, "strands": strands},
    )
    assert r.status_code == 200, r.text
    saved = current(client, pattern_id)
    for key, value in stitches.items():
        assert saved["stitches"][key] == value
    assert saved["strands"] == strands
    # A save of the full stitches alone leaves the other lists as they were.
    r = client.patch(f"/api/patterns/{pattern_id}", json={"full": full})
    assert r.status_code == 200
    assert current(client, pattern_id)["stitches"]["back"] == stitches["back"]


@pytest.mark.parametrize(
    ("stitches", "path"),
    [
        ({"half": [{"x": 1, "y": 1, "t": 0, "dir": "/"}]}, "stitches.half[0]"),
        ({"knot": [{"x": 0.25, "y": 0, "t": 0, "wraps": 2}]}, "stitches.knot[0].x"),
        ({"back": [{"t": 9, "points": [[0, 0], [1, 1]]}]}, "stitches.back[0].t"),
        (
            {"threeQuarter": [{"x": 0, "y": 0, "t": 0, "dir": "/", "corner": "tr"}]},
            "stitches.threeQuarter[0]",
        ),
    ],
    ids=["over-a-full-stitch", "off-the-half-grid", "unknown-thread", "corner-on-the-long-leg"],
)
def test_patch_refuses_broken_stitches(
    client: TestClient, pattern_id: int, stitches: dict, path: str
) -> None:
    doc = current(client, pattern_id)
    full = list(doc["stitches"]["full"])
    full[0] = -1
    full[1 * doc["grid"]["width"] + 1] = 0  # (1, 1) keeps a full stitch
    r = client.patch(f"/api/patterns/{pattern_id}", json={"full": full, "stitches": stitches})
    assert r.status_code == 422, r.text
    paths = [i["path"] for i in r.json()["detail"]["issues"]]
    assert any(p.startswith(path) for p in paths), paths
    assert current(client, pattern_id) == doc


def test_patch_refuses_bad_strands(client: TestClient, pattern_id: int) -> None:
    bad = {"full": 7, "partial": 2, "back": 1, "knot": 2}
    assert client.patch(f"/api/patterns/{pattern_id}", json={"strands": bad}).status_code == 422


def test_editor_toolbar_order_and_shared_buttons(client: TestClient, pattern_id: int) -> None:
    html = client.get(f"/patterns/{pattern_id}/edit").text
    assert re.findall(r'class="tool" data-tool="(\w+)"', html) == [
        "hand", "select", "wand", "picker", "paint", "stamp", "erase", "fill",
        "half", "back", "knot", "text", "shape", "done",
    ]  # fmt: skip
    menus = {
        name: re.findall(r'data-tool="(\w+)"', body)
        for name, body in re.findall(r'data-tool-menu="(\w+)"(.*?)</div>', html, re.S)
    }
    assert menus == {
        "select": ["select", "lasso"],
        "fill": ["fill", "blend"],
        "half": ["half", "quarter", "three"],
    }
    assert set(re.findall(r'data-tool-group="(\w+)"', html)) == set(menus)


def test_tool_options_sit_beside_the_pattern(client: TestClient, pattern_id: int) -> None:
    html = client.get(f"/patterns/{pattern_id}/edit").text
    main = html.split('<section class="editor-main"')[1].split("</section>")[0]
    assert "tool-options" not in main and "selection-bar" not in main
    side = html.split('<div class="editor-side">')[1]
    assert side.index("tool-options") < side.index("selection-bar") < side.index("editor-threads")


def test_editor_page_can_edit_backstitch(client: TestClient, pattern_id: int) -> None:
    html = client.get(f"/patterns/{pattern_id}/edit").text
    for mode in ("draw", "edit"):
        assert f'data-back-mode="{mode}"' in html
    for control in ("back-delete-line", "back-delete-point", "back-recolour"):
        assert f'data-control="{control}"' in html


def test_static_files_are_versioned(client: TestClient, pattern_id: int) -> None:
    html = client.get(f"/patterns/{pattern_id}/edit").text
    for name in ("styles.css", "editor.js", "stage.js"):
        url = re.search(rf'"([^"]*/static/{re.escape(name)}\?v=[0-9a-f]+)"', html)
        assert url and client.get(url[1]).status_code == 200


# Quality of life: shapes, wand, mirror, progress, tidy, canvas size, sorting and merging


def test_editor_page_has_the_newer_tools_and_controls(client: TestClient, pattern_id: int) -> None:
    html = client.get(f"/patterns/{pattern_id}/edit").text
    for tool, key in (("wand", "W"), ("shape", "U"), ("done", "D")):
        assert f'data-tool="{tool}"' in html and f'aria-keyshortcuts="{key}"' in html
    for shape in ("line", "rect", "ellipse"):
        assert f'data-shape="{shape}"' in html
    for control in (
        "shape-fill", "wand-everywhere", "mirror", "centre", "sort", "open-similar",
        "open-tidy", "open-canvas", "sel-rotate-cw", "sel-rotate-ccw",
    ):  # fmt: skip
        assert f'data-control="{control}"' in html
    for dialog in ("tidy", "canvas", "similar"):
        assert f'data-dialog="{dialog}"' in html
    assert 'data-stat="progress"' in html
    for tool, key in (("hand", "N"), ("stamp", "O"), ("text", "A"), ("lasso", "L"), ("blend", "J")):
        assert f'data-tool="{tool}"' in html and f'aria-keyshortcuts="{key}"' in html
    for control in (
        "lock", "stamp-source", "text-input", "text-size", "text-again", "blend-swap",
        "sel-invert", "sel-grow", "sel-shrink", "sel-outline",
    ):  # fmt: skip
        assert f'data-control="{control}"' in html
    for end in ("from", "to"):
        assert f'data-blend="{end}"' in html and f'data-blend-name="{end}"' in html
    data = json.loads(html.split("data-editor-data>")[1].split("</script>")[0])
    assert data["gridMin"] == 5 and data["gridMax"] == 1000 and data["fabricCount"] == 14
