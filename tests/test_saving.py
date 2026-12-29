"""Epic 10: the pattern list, rename, duplicate, delete, import and export, and the store."""

import io
import json
import sqlite3

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import db, store
from tests.test_convert_pages import import_threads, photo, upload
from tests.test_editor import current


def convert(
    client: TestClient, width: int = 20, colours: int = 3, *, keep_photo: bool = True
) -> int:
    upload_id = upload(client, photo(200, 120))
    data = {"width": str(width), "colours": str(colours)}
    if keep_photo:
        data["keep_photo"] = "on"
    r = client.post(f"/convert/{upload_id}", data=data, follow_redirects=False)
    assert r.status_code == 303, r.text
    return int(r.headers["location"].rsplit("/", 1)[1])


@pytest.fixture
def pattern_id(client: TestClient) -> int:
    import_threads(client)
    return convert(client)


def import_text(client: TestClient, text: str | bytes, name: str = "garden.stitch.json"):
    body = text.encode() if isinstance(text, str) else text
    return client.post("/api/patterns/import", files={"file": (name, body, "application/json")})


# Listing


def test_list_api_gives_summaries(client: TestClient, pattern_id: int) -> None:
    r = client.get("/api/patterns")
    assert r.status_code == 200
    [item] = r.json()
    assert item["id"] == pattern_id
    doc = current(client, pattern_id)
    assert item["name"] == doc["name"]
    assert item["width"] == 20 and item["height"] == doc["grid"]["height"]
    assert item["colours"] == len(doc["palette"])


def test_home_lists_patterns_with_actions(client: TestClient, pattern_id: int) -> None:
    html = client.get("/").text
    assert f'href="/patterns/{pattern_id}/edit"' in html
    assert f"/patterns/{pattern_id}/card.jpg?v=" in html
    assert "/thumbnail" not in html  # the stitched design, not the photo
    assert f'action="/patterns/{pattern_id}/rename"' in html
    assert f'action="/patterns/{pattern_id}/duplicate"' in html
    assert f'action="/patterns/{pattern_id}/delete"' in html
    assert "hx-confirm" in html
    assert 'action="/patterns/import"' in html
    assert "20 × " in html


def test_thumbnail_is_served_as_an_image(client: TestClient, pattern_id: int) -> None:
    r = client.get(f"/patterns/{pattern_id}/thumbnail")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("image/")
    Image.open(io.BytesIO(r.content)).verify()
    assert client.get("/patterns/999/thumbnail").status_code == 404


def test_card_picture_shows_the_stitched_design(client: TestClient, pattern_id: int) -> None:
    def card() -> Image.Image:
        r = client.get(f"/patterns/{pattern_id}/card.jpg")
        assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
        return Image.open(io.BytesIO(r.content)).convert("RGB")

    before = card()
    assert max(before.size) <= 800
    doc = current(client, pattern_id)
    # Unpick every stitch: the photo is unchanged, but the card is now bare fabric.
    doc["stitches"]["full"] = [-1] * len(doc["stitches"]["full"])
    r = client.put(f"/api/patterns/{pattern_id}", json=doc)
    assert r.status_code == 200, r.text
    after = card()
    assert after.size == before.size
    assert after.tobytes() != before.tobytes()
    assert client.get("/patterns/999/card.jpg").status_code == 404


def test_summary_is_filled_in_for_patterns_saved_before_it_existed(
    client: TestClient, pattern_id: int, tmp_path
) -> None:
    conn = sqlite3.connect(tmp_path / "test.db")
    conn.row_factory = sqlite3.Row
    conn.execute("UPDATE patterns SET summary = NULL")
    conn.commit()
    [row] = db.list_patterns(conn)
    s = store.summary(conn, row)
    assert s.width == 20
    assert conn.execute("SELECT summary FROM patterns").fetchone()[0] is not None


# Rename, duplicate, delete


