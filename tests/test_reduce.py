import numpy as np
import pytest

from app.core.colour import ciede2000, hexes_to_lab, rgb_to_lab
from app.core.reduce import NO_STITCH, confetti_score, reduce_colours, tidy

# Five clearly different threads: black, white, red, green, blue.
PALETTE = hexes_to_lab(["#000000", "#FFFFFF", "#CC0000", "#00AA00", "#0000CC"])


def naive_reduce(colours, weights, palette, n):
    """The rule from CLAUDE.md, written as plainly as possible."""
    active = list(range(len(palette)))

    def match(c):
        d = ciede2000(np.repeat(c[None], len(active), 0), palette[active])
        return active[int(np.argmin(d))]

    assignment = [match(c) for c in colours]
    while True:
        counts = {t: 0 for t in active}
        for a, w in zip(assignment, weights, strict=True):
            counts[a] += w
        used = [t for t in active if counts[t] > 0]
        if len(used) <= n:
            return np.array(assignment), np.array(used)
        loser = min(used, key=lambda t: (counts[t], t))
        active = [t for t in active if t != loser and counts[t] > 0]
        assignment = [match(colours[i]) if a == loser else a for i, a in enumerate(assignment)]


def test_reduce_keeps_n_and_drops_the_rarest() -> None:
    colours = PALETTE.copy()
    weights = np.array([50, 40, 30, 2, 1])
    assignment, kept = reduce_colours(colours, weights, PALETTE, 3)
    assert kept.tolist() == [0, 1, 2]
    assert set(assignment.tolist()) <= {0, 1, 2}


def test_removed_colours_go_to_nearest_remaining() -> None:
    dark_red = rgb_to_lab(np.array([[140, 0, 0]], dtype=np.uint8))
    colours = np.vstack([PALETTE[[0, 1]], dark_red])
    assignment, kept = reduce_colours(colours, np.array([10, 10, 1]), PALETTE, 2)
    assert kept.tolist() == [0, 1]
    assert assignment[2] == 0  # dark red is nearer black than white


def test_reduce_matches_the_plain_rule_on_random_data() -> None:
    rng = np.random.default_rng(11)
    palette = hexes_to_lab([f"#{rng.integers(0, 2**24):06X}" for _ in range(25)])
    colours = rgb_to_lab(rng.integers(0, 256, (300, 3), dtype=np.uint8))
    weights = rng.integers(1, 20, 300)
    for n in (2, 5, 12):
        got = reduce_colours(colours, weights, palette, n)
        want = naive_reduce(colours, weights, palette, n)
        np.testing.assert_array_equal(got[0], want[0])
        np.testing.assert_array_equal(got[1], want[1])


def test_reduce_keeps_fewer_when_image_needs_fewer() -> None:
    _, kept = reduce_colours(PALETTE[:2], np.array([5, 5]), PALETTE, 4)
    assert kept.tolist() == [0, 1]


def test_reduce_rejects_zero() -> None:
    with pytest.raises(ValueError):
        reduce_colours(PALETTE, np.ones(5), PALETTE, 0)


# Tidy and confetti

GRID = np.array(
    [
        [0, 0, 0, 0, 0],
        [0, 1, 0, 0, 0],  # (1,1) is a single isolated stitch of colour 1
        [0, 0, 0, 2, 2],  # (2,3),(2,4) are an isolated pair of colour 2
        [0, 0, 0, 0, 0],
    ]
)


def test_confetti_counts_isolated_singles_only() -> None:
    assert confetti_score(GRID) == 1


def test_confetti_diagonal_neighbours_count_as_connected() -> None:
    assert confetti_score(np.array([[1, 0], [0, 1]])) == 0


def test_confetti_ignores_no_stitch() -> None:
    assert confetti_score(np.array([[NO_STITCH, NO_STITCH], [NO_STITCH, 1]])) == 1


def test_tidy_off_changes_nothing() -> None:
    np.testing.assert_array_equal(tidy(GRID, 0, PALETTE), GRID)


def test_tidy_1_merges_singles_but_not_pairs() -> None:
    out = tidy(GRID, 1, PALETTE)
    assert out[1, 1] == 0
    assert out[2, 3] == 2 and out[2, 4] == 2


def test_tidy_2_also_merges_pairs() -> None:
    out = tidy(GRID, 2, PALETTE)
    assert (out == 0).all()


def test_tidy_leaves_stitch_alone_in_empty_fabric() -> None:
    grid = np.full((3, 3), NO_STITCH)
    grid[1, 1] = 4
    np.testing.assert_array_equal(tidy(grid, 2, PALETTE), grid)


def test_tidy_uses_most_common_neighbour() -> None:
    grid = np.array([[0, 0, 3], [0, 1, 3], [0, 0, 3]])
    assert tidy(grid, 1, PALETTE)[1, 1] == 0  # five 0s against three 3s


def test_tidy_tie_goes_to_closest_colour() -> None:
    # A dark red stray with four black and four white neighbours goes to black.
    palette = hexes_to_lab(["#FFFFFF", "#000000", "#330000"])
    grid = np.array([[0, 0, 0], [1, 2, 1], [1, 1, 0]])
    assert tidy(grid, 1, palette)[1, 1] == 1


def test_tidy_does_not_depend_on_scan_order() -> None:
    grid = np.array([[0, 1, 0, 1, 0]] * 1 + [[0, 0, 0, 0, 0]])
    out = tidy(grid, 1, PALETTE)
    assert (out == 0).all()


def test_tidy_rejects_bad_level() -> None:
    with pytest.raises(ValueError):
        tidy(GRID, 3, PALETTE)
