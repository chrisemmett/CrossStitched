"""Edge cases from the spec's quality bar (epic #14)."""

import json

import numpy as np
from fastapi.testclient import TestClient

from app.core.colour import hexes_to_lab, nearest
from app.export.pdf import chart_pdf, key_entries
from app.export.stitch_json import encode_image, write_stitch_json
from tests.test_convert_pages import import_threads
from tests.test_editor import current
from tests.test_pdf import all_text, make_pattern


def test_identical_colours_match_the_first_thread_every_time() -> None:
    lab = hexes_to_lab(["#FFFFFF", "#FFFFFF", "#000000"])
    colours = hexes_to_lab(["#FEFEFE", "#010101", "#FFFFFF"])
    assert nearest(colours, lab).tolist() == [0, 2, 0]


def test_near_identical_threads_are_both_usable_and_both_in_the_key(client: TestClient) -> None:
    # blanc and 3865 made identical: conversion can only pick one, but both stay usable.
    import_threads(client, "dmc,quantity\n310,1\nblanc,1\n3865,1\n")
    blanc = client.get("/api/shades").json()
    blanc_hex = next(s["hex"] for s in blanc if s["dmc"] == "blanc")
    assert client.put("/api/shades/3865", json={"hex": blanc_hex}).status_code == 200

    r = client.post(
        "/new/blank",
        data={"width": "10", "height": "10", "threads": "310, blanc, 3865"},
        follow_redirects=False,
    )
    pattern_id = int(r.headers["location"].split("/")[2])
    editor = client.get(f"/patterns/{pattern_id}/edit").text
    addable = json.loads(editor.split("data-editor-data>")[1].split("</script>")[0])
    assert {"blanc", "3865"} <= {t["dmc"] for t in addable["addable"]}

    doc = current(client, pattern_id)
    full = [i % 3 for i in range(100)]
    r = client.patch(f"/api/patterns/{pattern_id}", json={"full": full})
    assert r.status_code == 200, r.text
    page = client.get(f"/patterns/{pattern_id}").text
    assert "</span>blanc</span>" in page and "</span>3865</span>" in page
    symbols = [t["symbol"] for t in doc["palette"]]
    assert len(set(symbols)) == 3


def test_identical_hex_threads_get_separate_key_rows_and_symbols() -> None:
    p = make_pattern(20, 10, 2)
    p.palette[1].hex = p.palette[0].hex
    entries = key_entries(p, 1600)
    assert [e.dmc for e in entries] == ["300", "301"]
    assert entries[0].symbol != entries[1].symbol
    assert all(e.stitches for e in entries)
    text = all_text(chart_pdf(p))
    assert b"300" in text and b"301" in text


def test_imported_file_flags_threads_not_in_the_inventory(client: TestClient) -> None:
    import_threads(client, "dmc,quantity\n310,1\n")
    p = make_pattern(10, 10, 2)
    p.palette[0].dmc, p.palette[1].dmc = "310", "321"
    p.source.thumbnail = encode_image(np.full((4, 4, 4), 200, dtype=np.uint8), 400)

    r = client.post(
        "/patterns/import",
        files={"file": ("x.stitch.json", write_stitch_json(p).encode(), "application/json")},
        follow_redirects=False,
    )
    assert r.status_code == 303, r.text
    pattern_id = int(r.headers["location"].split("/")[2])
    page = client.get(f"/patterns/{pattern_id}").text
    assert page.count("Not in your inventory") == 1
    editor = client.get(f"/patterns/{pattern_id}/edit").text
    owned = json.loads(editor.split("data-editor-data>")[1].split("</script>")[0])
    assert owned["owned"] == ["310"]