def test_rename_from_the_list(client: TestClient, pattern_id: int) -> None:
    r = client.post(f"/patterns/{pattern_id}/rename", data={"name": "  Sunset  "})
    assert r.status_code == 200 and "Renamed." in r.text
    assert current(client, pattern_id)["name"] == "Sunset"
    # A blank name changes nothing.
    client.post(f"/patterns/{pattern_id}/rename", data={"name": "   "})
    assert current(client, pattern_id)["name"] == "Sunset"


def test_rename_through_patch(client: TestClient, pattern_id: int) -> None:
    r = client.patch(f"/api/patterns/{pattern_id}", json={"name": "Garden"})
    assert r.status_code == 200
    assert current(client, pattern_id)["name"] == "Garden"


def test_duplicate_makes_a_named_copy_once(client: TestClient, pattern_id: int) -> None:
    original = current(client, pattern_id)
    r = client.post(f"/api/patterns/{pattern_id}/duplicate")
    assert r.status_code == 201
    copy_id = r.json()["id"]
    copy = current(client, copy_id)
    assert copy["name"] == "Copy of " + original["name"]
    assert copy["stitches"] == original["stitches"]
    assert copy["palette"] == original["palette"]
    # Copying a copy doesn't pile up prefixes.
    again = client.post(f"/api/patterns/{copy_id}/duplicate").json()["id"]
    assert current(client, again)["name"] == copy["name"]
    assert client.post("/api/patterns/999/duplicate").status_code == 404


def test_duplicate_from_the_list(client: TestClient, pattern_id: int) -> None:
    r = client.post(f"/patterns/{pattern_id}/duplicate")
    assert "Copy made." in r.text
    assert len(client.get("/api/patterns").json()) == 2


def test_delete(client: TestClient, pattern_id: int) -> None:
    r = client.post(f"/patterns/{pattern_id}/delete")
    assert "Pattern deleted." in r.text
    assert client.get(f"/api/patterns/{pattern_id}").status_code == 404
    assert client.post(f"/patterns/{pattern_id}/delete").status_code == 404
    other = convert(client)
    assert client.delete(f"/api/patterns/{other}").status_code == 204
    assert client.delete(f"/api/patterns/{other}").status_code == 404
    assert client.get("/api/patterns").json() == []


# Whole-document PUT


def test_put_replaces_the_document(client: TestClient, pattern_id: int) -> None:
    doc = current(client, pattern_id)
    doc["name"] = "Replaced"
    doc["stitches"]["full"][0] = -1
    doc["myTool"] = {"kept": True}
    r = client.put(f"/api/patterns/{pattern_id}", json=doc)
    assert r.status_code == 200, r.text
    saved = current(client, pattern_id)
    assert saved["name"] == "Replaced"
    assert saved["stitches"]["full"][0] == -1
    assert saved["myTool"] == {"kept": True}
    assert saved["modified"] == r.json()["modified"]


def test_put_refuses_a_broken_document_and_keeps_the_old_one(
    client: TestClient, pattern_id: int
) -> None:
    doc = current(client, pattern_id)
    bad = json.loads(json.dumps(doc))
    bad["stitches"]["half"] = [{"x": 0, "y": 0, "t": 0, "dir": "|"}]
    bad["palette"][0]["dmc"] = 310
    r = client.put(f"/api/patterns/{pattern_id}", json=bad)
    assert r.status_code == 422
    paths = {i["path"] for i in r.json()["detail"]["issues"]}
    assert "palette[0].dmc" in paths and "stitches.half[0].dir" in paths
    assert current(client, pattern_id) == doc
    assert client.put("/api/patterns/999", json=doc).status_code == 404


# Export and import


