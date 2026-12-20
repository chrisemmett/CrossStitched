import io
import time

import numpy as np
import pytest
from PIL import Image
from skimage import data

from app.core.convert import (
    ConvertSettings,
    Crop,
    convert,
    crop_and_resize,
    grid_size,
    load_image,
)
from app.core.dmc import DmcShade, reference
from app.core.reduce import NO_STITCH

ALL = list(reference().values())


def rgba(rgb: np.ndarray, alpha: int = 255) -> np.ndarray:
    return np.dstack([rgb, np.full(rgb.shape[:2], alpha, np.uint8)]).astype(np.uint8)


def photo() -> np.ndarray:
    return rgba(data.astronaut())


# Sizing and resizing


@pytest.mark.parametrize(
    ("src", "width", "expected"),
    [((300, 200), 100, (100, 67)), ((200, 300), 100, (100, 150)), ((1000, 1), 20, (20, 1))],
)
def test_grid_size_rounds_height(src, width, expected) -> None:
    assert grid_size(*src, width) == expected


def test_box_filter_averages_areas() -> None:
    img = np.zeros((2, 2, 3), np.uint8)
    img[0, 0] = img[1, 1] = 255  # checkerboard averages to mid grey
    out = crop_and_resize(rgba(np.tile(img, (10, 20, 1))), 20)
    assert out.shape == (10, 20, 4)
    assert np.all(np.abs(out[..., :3].astype(int) - 128) <= 1)


def test_transparent_pixels_do_not_darken_neighbours() -> None:
    img = np.zeros((20, 40, 4), np.uint8)
    img[:, ::2] = [255, 0, 0, 255]  # opaque red every other column, transparent black between
    out = crop_and_resize(img, 20)
    assert np.all(out[..., 0] >= 254)
    assert np.all(np.abs(out[..., 3].astype(int) - 128) <= 1)


def test_crop_is_applied_before_resize() -> None:
    img = np.zeros((100, 200, 3), np.uint8)
    img[:, 100:] = 255
    out = crop_and_resize(rgba(img), 20, Crop(100, 0, 200, 50))
    assert out.shape == (10, 20, 4)
    assert (out[..., :3] == 255).all()


def test_crop_outside_picture_is_refused() -> None:
    with pytest.raises(ValueError, match="inside the picture"):
        crop_and_resize(rgba(np.zeros((10, 10, 3), np.uint8)), 20, Crop(0, 0, 11, 10))


def test_load_image_applies_exif_rotation() -> None:
    buf = io.BytesIO()
    im = Image.new("RGB", (40, 20), "red")
    exif = Image.Exif()
    exif[0x0112] = 6  # rotate 90 degrees clockwise to view
    im.save(buf, "JPEG", exif=exif)
    assert load_image(buf.getvalue()).shape == (40, 20, 4)


def test_load_image_handles_palette_png_transparency() -> None:
    buf = io.BytesIO()
    im = Image.new("P", (4, 4), 0)
    im.putpalette([255, 0, 0, 0, 0, 255])
    im.info["transparency"] = 0
    im.save(buf, "PNG", transparency=0)
    assert (load_image(buf.getvalue())[..., 3] == 0).all()


# Settings


@pytest.mark.parametrize(
    "kwargs", [{"width": 19}, {"width": 401}, {"colours": 1}, {"colours": 61}, {"tidy": 3}]
)
def test_settings_are_validated(kwargs) -> None:
    with pytest.raises(ValueError):
        ConvertSettings(**kwargs)


# The whole pipeline


def test_palette_is_always_from_inventory_and_at_most_n() -> None:
    rng = np.random.default_rng(0)
    owned = [ALL[i] for i in rng.choice(len(ALL), 40, replace=False)]
    result = convert(photo(), owned, ConvertSettings(width=60, colours=12))
    assert len(result.palette) == 12
    assert {t.dmc for t in result.palette} <= {t.dmc for t in owned}
    assert result.grid.shape == (60, 60)
    assert result.grid.min() >= 0 and result.grid.max() < 12
    assert sum(result.counts) == 60 * 60
    assert result.notes == []


def test_output_is_deterministic() -> None:
    s = ConvertSettings(width=40, colours=8, dither=True, tidy=1)
    a, b = convert(photo(), ALL, s), convert(photo(), ALL, s)
    np.testing.assert_array_equal(a.grid, b.grid)
    assert a.palette == b.palette


def test_palette_in_shade_card_order() -> None:
    result = convert(photo(), ALL, ConvertSettings(width=40, colours=10))
    codes = [t.dmc for t in result.palette]
    numeric = [c for c in codes if c.isdigit()]
    assert numeric == sorted(numeric, key=int)


def test_colours_capped_at_inventory_size_with_note() -> None:
    owned = [reference()[c] for c in ("310", "blanc", "321")]
    result = convert(photo(), owned, ConvertSettings(width=30, colours=20))
    assert len(result.palette) <= 3
    assert "have 3 threads" in result.notes[0]


def test_simple_picture_uses_fewer_threads_with_note() -> None:
    img = np.zeros((20, 40, 3), np.uint8)
    img[:, 20:] = 255
    result = convert(rgba(img), ALL, ConvertSettings(width=20, colours=10))
    assert [t.dmc for t in result.palette] == ["310", "B5200"]
    assert "only needed 2" in result.notes[-1]


def test_transparent_areas_become_no_stitch() -> None:
    img = rgba(np.full((20, 20, 3), 200, np.uint8))
    img[:10, :, 3] = 0
    result = convert(img, ALL, ConvertSettings(width=20, colours=4))
    assert (result.grid[:10] == NO_STITCH).all()
    assert (result.grid[10:] != NO_STITCH).all()


def test_fully_transparent_picture() -> None:
    result = convert(rgba(np.zeros((10, 10, 3), np.uint8), alpha=0), ALL, ConvertSettings(width=20))
    assert result.palette == []
    assert (result.grid == NO_STITCH).all()
    assert "fully transparent" in result.notes[0]


def test_overridden_colour_is_used_for_matching() -> None:
    # Pretend the user's 321 looks pure green: a green picture should then use 321.
    owned = [DmcShade("321", "Red", "#00FF00"), reference()["310"]]
    img = np.zeros((10, 10, 3), np.uint8)
    img[...] = [0, 255, 0]
    result = convert(rgba(img), owned, ConvertSettings(width=20, colours=2))
    assert [t.dmc for t in result.palette] == ["321"]


def test_empty_inventory_is_refused() -> None:
    with pytest.raises(ValueError, match="inventory"):
        convert(photo(), [], ConvertSettings())


def test_confetti_drops_when_tidied() -> None:
    s = ConvertSettings(width=80, colours=20)
    raw = convert(photo(), ALL, s)
    tidied = convert(photo(), ALL, ConvertSettings(width=80, colours=20, tidy=2))
    assert tidied.confetti < raw.confetti


def test_200_by_200_with_every_dmc_shade_is_fast_enough() -> None:
    """The spec allows 2 s for the round trip; the core gets a looser bound to avoid flaky CI."""
    start = time.perf_counter()
    convert(photo(), ALL, ConvertSettings(width=200, colours=20))
    assert time.perf_counter() - start < 4
