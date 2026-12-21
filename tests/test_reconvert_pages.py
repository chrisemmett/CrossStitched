"""Re-converting a saved pattern from the editor (epic #7's last item)."""

from fastapi.testclient import TestClient

from tests.test_editor import current
from tests.test_saving import convert, import_threads


def with_extras(client: TestClient, pattern_id: int) -> dict:
    """Add a half stitch, a backstitch and a knot, and hand-edit a full stitch."""
    doc = current(client, pattern_id)
    w = doc["grid"]["width"]
    doc["stitches"]["full"][0] = -1  # hand edit: erased
    doc["stitches"]["full"][w + 1] = -1  # the half stitch's cell
    doc["stitches"]["half"] = [{"x": 1, "y": 1, "t": 0, "dir": "/"}]
    doc["stitches"]["back"] = [{"t": 0, "points": [[0, 0], [3, 3]]}]
    doc["stitches"]["knot"] = [{"x": 2, "y": 2, "t": 0, "wraps": 2}]
    r = client.put(f"/api/patterns/{pattern_id}", json=doc)
    assert r.status_code == 200, r.text
    return current(client, pattern_id)


def test_editor_links_to_reconvert(client: TestClient) -> None:
    import_threads(client)
    pid = convert(client)
    assert f'href="/patterns/{pid}/reconvert"' in client.get(f"/patterns/{pid}/edit").text


def test_page_warns_and_lists_what_is_kept(client: TestClient) -> None:
    import_threads(client)
    pid = convert(client, keep_photo=False)
    with_extras(client, pid)
    html = client.get(f"/patterns/{pid}/reconvert").text
    assert "replaces every full stitch" in html
    assert "1 partial stitch" in html and "1 backstitch line" in html and "1 French knot" in html
    assert "small picture saved with the pattern" in html
    assert client.get("/patterns/999/reconvert").status_code == 404


def test_preview_shows_changes_without_saving(client: TestClient) -> None:
    import_threads(client)
    pid = convert(client)
    before = with_extras(client, pid)
    r = client.post(f"/patterns/{pid}/reconvert/preview", data={"colours": "2", "tidy": "0"})
    assert r.status_code == 200
    assert "Stitches that change" in r.text and "after re-converting" in r.text
    assert 'id="preview-image"' in r.text and 'hx-swap-oob="true"' in r.text
    assert current(client, pid) == before
    bad = client.post(f"/patterns/{pid}/reconvert/preview", data={"colours": "99"})
    assert "notice-error" in bad.text


def test_apply_replaces_full_and_keeps_the_rest(client: TestClient) -> None:
    import_threads(client)
    pid = convert(client)
    before = with_extras(client, pid)
    r = client.post(
        f"/patterns/{pid}/reconvert", data={"colours": "3", "tidy": "1"}, follow_redirects=False
    )
    assert r.status_code == 303 and r.headers["location"] == f"/patterns/{pid}/edit"
    after = current(client, pid)
    assert after["grid"] == before["grid"]
    full = after["stitches"]["full"]
    w = after["grid"]["width"]
    assert full[0] != -1  # the hand edit is gone
    assert full[w + 1] == -1  # the half stitch's cell stays empty
    assert after["settings"]["tidy"] == 1
    for kind in ("half", "back", "knot"):
        assert len(after["stitches"][kind]) == 1
    # The stitches still point at the same thread.
    old_dmc = before["palette"][0]["dmc"]
    assert after["palette"][after["stitches"]["back"][0]["t"]]["dmc"] == old_dmc
    assert after["created"] == before["created"]
    assert after["source"] == before["source"]


def test_apply_without_the_photo_uses_the_thumbnail(client: TestClient) -> None:
    import_threads(client)
    pid = convert(client, width=60, keep_photo=False)
    before = current(client, pid)
    r = client.post(f"/api/patterns/{pid}/reconvert", json={"colours": 2})
    assert r.status_code == 200, r.text
    after = current(client, pid)
    assert after["grid"] == before["grid"]
    assert len(after["palette"]) <= 2
    assert after["modified"] == r.json()["modified"]


def test_api_errors(client: TestClient) -> None:
    import_threads(client)
    pid = convert(client)
    assert client.post("/api/patterns/999/reconvert", json={}).status_code == 404
    assert client.post(f"/api/patterns/{pid}/reconvert", json={"colours": 1}).status_code == 422
