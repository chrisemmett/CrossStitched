"""The stitched picture: the pattern drawn as thread on fabric."""

import io
from dataclasses import replace
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient
from PIL import Image

from app.core.realistic import png_bytes, render_realistic, scale_for
from app.export.stitch_json import read_stitch_json
from tests.test_editor import pattern_id  # noqa: F401  (fixture)

ALL_TYPES = (Path(__file__).parent / "fixtures" / "stitch" / "all_types.stitch.json").read_bytes()


def test_size_follows_the_grid_scale_and_margin() -> None:
    pattern = read_stitch_json(ALL_TYPES)  # 4 × 3
    assert render_realistic(pattern, scale=16).shape == (48, 64, 3)
    assert render_realistic(pattern, scale=16, margin=2).shape == (112, 128, 3)
    assert render_realistic(pattern, scale=16).dtype == np.uint8


def test_scale_keeps_a_large_pattern_within_the_limit() -> None:
    assert scale_for(40, 30, 3200) == scale_for(10, 10, 3200)  # small patterns share a top scale
    assert 400 * scale_for(400, 300, 3200) <= 3200
    assert scale_for(400, 300, 3200) >= 4


def test_stitches_take_their_thread_colour_and_bare_fabric_stays_fabric() -> None:
    pattern = read_stitch_json(ALL_TYPES)
    image = render_realistic(pattern, scale=32).astype(int)
    fabric = np.array([int(pattern.fabric.colour[i : i + 2], 16) for i in (1, 3, 5)])

    def block(x: int, y: int) -> np.ndarray:
        return image[y * 32 : (y + 1) * 32, x * 32 : (x + 1) * 32].reshape(-1, 3)

    # Cell (0, 0) holds a full stitch of the first thread: its middle is near that colour.
    thread = np.array([int(pattern.palette[0].hex[i : i + 2], 16) for i in (1, 3, 5)])
    middle = image[16, 16]
    assert np.abs(middle - thread).max() < 70
    # Cell (3, 0) has no stitch but a backstitch line crosses its corner; cell (3, 2) is bare
    # apart from the knot at its edge, so most of it is close to the fabric colour.
    bare = block(3, 2)
    near_fabric = (np.abs(bare - fabric).max(axis=1) < 45).mean()
    assert near_fabric > 0.6


def test_backstitch_and_knots_change_the_picture() -> None:
    pattern = read_stitch_json(ALL_TYPES)
    plain = replace(pattern, back=[], knot=[])
    assert not np.array_equal(
        render_realistic(pattern, scale=24), render_realistic(plain, scale=24)
    )


def test_png_bytes_is_a_png() -> None:
    data = png_bytes(render_realistic(read_stitch_json(ALL_TYPES), scale=8))
    assert Image.open(io.BytesIO(data)).format == "PNG"


def test_stitched_picture_routes(client: TestClient, pattern_id: int) -> None:  # noqa: F811
    r = client.get(f"/patterns/{pattern_id}/stitched.png")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    view = Image.open(io.BytesIO(r.content))
    r = client.get(f"/patterns/{pattern_id}/stitched.png?download=true")
    assert r.headers["content-disposition"].startswith("attachment; filename=")
    assert r.headers["content-disposition"].endswith('.png"')
    full = Image.open(io.BytesIO(r.content))
    assert full.width > 0 and view.width > 0
    assert client.get("/patterns/9999/stitched.png").status_code == 404
    html = client.get(f"/patterns/{pattern_id}").text
    assert 'data-view-button="realistic"' in html and "stitched.png?download=true" in html


def test_fabric_colour_can_be_changed(client: TestClient, pattern_id: int) -> None:  # noqa: F811
    r = client.post(
        f"/patterns/{pattern_id}/fabric", data={"colour": "#1b2a4a"}, follow_redirects=False
    )
    assert r.status_code == 303
    assert client.get(f"/api/patterns/{pattern_id}").json()["fabric"]["colour"] == "#1B2A4A"
    r = client.post(f"/patterns/{pattern_id}/fabric", data={"colour": "navy"})
    assert r.status_code == 422