def test_export_with_and_without_the_photo(client: TestClient, pattern_id: int) -> None:
    full = client.get(f"/api/patterns/{pattern_id}/json")
    assert full.status_code == 200
    assert "attachment" in full.headers["content-disposition"]
    assert full.headers["content-disposition"].endswith('.stitch.json"')
    with_photo = full.json()
    assert with_photo["source"]["image"].startswith("data:image/")

    bare = client.get(f"/api/patterns/{pattern_id}/json?photo=false").json()
    assert "image" not in bare["source"]
    assert bare["source"]["thumbnail"] == with_photo["source"]["thumbnail"]
    assert bare["modified"] == with_photo["modified"]
    del with_photo["source"]["image"]
    assert bare == with_photo

    page = client.get(f"/patterns/{pattern_id}/download?photo=false")
    assert page.json() == bare
    assert "?photo=false" in client.get(f"/patterns/{pattern_id}").text


def test_export_then_import_is_identical(client: TestClient, pattern_id: int) -> None:
    exported = client.get(f"/api/patterns/{pattern_id}/json").text
    r = import_text(client, exported)
    assert r.status_code == 201, r.text
    new_id = r.json()["id"]
    assert client.get(f"/api/patterns/{new_id}/json").text == exported


def test_import_keeps_unknown_fields(client: TestClient, pattern_id: int) -> None:
    doc = current(client, pattern_id)
    doc["$schema"] = "https://example.com/stitch.schema.json"
    doc["extraTool"] = [1, 2, 3]
    new_id = import_text(client, json.dumps(doc)).json()["id"]
    again = current(client, new_id)
    assert again["extraTool"] == [1, 2, 3]
    assert again["$schema"] == doc["$schema"]


def test_import_lists_every_problem_with_its_path(client: TestClient, pattern_id: int) -> None:
    doc = current(client, pattern_id)
    doc["grid"]["width"] = "wide"
    doc["stitches"]["knot"] = [{"x": 1, "y": 1, "t": 0, "wraps": 9}]
    r = import_text(client, json.dumps(doc))
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert "Nothing was imported" in detail["message"]
    paths = {i["path"] for i in detail["issues"]}
    assert {"grid.width", "stitches.knot[0].wraps"} <= paths
    assert len(client.get("/api/patterns").json()) == 1


def test_import_refuses_non_json_empty_and_huge_files(client: TestClient) -> None:
    assert import_text(client, "not json at all").status_code == 422
    assert import_text(client, b"").status_code == 422
    huge = b" " * (store.MAX_IMPORT_BYTES + 1)
    assert import_text(client, huge).status_code == 413


def test_import_page_opens_the_editor(client: TestClient, pattern_id: int) -> None:
    exported = client.get(f"/api/patterns/{pattern_id}/json").content
    r = client.post(
        "/patterns/import",
        files={"file": ("mine.stitch.json", exported, "application/json")},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert r.headers["location"].endswith("/edit")


def test_import_page_shows_every_problem(client: TestClient, pattern_id: int) -> None:
    doc = current(client, pattern_id)
    doc["palette"][0]["hex"] = "red"
    doc["fabric"]["count"] = 0
    r = client.post(
        "/patterns/import",
        files={"file": ("broken.stitch.json", json.dumps(doc).encode(), "application/json")},
    )
    assert r.status_code == 422
    assert "broken.stitch.json can" in r.text
    assert "<code>palette[0].hex</code>" in r.text
    assert "<code>fabric.count</code>" in r.text
    assert "Your patterns" in r.text  # the list is still there underneath


def test_import_page_without_a_file(client: TestClient) -> None:
    r = client.post("/patterns/import", data={})
    assert r.status_code == 422
    assert "Choose a .stitch.json file" in r.text


def test_large_pattern_file_size_without_photo(client: TestClient) -> None:
    """The roadmap's budget: a 200 × 200 pattern is about 100 to 150 KB without the photo."""
    import_threads(client)
    upload_id = upload(client, photo(600, 600))
    r = client.post(
        f"/convert/{upload_id}", data={"width": "200", "colours": "20"}, follow_redirects=False
    )
    pattern_id = int(r.headers["location"].rsplit("/", 1)[1])
    text = client.get(f"/api/patterns/{pattern_id}/json?photo=false").text
    assert current(client, pattern_id)["grid"] == {"width": 200, "height": 200}
    assert len(text.encode()) < 170_000
