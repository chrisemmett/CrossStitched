"""Starting a pattern from a blank canvas, with no photo."""

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.core.pattern import blank_pattern
from tests.test_convert_pages import import_threads
from tests.test_editor import current


def test_blank_pattern_has_no_stitches() -> None:
    p = blank_pattern(
        name="Sampler",
        width=12,
        height=8,
        threads=[("310", "Black", "#000000"), ("blanc", "White", "#FFFFFF")],
        thumbnail="data:image/png;base64,",
    )
    assert p.full.shape == (8, 12) and (p.full == -1).all()
    assert [t.dmc for t in p.palette] == ["310", "blanc"]
    assert len({t.symbol for t in p.palette}) == 2


@pytest.mark.parametrize(("width", "height"), [(4, 10), (10, 401)])
def test_blank_pattern_refuses_odd_sizes(width: int, height: int) -> None:
    with pytest.raises(ValueError, match="5 to 400"):
        blank_pattern(
            name="x", width=width, height=height, threads=[("310", "B", "#000000")], thumbnail=""
        )


def test_page_suggests_black_and_white(client: TestClient) -> None:
    html = client.get("/new/blank").text
    assert "Start from a blank canvas" in html
    assert 'value="310, blanc"' in html
    assert "Any DMC thread works" in html
    assert 'href="/new/blank"' in client.get("/").text
    assert 'href="/new/blank"' in client.get("/convert").text


def test_create_opens_the_editor_with_an_empty_grid(client: TestClient) -> None:
    form = {
        "name": "Sampler",
        "width": "30",
        "height": "20",
        "fabric_count": "16",
        "fabric_colour": "#dde6f0",
        "threads": "DMC 321, white 310 321",
    }
    r = client.post("/new/blank", data=form, follow_redirects=False)
    assert r.status_code == 303, r.text
    assert r.headers["location"].endswith("/edit")
    pattern_id = int(r.headers["location"].split("/")[2])
    doc = current(client, pattern_id)
    assert doc["name"] == "Sampler"
    assert doc["grid"] == {"width": 30, "height": 20}
    assert set(doc["stitches"]["full"]) == {-1}
    assert [t["dmc"] for t in doc["palette"]] == ["321", "blanc", "310"]
    assert doc["fabric"] == {"count": 16, "colour": "#DDE6F0"}
    assert doc["source"]["thumbnail"].startswith("data:image/")
    # No picture, so no re-convert.
    editor = client.get(f"/patterns/{pattern_id}/edit").text
    assert "/reconvert" not in editor
    assert 'data-control="compare"' not in editor
    assert "blank canvas" in client.get(f"/patterns/{pattern_id}/reconvert").text
    r = client.post(f"/patterns/{pattern_id}/reconvert/preview", data={"colours": "4", "tidy": "0"})
    assert "blank canvas" in r.text
    # It prints and downloads like any other pattern.
    assert client.get(f"/api/patterns/{pattern_id}/pdf").status_code == 200
    assert client.get(f"/patterns/{pattern_id}").status_code == 200


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"threads": "310, 99999"}, "Not DMC numbers: 99999"),
        ({"threads": " , "}, "Choose at least one thread"),
        ({"width": "3"}, "Width"),
        ({"fabric_colour": "teal"}, "Fabric colour"),
        ({"fabric_count": "15"}, "Fabric count"),
    ],
)
def test_create_explains_mistakes(client: TestClient, change: dict, message: str) -> None:
    form = {"width": "30", "height": "20", "threads": "310"} | change
    r = client.post("/new/blank", data=form)
    assert r.status_code == 422
    assert message in r.text
    assert 'value="' + form["threads"] + '"' in r.text  # what was typed stays


def test_only_owned_threads_once_an_inventory_is_imported(client: TestClient) -> None:
    import_threads(client)
    html = client.get("/new/blank").text
    assert "Only threads in your" in html
    r = client.post("/new/blank", data={"width": "10", "height": "10", "threads": "310, 3865"})
    assert r.status_code == 422 and "Not threads in your inventory: 3865" in r.text
    r = client.post(
        "/new/blank",
        data={"width": "10", "height": "10", "threads": "820 321"},
        follow_redirects=False,
    )
    assert r.status_code == 303


def test_api_creates_a_blank_pattern(client: TestClient) -> None:
    r = client.post("/api/patterns/blank", json={"width": 10, "height": 6, "threads": "310"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert np.array(body["pattern"]["stitches"]["full"]).tolist() == [-1] * 60
    bad = client.post("/api/patterns/blank", json={"width": 10, "height": 6, "threads": "nope"})
    assert bad.status_code == 422


def test_links_into_the_editor_load_the_whole_page(client: TestClient) -> None:
    # The editor's script only starts on a full page load, not an htmx swap.
    assert (
        'action="/new/blank" class="stack-form blank-form" hx-boost="false"'
        in client.get("/new/blank").text
    )
