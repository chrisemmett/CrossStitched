import numpy as np

from app.core.colour import ciede2000, hexes_to_lab, rgb_to_lab
from app.core.dither import dither
from app.core.reduce import NO_STITCH

BW = hexes_to_lab(["#000000", "#FFFFFF"])


def raster_floyd_steinberg(image, stitched, palette):
    """Textbook Floyd-Steinberg in reading order, for comparison."""
    h, w = stitched.shape
    work = image.astype(float).copy()
    out = np.full((h, w), NO_STITCH)
    for y in range(h):
        for x in range(w):
            if not stitched[y, x]:
                continue
            cur = work[y, x].copy()
            cur[0] = min(max(cur[0], 0), 100)
            c = int(ciede2000(np.repeat(cur[None], len(palette), 0), palette).argmin())
            out[y, x] = c
            err = cur - palette[c]
            for dy, dx, wt in ((0, 1, 7 / 16), (1, -1, 3 / 16), (1, 0, 5 / 16), (1, 1, 1 / 16)):
                ny, nx = y + dy, x + dx
                if ny < h and 0 <= nx < w:
                    work[ny, nx] += wt * err
    return out


def test_matches_reading_order_floyd_steinberg() -> None:
    rng = np.random.default_rng(5)
    image = rgb_to_lab(rng.integers(0, 256, (17, 23, 3), dtype=np.uint8))
    stitched = rng.random((17, 23)) > 0.1
    palette = hexes_to_lab(["#000000", "#FFFFFF", "#CC3333", "#3366CC", "#88AA44"])
    np.testing.assert_array_equal(
        dither(image, stitched, palette), raster_floyd_steinberg(image, stitched, palette)
    )


def test_mid_grey_becomes_a_mix_of_black_and_white() -> None:
    grey = rgb_to_lab(np.full((30, 30, 3), 119, dtype=np.uint8))
    out = dither(grey, np.ones((30, 30), bool), BW)
    share_white = (out == 1).mean()
    assert 0.3 < share_white < 0.7


def test_without_dithering_grey_would_be_one_colour() -> None:
    grey = rgb_to_lab(np.full((1, 1, 3), 119, dtype=np.uint8))
    assert dither(grey, np.ones((1, 1), bool), BW)[0, 0] in (0, 1)


def test_unstitched_cells_stay_empty() -> None:
    image = rgb_to_lab(np.full((4, 4, 3), 200, dtype=np.uint8))
    stitched = np.ones((4, 4), bool)
    stitched[0, :] = False
    out = dither(image, stitched, BW)
    assert (out[0] == NO_STITCH).all()
    assert (out[1:] != NO_STITCH).all()
