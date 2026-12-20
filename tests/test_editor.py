"""The editor's page and the pattern API it uses."""

import json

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
    assert html.count("data-thread=") == len(current(client, pattern_id)["palette"])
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
