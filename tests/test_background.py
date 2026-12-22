"""Removing the background when converting: the core, the form and the saved setting."""

import io
import json

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.api.convert import ConvertForm
from app.core.convert import Background, ConvertSettings, background_mask, convert
from app.core.dmc import reference
from tests.test_convert_pages import import_threads, upload

ALL = list(reference().values())


def target(size: int = 60) -> np.ndarray:
    """A red disc on white, with a white dot in the middle of the disc."""
    y, x = np.mgrid[:size, :size]
    r = np.hypot(x - size / 2 + 0.5, y - size / 2 + 0.5)
    rgba = np.full((size, size, 4), 255, np.uint8)
    rgba[r < size * 0.35, :3] = (200, 30, 30)
    rgba[r < size * 0.08, :3] = (255, 255, 255)
    return rgba


def png(rgba: np.ndarray) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(rgba, mode="RGBA").save(buf, "PNG")
    return buf.getvalue()


def test_mask_takes_the_joined_region_only() -> None:
    small = target(20)
    mask = background_mask(small, Background(((0.0, 0.0),), 10))
    white = (small[..., :3] == 255).all(axis=-1)
    assert mask[0, 0] and mask[19, 19]
    assert not mask[10, 10]  # the white dot isn't joined to the backdrop
    assert mask.sum() < white.sum()
    assert not mask[~white].any()


def test_tolerance_decides_how_much_goes() -> None:
    small = np.full((1, 4, 4), 255, np.uint8)
    small[0, :, :3] = [(255, 255, 255), (245, 245, 245), (200, 200, 200), (0, 0, 0)]
    tight = background_mask(small, Background(((0.0, 0.5),), 1))
    loose = background_mask(small, Background(((0.0, 0.5),), 30))
    assert tight.tolist() == [[True, False, False, False]]
    assert loose.tolist() == [[True, True, True, False]]


def test_convert_leaves_the_background_unstitched() -> None:
    plain = convert(target(), ALL, ConvertSettings(width=20, colours=4))
    removed = convert(
        target(), ALL, ConvertSettings(width=20, colours=4, background=Background(((0.02, 0.02),)))
    )
    assert (plain.grid >= 0).all()
    assert removed.grid[0, 0] == -1 and removed.grid[10, 10] >= 0
    assert 0 < np.count_nonzero(removed.grid >= 0) < plain.grid.size
    assert sum(removed.counts) == np.count_nonzero(removed.grid >= 0)


def test_a_picture_that_is_all_background_says_so() -> None:
    white = np.full((30, 30, 4), 255, np.uint8)
    result = convert(white, ALL, ConvertSettings(width=20, background=Background(((0.5, 0.5),))))
    assert result.palette == [] and (result.grid == -1).all()
    assert "background" in result.notes[0]


@pytest.mark.parametrize(
    ("points", "tolerance"), [((), 12), (((1.5, 0.0),), 12), (((0.5, 0.5),), 0)]
)  # fmt: skip
def test_background_is_checked(points: tuple, tolerance: float) -> None:
    with pytest.raises(ValueError):
        Background(points, tolerance)


def test_form_places_clicks_inside_the_crop() -> None:
    form = ConvertForm(background="10,10; 75,50", trim_left=50, tolerance=20)
    background = form.background_in_crop()
    # The first click was cropped away; the second sits half way across what is left.
    assert background == Background(((0.5, 0.5),), 20)
    assert ConvertForm(background="10,10", trim_left=50).background_in_crop() is None
    with pytest.raises(ValueError, match="should look like"):
        ConvertForm(background="here")


def test_page_previews_and_saves_a_pattern_without_its_background(client: TestClient) -> None:
    import_threads(client)
    upload_id = upload(client, png(target(120)))
    data = {"width": "30", "colours": "3", "background": "2,2", "tolerance": "12"}
    r = client.post(f"/convert/{upload_id}/preview", data=data)
    assert r.status_code == 200 and "Background removed" in r.text
    r = client.post(f"/convert/{upload_id}", data=data, follow_redirects=False)
    pattern_id = r.headers["location"].rsplit("/", 1)[1]
    doc = client.get(f"/api/patterns/{pattern_id}").json()
    full = doc["stitches"]["full"]
    assert full[0] == -1 and full[15 * 30 + 15] >= 0
    assert doc["settings"]["background"] == {"points": [[0.02, 0.02]], "tolerance": 12}

    # Re-converting keeps it out, unless asked to stitch it again.
    client.post(f"/patterns/{pattern_id}/reconvert", data={"colours": "3"})
    doc = client.get(f"/api/patterns/{pattern_id}").json()
    assert doc["stitches"]["full"][0] == -1 and "background" in doc["settings"]
    client.post(
        f"/patterns/{pattern_id}/reconvert", data={"colours": "3", "restore_background": "on"}
    )
    doc = client.get(f"/api/patterns/{pattern_id}").json()
    assert doc["stitches"]["full"][0] >= 0 and "background" not in doc["settings"]


def test_settings_page_offers_background_removal(client: TestClient) -> None:
    upload_id = upload(client, png(target(120)))
    html = client.get(f"/convert/{upload_id}").text
    assert "data-bg-pick" in html and 'name="background"' in html and 'name="tolerance"' in html


def test_a_bad_background_is_refused_in_a_file() -> None:
    from pathlib import Path

    from app.export.stitch_json import StitchFileError, read_stitch_json, write_stitch_json

    path = Path(__file__).parent / "fixtures" / "stitch" / "all_types.stitch.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["settings"]["background"] = {"points": [[0.25, 0.5]], "tolerance": 9, "note": "kept"}
    saved = json.loads(write_stitch_json(read_stitch_json(json.dumps(doc))))
    assert saved["settings"]["background"] == doc["settings"]["background"]
    doc["settings"]["background"] = {"points": [[2, 0.5]], "tolerance": 9}
    with pytest.raises(StitchFileError) as caught:
        read_stitch_json(json.dumps(doc))
    assert str(caught.value.issues[0]) == "settings.background.points[0][0]: must be at most 1"
