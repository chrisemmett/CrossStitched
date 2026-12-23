"""The stitched picture: the pattern drawn as thread on fabric."""

import io
from dataclasses import replace
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient
from PIL import Image

from app.core.pattern import Pattern
from app.core.realistic import (
    jpeg_bytes,
    picture_margin,
    png_bytes,
    render_realistic,
    scale_for,
)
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


def block_of(colour_index: int, size: int = 30) -> Pattern:
    """A `size` square pattern: one thread throughout, or with -1 nothing stitched."""
    pattern = read_stitch_json(ALL_TYPES)
    full = np.full((size, size), colour_index, dtype=pattern.full.dtype)
    return replace(pattern, full=full, half=[], quarter=[], three_quarter=[], back=[], knot=[])


def test_no_two_stitches_are_quite_alike_but_the_picture_is_always_the_same() -> None:
    pattern = block_of(0)
    image = render_realistic(pattern, scale=8)
    assert np.array_equal(image, render_realistic(pattern, scale=8))
    squares = image.reshape(30, 8, 30, 8, 3).astype(float).mean(axis=(1, 3, 4))
    # One flat colour on the chart; in thread, stitch by stitch, it varies a little.
    assert 1.5 < squares.std() < 12
    assert len(np.unique(squares.round(1))) > 100


def test_light_falls_from_the_top_left() -> None:
    for pattern in (block_of(0), block_of(-1)):  # thread, and bare fabric
        image = render_realistic(pattern, scale=4).astype(float)
        assert image[:40, :40].mean() > image[-40:, -40:].mean()


def test_thread_casts_a_shadow_on_bare_fabric_below_and_to_the_right() -> None:
    bare = block_of(-1, size=5)
    full = bare.full.copy()
    full[2, 2] = 0
    image = render_realistic(replace(bare, full=full), scale=16).astype(float)
    plain = render_realistic(bare, scale=16).astype(float)

    def square(picture: np.ndarray, x: int, y: int) -> float:
        return float(picture[y * 16 : (y + 1) * 16, x * 16 : (x + 1) * 16].mean())

    for x, y in ((3, 2), (2, 3), (3, 3)):
        assert square(image, x, y) < square(plain, x, y) - 0.5
    for x, y in ((1, 2), (2, 1), (1, 1)):
        assert square(image, x, y) == square(plain, x, y)


def test_picture_margin_grows_with_the_piece() -> None:
    assert picture_margin(4, 3) == 2
    assert picture_margin(281, 211) == 17


def test_png_and_jpeg_bytes() -> None:
    image = render_realistic(read_stitch_json(ALL_TYPES), scale=8)
    assert Image.open(io.BytesIO(png_bytes(image))).format == "PNG"
    assert Image.open(io.BytesIO(jpeg_bytes(image))).format == "JPEG"


def test_stitched_picture_routes(client: TestClient, pattern_id: int) -> None:  # noqa: F811
    r = client.get(f"/patterns/{pattern_id}/stitched.jpg")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    view = Image.open(io.BytesIO(r.content))
    r = client.get(f"/patterns/{pattern_id}/stitched.jpg?detail=true")
    detail = Image.open(io.BytesIO(r.content))
    assert detail.width >= view.width and detail.width / detail.height == view.width / view.height
    r = client.get(f"/patterns/{pattern_id}/stitched.png")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    r = client.get(f"/patterns/{pattern_id}/stitched.png?download=true")
    assert r.headers["content-disposition"].startswith("attachment; filename=")
    assert r.headers["content-disposition"].endswith('.png"')
    full = Image.open(io.BytesIO(r.content))
    assert full.width > 0 and view.width > 0
    assert client.get("/patterns/9999/stitched.png").status_code == 404
    html = client.get(f"/patterns/{pattern_id}").text
    assert 'data-view-button="realistic"' in html and "stitched.png?download=true" in html
    assert "stitched.jpg?detail=true" in html and "data-zoom" in html


def test_fabric_colour_can_be_changed(client: TestClient, pattern_id: int) -> None:  # noqa: F811
    r = client.post(
        f"/patterns/{pattern_id}/fabric", data={"colour": "#1b2a4a"}, follow_redirects=False
    )
    assert r.status_code == 303
    assert client.get(f"/api/patterns/{pattern_id}").json()["fabric"]["colour"] == "#1B2A4A"
    r = client.post(f"/patterns/{pattern_id}/fabric", data={"colour": "navy"})
    assert r.status_code == 422
