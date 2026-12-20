"""Thread use across every kind of stitch, for the key and skein estimates (epic #13)."""

from dataclasses import replace

import pytest

from app.core.pattern import (
    BackStitch,
    HalfStitch,
    Knot,
    QuarterStitch,
    Strands,
    ThreeQuarterStitch,
)
from app.core.usage import back_length, back_stitches, thread_use
from tests.test_pdf import make_pattern


@pytest.mark.parametrize(
    ("points", "stitches"),
    [
        ([(0, 0), (3, 0)], 3),
        ([(0, 0), (2, 2)], 2),
        ([(0, 0), (0.5, 0.5)], 1),
        ([(0, 0), (3, 0), (3, 2.5)], 6),
    ],
)
def test_backstitch_counts_one_stitch_per_square(points, stitches: int) -> None:
    assert back_stitches(points) == stitches


def test_backstitch_length() -> None:
    assert back_length([(0, 0), (3, 4), (3, 6)]) == pytest.approx(7)


def test_full_stitches_only_match_the_plain_count() -> None:
    p = make_pattern(10, 10, 3)
    use = thread_use(p)
    assert sum(u.full for u in use) == 99
    assert all(u.equivalent == u.full == u.stitches for u in use)


def test_every_kind_of_stitch_counts_and_scales_by_strands() -> None:
    p = replace(
        make_pattern(10, 10, 2),
        strands=Strands(full=2, partial=2, back=1, knot=2),
        half=[HalfStitch(0, 0, 1, "/")],
        quarter=[QuarterStitch(1, 0, 1, "tl", strands=4)],
        three_quarter=[ThreeQuarterStitch(2, 0, 1, "/", "tl")],
        back=[BackStitch(1, [(0, 0), (4, 0)])],
        knot=[Knot(5, 5, 1, 2), Knot(6, 5, 7, 2)],  # an unknown thread is skipped, not fatal
    )
    before = thread_use(make_pattern(10, 10, 2))[1]
    u = thread_use(p)[1]
    assert (u.partial, u.back, u.knots) == (3, 4, 1)
    assert u.stitches == before.full + 3 + 4 + 1
    # half 0.5 + quarter 0.25 at 4 strands (0.5) + three-quarter 0.75
    # + backstitch 4 squares x 0.5 at 1 strand (1.0) + knot 1.0
    assert u.equivalent - before.equivalent == pytest.approx(0.5 + 0.5 + 0.75 + 1.0 + 1.0)


def test_more_strands_on_full_stitches_needs_more_skeins() -> None:
    p = make_pattern(40, 40, 1)
    two = thread_use(p)[0]
    three = thread_use(replace(p, strands=Strands(full=3)))[0]
    assert three.equivalent == pytest.approx(two.equivalent * 1.5)
    assert two.skeins(1600) == 1
    assert three.skeins(1600) == 2


def test_preview_fills_partial_cells_with_the_biggest_stitch() -> None:
    from app.core.usage import preview_grid

    p = make_pattern(5, 5, 3)
    p.full[1, 1] = p.full[1, 2] = -1
    p = replace(
        p,
        quarter=[QuarterStitch(1, 1, 0, "tl"), QuarterStitch(2, 1, 0, "tl")],
        three_quarter=[ThreeQuarterStitch(1, 1, 2, "/", "tl")],
        half=[HalfStitch(9, 9, 1, "/")],  # off the grid: ignored
    )
    grid = preview_grid(p)
    assert (grid[1, 1], grid[1, 2]) == (2, 0)
    assert p.full[1, 1] == -1  # the pattern itself is untouched
