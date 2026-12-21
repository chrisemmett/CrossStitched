"""Colour conversion and CIEDE2000 matching.

Matching is exact CIEDE2000, never RGB or plain Lab distance, but fast enough
for a 200 x 200 grid against all 454 DMC shades. The trick is a lower bound:

    CIEDE2000 >= |L1 - L2| / SL_MAX

The (dC/SC)^2 + (dH/SH)^2 + RT * (dC/SC) * (dH/SH) part of the formula is never
negative because |RT| <= 2, and SL never exceeds SL_MAX. So once a colour has a
candidate at distance d, no thread whose lightness differs by more than
d * SL_MAX can beat it, and only a narrow band of threads sorted by lightness
needs the full formula.

Large jobs are split into chunks matched on several threads at once. NumPy
releases the GIL for the heavy array work, so this scales with CPU cores, and
the result is the same as matching the chunks one after another.
"""

import math
import os
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from numpy.typing import NDArray
from skimage.color import deltaE_ciede2000, rgb2lab

# SL = 1 + 0.015 (L - 50)^2 / sqrt(20 + (L - 50)^2) is largest at L = 0 or 100.
SL_MAX = 1 + 0.015 * 2500 / math.sqrt(2520)
_SHORTLIST = 4
_CHUNK = 8192
_WORKERS = max(1, min(4, os.cpu_count() or 1))
_pool: ThreadPoolExecutor | None = None

Lab = NDArray[np.float64]


def hex_to_rgb(value: str) -> tuple[int, int, int]:
    """'#A1B2C3' to (161, 178, 195)."""
    h = value.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def rgb_to_lab(rgb: NDArray[np.uint8]) -> Lab:
    """Convert uint8 RGB values, any shape ending in 3, to CIELAB (D65)."""
    rgb = np.asarray(rgb, dtype=np.uint8)
    flat = rgb.reshape(-1, 3)
    lab = rgb2lab(flat[np.newaxis].astype(np.float64) / 255.0)[0]
    return lab.reshape((*rgb.shape[:-1], 3))


def hexes_to_lab(hexes: Sequence[str]) -> Lab:
    """Lab values for a list of '#RRGGBB' colours, shape (n, 3)."""
    if not hexes:
        return np.empty((0, 3))
    return rgb_to_lab(np.array([hex_to_rgb(h) for h in hexes], dtype=np.uint8))


def ciede2000(lab1: Lab, lab2: Lab) -> NDArray[np.float64]:
    """CIEDE2000 between Lab arrays that broadcast together."""
    return deltaE_ciede2000(lab1, lab2)


def nearest(colours: Lab, palette: Lab) -> NDArray[np.intp]:
    """Index of the palette entry with the smallest CIEDE2000 distance to each colour.

    `colours` is (n, 3) and `palette` is (k, 3), both Lab. Ties go to the lowest
    palette index. The answer is identical to a brute-force search.
    """
    colours = np.asarray(colours, dtype=np.float64).reshape(-1, 3)
    palette = np.asarray(palette, dtype=np.float64).reshape(-1, 3)
    if len(palette) == 0:
        raise ValueError("Cannot match colours against an empty palette.")
    out = np.empty(len(colours), dtype=np.intp)
    if len(palette) <= 2 * _SHORTLIST:
        for start in range(0, len(colours), _CHUNK):
            block = colours[start : start + _CHUNK]
            d = ciede2000(block[:, np.newaxis, :], palette[np.newaxis, :, :])
            out[start : start + len(block)] = d.argmin(axis=1)
        return out

    order = np.argsort(palette[:, 0], kind="stable")
    sorted_pal = palette[order]
    sorted_l = sorted_pal[:, 0]
    pal_sq = (sorted_pal**2).sum(axis=1)
    starts = range(0, len(colours), _CHUNK)

    def match(start: int) -> NDArray[np.intp]:
        return _nearest_block(colours[start : start + _CHUNK], sorted_pal, sorted_l, pal_sq)

    if len(starts) > 1 and _WORKERS > 1:
        results = list(_executor().map(match, starts))
    else:
        results = [match(start) for start in starts]
    for start, best in zip(starts, results, strict=True):
        out[start : start + len(best)] = order[best]
    return out


def _executor() -> ThreadPoolExecutor:
    """One shared pool for matching, created on first use."""
    global _pool
    if _pool is None:
        _pool = ThreadPoolExecutor(max_workers=_WORKERS, thread_name_prefix="match")
    return _pool


def _nearest_block(
    block: Lab, sorted_pal: Lab, sorted_l: NDArray[np.float64], pal_sq: NDArray[np.float64]
) -> NDArray[np.intp]:
    """Nearest entry in an L-sorted palette, for one chunk of colours."""
    n = len(block)
    rows = np.arange(n)

    # 1. A cheap shortlist by plain Lab distance gives each colour an upper bound.
    d2 = (block**2).sum(axis=1)[:, np.newaxis] + pal_sq[np.newaxis, :] - 2 * block @ sorted_pal.T
    short = np.argpartition(d2, _SHORTLIST, axis=1)[:, :_SHORTLIST]
    de = ciede2000(np.repeat(block, _SHORTLIST, axis=0), sorted_pal[short.ravel()]).reshape(
        n, _SHORTLIST
    )
    # Lowest distance, then lowest palette position, so ties are deterministic.
    pick = np.lexsort((short, de), axis=1)[:, 0]
    best = short[rows, pick]
    best_d = de[rows, pick]

    # 2. Only threads within the lightness band can do better: check them all exactly.
    reach = best_d * SL_MAX + 1e-9
    lo = np.searchsorted(sorted_l, block[:, 0] - reach, side="left")
    hi = np.searchsorted(sorted_l, block[:, 0] + reach, side="right")
    lengths = hi - lo
    total = int(lengths.sum())
    if total == 0:
        return best
    pix = np.repeat(rows, lengths)
    offsets = np.arange(total) - np.repeat(np.cumsum(lengths) - lengths, lengths)
    cand = np.repeat(lo, lengths) + offsets
    # Tighter bound per pair, using this pair's own SL rather than SL_MAX.
    l1, l2 = block[pix, 0], sorted_l[cand]
    t = ((l1 + l2) / 2 - 50) ** 2
    bound = np.abs(l1 - l2) / (1 + 0.015 * t / np.sqrt(20 + t))
    keep = bound <= best_d[pix] + 1e-9
    pix, cand = pix[keep], cand[keep]
    d = ciede2000(block[pix], sorted_pal[cand])

    # 3. Only pairs that beat the shortlist winner matter (ties to the lower position).
    better = (d < best_d[pix]) | ((d == best_d[pix]) & (cand < best[pix]))
    pix, cand, d = pix[better], cand[better], d[better]
    if len(pix):
        order = np.lexsort((cand, d, pix))
        first = np.ones(len(order), dtype=bool)
        first[1:] = pix[order][1:] != pix[order][:-1]
        winners = order[first]
        best[pix[winners]] = cand[winners]
    return best
