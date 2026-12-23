"""Image to pattern, end to end through the pages and the JSON API."""

import io
import json
import re

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.api import convert as conv
from app.export.stitch_json import read_stitch_json


def photo(width: int = 200, height: int = 120, fmt: str = "PNG") -> bytes:
    """Left half red, right half blue, a white stripe along the top."""
    rgb = np.zeros((height, width, 3), np.uint8)
    rgb[:, : width // 2] = (200, 30, 30)
    rgb[:, width // 2 :] = (30, 30, 200)
    rgb[: height // 6] = (255, 255, 255)
    buf = io.BytesIO()
    Image.fromarray(rgb).save(buf, fmt)
    return buf.getvalue()


def import_threads(
    client: TestClient, csv: str = "dmc,quantity\n321,1\n820,1\nblanc,1\n310,\n"
) -> None:
    r = client.post("/inventory", files={"file": ("mine.csv", csv.encode(), "text/csv")})
    assert r.status_code == 200


def upload(client: TestClient, data: bytes | None = None, name: str = "garden_sunset.png") -> str:
    r = client.post(
        "/convert",
        files={"file": (name, data or photo(), "image/png")},
        follow_redirects=False,
    )
    assert r.status_code == 303, r.text
    location = r.headers["location"]
    assert re.fullmatch(r"/convert/[0-9a-f]{32}", location)
    return location.rsplit("/", 1)[1]


# Upload


def test_upload_page_offers_a_file_picker(client: TestClient) -> None:
    r = client.get("/convert")
    assert r.status_code == 200
    assert 'type="file"' in r.text
    assert 'accept="image/' in r.text
    # Dropping a photo anywhere but the file button needs the page's drop handler.
    assert "/static/upload.js" in r.text
    assert client.get("/static/upload.js").status_code == 200


def test_empty_inventory_says_the_full_range_is_used(client: TestClient) -> None:
    r = client.get("/convert")
    assert "all 454 DMC colours" in r.text
    import_threads(client)
    assert "all 454 DMC colours" not in client.get("/convert").text


@pytest.mark.parametrize(
    "kwargs",
    [{"files": {"file": ("", b"", "image/png")}}, {"data": {"file": ""}}, {}],
    ids=["empty-file-part", "empty-string", "nothing"],
)
def test_upload_without_a_file(client: TestClient, kwargs: dict) -> None:
    r = client.post("/convert", **kwargs)
    assert r.status_code == 422
    assert "Choose a picture" in r.text


def test_upload_rejects_something_that_is_not_a_picture(client: TestClient) -> None:
    r = client.post("/convert", files={"file": ("notes.png", b"not an image", "image/png")})
    assert r.status_code == 422
    assert "isn&#39;t a picture" in r.text or "isn't a picture" in r.text


def test_upload_rejects_a_huge_file(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(conv, "MAX_UPLOAD_BYTES", 100)
    r = client.post("/convert", files={"file": ("big.png", photo(), "image/png")})
    assert r.status_code == 422
    assert "over 25 MB" in r.text


# Settings and preview


def test_settings_page_has_defaults_and_a_name_from_the_file(client: TestClient) -> None:
    upload_id = upload(client)
    r = client.get(f"/convert/{upload_id}")
    assert r.status_code == 200
    assert 'value="Garden sunset"' in r.text
    assert 'name="width"' in r.text and 'value="100"' in r.text
    # Width and colours can be typed as well as dragged; only the slider is sent.
    for field, value in (("width", 100), ("colours", 20)):
        assert f'id="{field}-number" type="number"' in r.text
        assert r.text.count(f'name="{field}"') == 1
        assert f'value="{value}"' in r.text
    assert f'hx-post="/convert/{upload_id}/preview"' in r.text
    assert '<option value="14" selected>' in r.text


def test_photo_is_served_small_as_jpeg(client: TestClient) -> None:
    upload_id = upload(client, photo(1600, 1000))
    r = client.get(f"/convert/{upload_id}/photo")
    assert r.headers["content-type"] == "image/jpeg"
    assert Image.open(io.BytesIO(r.content)).size == (800, 500)


def test_preview_shows_the_pattern_and_its_facts(client: TestClient) -> None:
    import_threads(client)
    upload_id = upload(client)
    r = client.post(f"/convert/{upload_id}/preview", data={"width": "50", "colours": "3"})
    assert r.status_code == 200
    assert "data:image/png;base64," in r.text
    assert "50 × 30 stitches" in r.text
    assert "9.1 × 5.4 cm (3.6 × 2.1 in)" in r.text
    assert "Fully" not in r.text
    for code in ("321", "820", "blanc"):
        assert f'<span class="dmc">{code}</span>' in r.text
    assert "full DMC range" not in r.text


def test_preview_with_empty_inventory_uses_every_shade(client: TestClient) -> None:
    upload_id = upload(client)
    r = client.post(f"/convert/{upload_id}/preview", data={"width": "40", "colours": "4"})
    assert r.status_code == 200
    assert "Using the full DMC range" in r.text
    assert "data:image/png;base64," in r.text


def test_preview_reflects_trim(client: TestClient) -> None:
    upload_id = upload(client)
    r = client.post(
        f"/convert/{upload_id}/preview",
        data={"width": "40", "trim_left": "40", "trim_top": "20"},
    )
    # The preview sits over the crop, so it lines up with the photo.
    assert 'id="preview-image"' in r.text
    assert "left: 40.0%; top: 20.0%" in r.text
    # 120 px wide by 96 px high once trimmed, so 40 × 32 stitches.
    assert "40 × 32 stitches" in r.text


def test_preview_takes_a_marquee_crop(client: TestClient) -> None:
    """The marquee sends fractions, and can crop far more than any one edge used to allow."""
    upload_id = upload(client)
    r = client.post(
        f"/convert/{upload_id}/preview",
        data={"width": "20", "trim_left": "60.5", "trim_right": "19.5", "trim_top": "70"},
    )
    assert r.status_code == 200
    assert 'class="notice notice-error"' not in r.text
    assert "left: 60.5%; top: 70.0%" in r.text
    assert "20 × " in r.text


def test_preview_refuses_a_crop_that_keeps_too_little(client: TestClient) -> None:
    upload_id = upload(client)
    r = client.post(f"/convert/{upload_id}/preview", data={"trim_left": "60", "trim_right": "40"})
    assert "The crop must keep at least 5% of the picture each way." in r.text
    assert 'id="preview-image"' in r.text  # cleared, so no stale preview stays on show


def test_preview_reports_bad_settings(client: TestClient) -> None:
    upload_id = upload(client)
    r = client.post(f"/convert/{upload_id}/preview", data={"width": "5000"})
    assert r.status_code == 200
    assert "Grid width" in r.text
    r = client.post(f"/convert/{upload_id}/preview", data={"fabric_count": "12"})
    assert "Fabric count must be 11, 14, 16 or 18" in r.text


def test_preview_warns_when_the_picture_is_smaller_than_the_grid(client: TestClient) -> None:
    upload_id = upload(client, photo(60, 40))
    r = client.post(f"/convert/{upload_id}/preview", data={"width": "100"})
    assert "will look blocky" in r.text


def test_unknown_upload_is_a_friendly_404(client: TestClient) -> None:
    r = client.get("/convert/" + "0" * 32, headers={"accept": "text/html"})
    assert r.status_code == 404
    assert "Photos are kept for a day" in r.text
    assert "<h1>Not found</h1>" in r.text


def test_old_uploads_are_cleared_out(client: TestClient) -> None:
    from app import db

    first = upload(client)
    conn = db.connect()
    with conn:
        conn.execute("UPDATE uploads SET created = '2000-01-01T00:00:00Z' WHERE id = ?", (first,))
    conn.close()
    upload(client)
    conv.photo_cache.drop(first)
    assert client.get(f"/convert/{first}").status_code == 404


# Create


def test_default_settings_make_a_pattern_in_a_few_clicks(client: TestClient) -> None:
    """The epic's acceptance test: choose photo, accept the defaults, create."""
    import_threads(client)
    upload_id = upload(client)
    settings = client.get(f"/convert/{upload_id}").text
    name = re.search(r'id="name" name="name" value="([^"]*)"', settings)
    assert name is not None
    r = client.post(f"/convert/{upload_id}", data={"name": name[1]}, follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/patterns/1"

    page = client.get("/patterns/1")
    assert page.status_code == 200
    assert "<h1>Garden sunset</h1>" in page.text
    assert "100 × 60 stitches" in page.text
    assert "<td>310</td>" not in page.text  # 310 is owned but not needed
    # The photo is let go once the pattern exists.
    assert client.get(f"/convert/{upload_id}").status_code == 404
    # And the home page lists it.
    assert "Garden sunset" in client.get("/").text


def test_created_pattern_downloads_as_a_valid_file(client: TestClient) -> None:
    import_threads(client)
    upload_id = upload(client)
    client.post(
        f"/convert/{upload_id}",
        data={"name": "Rosé: garden/sunset", "width": "40", "colours": "3", "fabric_count": "16",
              "tidy": "1"},
    )  # fmt: skip
    r = client.get("/patterns/1/download")
    assert r.status_code == 200
    assert r.headers["content-disposition"] == 'attachment; filename="Ros gardensunset.stitch.json"'
    pattern = read_stitch_json(r.content)
    assert pattern.name == "Rosé: garden/sunset"
    assert pattern.width == 40
    assert pattern.fabric.count == 16
    assert pattern.settings.tidy == 1
    assert pattern.source.thumbnail.startswith("data:image/")
    assert pattern.source.image is None
    assert {t.dmc for t in pattern.palette} <= {"321", "820", "blanc", "310"}


def test_keep_photo_stores_the_source_image(client: TestClient) -> None:
    upload_id = upload(client)
    client.post(f"/convert/{upload_id}", data={"width": "30", "keep_photo": "on"})
    pattern = read_stitch_json(client.get("/patterns/1/download").content)
    assert pattern.source.image is not None


def test_create_with_bad_settings_shows_the_form_again(client: TestClient) -> None:
    upload_id = upload(client)
    r = client.post(f"/convert/{upload_id}", data={"colours": "99"})
    assert r.status_code == 422
    assert "Colours" in r.text
    assert 'id="convert-form"' in r.text
    # The photo is still there to try again.
    assert client.get(f"/convert/{upload_id}").status_code == 200


# Pattern page


def test_pattern_page_flags_threads_she_may_run_short_of(client: TestClient) -> None:
    import_threads(client, "dmc,quantity\n321,0.5\n820,\nblanc,5\n")
    upload_id = upload(client, photo(400, 240))
    client.post(f"/convert/{upload_id}", data={"width": "200", "colours": "3"})
    page = client.get("/patterns/1").text
    # 321 covers about 100 × 100 = 10,000 stitches: 7 skeins at 1,600 each, against 0.5.
    assert "You may not have enough of 1 thread" in page
    assert "DMC 321" in page
    assert 'class="swatch-card short"' in page
    assert "Quantity not set" in page  # 820, quantity blank: never flagged


def test_pattern_page_marks_threads_not_in_inventory(client: TestClient) -> None:
    upload_id = upload(client)
    client.post(f"/convert/{upload_id}", data={"width": "30", "colours": "3"})
    page = client.get("/patterns/1").text
    assert "Not in your inventory" in page
    assert "You may not have enough" not in page


def test_unknown_pattern_is_404(client: TestClient) -> None:
    assert client.get("/patterns/99", headers={"accept": "text/html"}).status_code == 404
    assert client.get("/patterns/99/download").status_code == 404


# JSON API


def test_api_convert_returns_the_saved_pattern(client: TestClient) -> None:
    import_threads(client)
    r = client.post(
        "/api/convert",
        files={"file": ("cat.png", photo(), "image/png")},
        data={"width": "40", "colours": "3"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["id"] == 1
    assert body["name"] == "Cat"
    assert (body["width"], body["height"]) == (40, 24)
    assert body["full_range"] is False
    assert body["pattern"]["format"] == "cross-stitch-pattern"
    read_stitch_json(json.dumps(body["pattern"]))


def test_api_convert_errors_stay_json(client: TestClient) -> None:
    r = client.post(
        "/api/convert",
        files={"file": ("cat.png", photo(), "image/png")},
        data={"width": "3"},
        headers={"accept": "text/html"},
    )
    assert r.status_code == 422
    assert r.json()["detail"].startswith("Grid width")
    r = client.post("/api/convert", files={"file": ("x.png", b"nope", "image/png")})
    assert r.status_code == 422
    assert "isn't a picture" in r.json()["detail"]
