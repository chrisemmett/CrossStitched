"""Which one thread, not yet owned, would bring a pattern closest to its picture.

A pattern only ever uses threads the stitcher owns; this only answers "what would be worth
buying". Each candidate is judged on its own: the picture is converted again as if that one
thread were in the inventory too, with the same number of colours, and the colour error
(CIEDE2000 between each stitch and the picture, summed) is compared with the error now.
"""

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from app.core.colour import Lab, ciede2000, hexes_to_lab, rgb_to_lab
from app.core.convert import (
    ALPHA_THRESHOLD,
    RGBA,
    ConvertSettings,
    background_mask,
    crop_and_resize,
)
from app.core.dmc import DmcShade
from app.core.reduce import reduce_colours

MAX_COLOUR_BINS = 4096  # the picture's colours are grouped into at most this many
SHORTLIST = 6  # candidates converted in full, after a quick first pass over them all
MIN_IMPROVEMENT = 0.02  # a thread that removes less of the error than this isn't worth a trip


@dataclass(frozen=True, slots=True)
class Suggestion:
    shade: DmcShade
    improvement: float  # the share of the colour error it removes, 0 to 1
    stitches: int  # how many stitches would use it


def picture_colours(rgba: RGBA, settings: ConvertSettings) -> tuple[Lab, NDArray[np.int64]]:
    """The colours of the squares to be stitched, grouped, and how many squares each covers.

    Nearby colours are averaged together (5 bits a channel, or 4 for a very varied picture):
    plenty to rank threads by, and quick however large the grid.
    """
    small = crop_and_resize(rgba, settings.width, settings.crop, settings.height)
    stitched = small[..., 3] >= ALPHA_THRESHOLD
    if settings.background is not None and stitched.any():
        stitched &= ~background_mask(small, settings.background)
    pixels = small[..., :3][stitched].astype(np.int64)
    if len(pixels) == 0:
        return np.empty((0, 3)), np.empty(0, dtype=np.int64)
    for shift in (3, 4, 5):
        key = (pixels[:, 0] >> shift << 16) | (pixels[:, 1] >> shift << 8) | (pixels[:, 2] >> shift)
        _, inverse, counts = np.unique(key, return_inverse=True, return_counts=True)
        if len(counts) <= MAX_COLOUR_BINS:
            break
    means = (
        np.stack(
            [np.bincount(inverse, weights=pixels[:, c], minlength=len(counts)) for c in range(3)],
            axis=1,
        )
        / counts[:, np.newaxis]
    )
    return rgb_to_lab(np.rint(means).astype(np.uint8)), counts.astype(np.int64)


def _error(colours: Lab, weights: NDArray[np.int64], palette: Lab, n: int) -> tuple[float, Lab]:
    """The weighted colour error after reducing to `n` threads, and each colour's distance."""
    assignment, _ = reduce_colours(colours, weights, palette, n)
    distance = ciede2000(colours, palette[assignment])
    return float((weights * distance).sum()), distance


def suggest_threads(
    rgba: RGBA,
    owned: Sequence[DmcShade],
    others: Sequence[DmcShade],
    settings: ConvertSettings,
    top: int = 3,
) -> list[Suggestion]:
    """Up to `top` threads from `others`, best first, each of which would help on its own.

    Dithering and tidying are left out: this compares how well the threads match the
    picture's colours, which is what a new thread changes.
    """
    if not owned or not others:
        return []
    colours, weights = picture_colours(rgba, settings)
    if len(colours) == 0:
        return []
    n = min(settings.colours, len(owned))
    owned_lab = hexes_to_lab([t.hex for t in owned])
    base, distance = _error(colours, weights, owned_lab, n)
    if base <= 0:
        return []

    # First pass: how much closer would each candidate bring the colours it beats?
    other_lab = hexes_to_lab([t.hex for t in others])
    to_other = ciede2000(colours[:, np.newaxis, :], other_lab[np.newaxis, :, :])
    gain = (weights[:, np.newaxis] * np.maximum(distance[:, np.newaxis] - to_other, 0)).sum(axis=0)
    shortlist = [int(i) for i in np.argsort(-gain, kind="stable")[:SHORTLIST] if gain[i] > 0]

    # Second pass: convert again with the candidate added, at the same number of colours.
    found = []
    for i in shortlist:
        palette = np.vstack([owned_lab, other_lab[i : i + 1]])
        assignment, _ = reduce_colours(colours, weights, palette, n)
        error = float((weights * ciede2000(colours, palette[assignment])).sum())
        stitches = int(weights[assignment == len(owned)].sum())
        improvement = (base - error) / base
        if stitches > 0 and improvement >= MIN_IMPROVEMENT:
            found.append(Suggestion(others[i], improvement, stitches))
    found.sort(key=lambda s: -s.improvement)
    return found[:top]
