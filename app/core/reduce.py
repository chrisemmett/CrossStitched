"""Reduce a matched image to N threads, and clean up stray stitches.

All functions are pure: NumPy arrays in, NumPy arrays out.
"""

import numpy as np
from numpy.typing import NDArray
from skimage.measure import label

from app.core.colour import Lab, ciede2000, nearest

NO_STITCH = -1
TIDY_LEVELS = (0, 1, 2)


def reduce_colours(
    colours: Lab,
    weights: NDArray[np.integer],
    palette: Lab,
    n: int,
) -> tuple[NDArray[np.intp], NDArray[np.intp]]:
    """Match colours to the palette, then cut the palette down to at most `n` threads.

    `colours` are the distinct Lab colours in the image and `weights` how many
    stitches each covers. Every colour starts on its nearest thread. While more
    than `n` threads are in use, the one with the fewest stitches is removed and
    its colours re-matched to the nearest remaining thread. Ties go to the
    lowest palette index.

    Returns (assignment, kept): each colour's palette index, and the sorted
    palette indices still in use. Fewer than `n` are kept only when the image
    needs fewer threads than that.
    """
    if n < 1:
        raise ValueError("n must be at least 1")
    weights = np.asarray(weights, dtype=np.int64)
    k = len(palette)
    assignment = nearest(colours, palette)
    counts = np.bincount(assignment, weights=weights, minlength=k).astype(np.int64)
    active = counts > 0  # threads nothing matched can go at once: removing them moves nothing

    while active.sum() > n:
        live = np.flatnonzero(active)
        loser = live[np.argmin(counts[live])]  # argmin picks the lowest index on ties
        active[loser] = False
        moved = np.flatnonzero(assignment == loser)
        remaining = np.flatnonzero(active)
        new = remaining[nearest(colours[moved], palette[remaining])]
        assignment[moved] = new
        np.add.at(counts, new, weights[moved])
        counts[loser] = 0

    return assignment, np.flatnonzero(active)


def _components(grid: NDArray[np.integer]) -> tuple[NDArray[np.intp], NDArray[np.intp]]:
    """Label same-colour regions (8-connected, as stitches touching at corners join up).

    Returns the label grid (0 for no stitch) and the size of each label.
    """
    labels = label(grid, background=NO_STITCH, connectivity=2)
    sizes = np.bincount(labels.ravel())
    sizes[0] = 0
    return labels, sizes


def confetti_score(grid: NDArray[np.integer]) -> int:
    """How many stitches have no neighbour of the same colour, diagonals included."""
    _, sizes = _components(grid)
    return int((sizes == 1).sum())


def tidy(grid: NDArray[np.integer], level: int, palette: Lab) -> NDArray[np.integer]:
    """Merge stray stitches into their surroundings.

    Level 0 does nothing; 1 merges single isolated stitches; 2 also merges
    isolated pairs. A stray takes the most common colour among the stitches
    around it. Ties go to the colour closest to the stray's own (CIEDE2000),
    then the lowest palette index. Strays with no stitched neighbours are left
    alone. Works from a snapshot, so the result does not depend on scan order.
    """
    if level not in TIDY_LEVELS:
        raise ValueError(f"tidy level must be one of {TIDY_LEVELS}")
    grid = np.asarray(grid)
    if level == 0 or grid.size == 0:
        return grid.copy()

    labels, sizes = _components(grid)
    small = np.flatnonzero((sizes >= 1) & (sizes <= level))
    if len(small) == 0:
        return grid.copy()
    is_small = np.zeros(len(sizes), dtype=bool)
    is_small[small] = True

    ys, xs = np.nonzero(is_small[labels])
    padded_grid = np.pad(grid, 1, constant_values=NO_STITCH)
    padded_labels = np.pad(labels, 1, constant_values=0)

    comp_list, colour_list = [], []
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dy == 0 and dx == 0:
                continue
            ny, nx = ys + dy + 1, xs + dx + 1
            n_colour = padded_grid[ny, nx]
            n_label = padded_labels[ny, nx]
            own = labels[ys, xs]
            ok = (n_colour != NO_STITCH) & (n_label != own)
            comp_list.append(own[ok])
            colour_list.append(n_colour[ok])
    comps = np.concatenate(comp_list)
    colours = np.concatenate(colour_list)
    if len(comps) == 0:
        return grid.copy()

    # Count each (component, neighbour colour) pair; a cell next to two stray cells counts twice,
    # which is fine: it borders the component twice.
    pairs, counts = np.unique(np.stack([comps, colours], axis=1), axis=0, return_counts=True)
    comp_ids, cand = pairs[:, 0], pairs[:, 1]

    # The stray's own colour, for tie-breaking by closeness.
    component_colour = np.zeros(len(sizes), dtype=np.int64)
    component_colour[labels[ys, xs]] = grid[ys, xs]
    own_colour = component_colour[comp_ids]
    closeness = ciede2000(palette[own_colour], palette[cand])

    order = np.lexsort((cand, closeness, -counts, comp_ids))
    first = np.ones(len(order), dtype=bool)
    first[1:] = comp_ids[order][1:] != comp_ids[order][:-1]
    winners = order[first]
    replacement = np.full(len(sizes), NO_STITCH, dtype=np.int64)
    replacement[comp_ids[winners]] = cand[winners]

    out = grid.copy()
    new = replacement[labels[ys, xs]]
    has_new = new != NO_STITCH
    out[ys[has_new], xs[has_new]] = new[has_new]
    return out
