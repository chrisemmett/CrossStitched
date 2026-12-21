import numpy as np
import pytest

import app.core.colour as colour_module
from app.core.colour import ciede2000, hex_to_rgb, hexes_to_lab, nearest, rgb_to_lab
from app.core.dmc import reference


def brute_force(colours: np.ndarray, palette: np.ndarray) -> np.ndarray:
    return ciede2000(colours[:, None, :], palette[None, :, :]).argmin(axis=1)


@pytest.fixture(scope="module")
def dmc_lab() -> np.ndarray:
    return hexes_to_lab([s.hex for s in reference().values()])


def test_hex_to_rgb() -> None:
    assert hex_to_rgb("#A1B2C3") == (161, 178, 195)


def test_rgb_to_lab_white_and_black() -> None:
    lab = rgb_to_lab(np.array([[255, 255, 255], [0, 0, 0]], dtype=np.uint8))
    np.testing.assert_allclose(lab, [[100, 0, 0], [0, 0, 0]], atol=0.01)


def test_rgb_to_lab_keeps_shape() -> None:
    assert rgb_to_lab(np.zeros((4, 5, 3), dtype=np.uint8)).shape == (4, 5, 3)


def test_nearest_matches_brute_force_on_random_colours(dmc_lab: np.ndarray) -> None:
    rng = np.random.default_rng(42)
    colours = rgb_to_lab(rng.integers(0, 256, (3000, 3), dtype=np.uint8))
    np.testing.assert_array_equal(nearest(colours, dmc_lab), brute_force(colours, dmc_lab))


def test_nearest_matches_brute_force_on_palette_subsets(dmc_lab: np.ndarray) -> None:
    rng = np.random.default_rng(7)
    colours = rgb_to_lab(rng.integers(0, 256, (1000, 3), dtype=np.uint8))
    for size in (2, 5, 9, 40, 150):
        subset = dmc_lab[rng.choice(len(dmc_lab), size, replace=False)]
        np.testing.assert_array_equal(nearest(colours, subset), brute_force(colours, subset))


def test_nearest_exact_thread_colour_finds_itself(dmc_lab: np.ndarray) -> None:
    assert nearest(dmc_lab, dmc_lab).tolist() == list(range(len(dmc_lab)))


def test_nearest_ties_go_to_lowest_index() -> None:
    palette = np.array([[50.0, 0, 0], [50.0, 0, 0], [20.0, 0, 0]] * 4)
    assert nearest(np.array([[50.0, 0, 0]]), palette).tolist() == [0]


def test_nearest_rejects_empty_palette() -> None:
    with pytest.raises(ValueError):
        nearest(np.zeros((1, 3)), np.empty((0, 3)))


def test_nearest_handles_more_colours_than_one_chunk(dmc_lab: np.ndarray) -> None:
    rng = np.random.default_rng(3)
    colours = rgb_to_lab(rng.integers(0, 256, (9000, 3), dtype=np.uint8))
    np.testing.assert_array_equal(nearest(colours, dmc_lab), brute_force(colours, dmc_lab))


def test_nearest_threaded_matches_serial(
    dmc_lab: np.ndarray, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Matching chunks on several threads gives exactly the one-thread answer."""
    rng = np.random.default_rng(7)
    colours = rgb_to_lab(
        rng.integers(0, 256, size=(3 * colour_module._CHUNK + 5, 3), dtype=np.uint8)
    )
    threaded = nearest(colours, dmc_lab)
    monkeypatch.setattr(colour_module, "_WORKERS", 1)
    np.testing.assert_array_equal(threaded, nearest(colours, dmc_lab))
