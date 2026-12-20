"""Floyd-Steinberg dithering in CIELAB, matched with CIEDE2000.

Classic Floyd-Steinberg works pixel by pixel in reading order, which is slow
in Python. Pixel (x, y) only receives error from (x - 1, y), (x - 1, y - 1),
(x, y - 1) and (x + 1, y - 1). Each of those has a smaller x + 2y, so every
pixel on the same line x + 2y = t can be handled together, giving the same
result as reading order in about width + 2 * height vectorised steps.
"""

import numpy as np
from numpy.typing import NDArray

from app.core.colour import Lab, ciede2000
from app.core.reduce import NO_STITCH

# (dy, dx, weight): right, down-left, down, down-right.
_SPREAD = ((0, 1, 7 / 16), (1, -1, 3 / 16), (1, 0, 5 / 16), (1, 1, 1 / 16))


def dither(image: Lab, stitched: NDArray[np.bool_], palette: Lab) -> NDArray[np.int64]:
    """Map each stitched cell of an (h, w, 3) Lab image to a palette index, with dithering.

    Cells where `stitched` is False become NO_STITCH and neither take nor pass on error.
    """
    h, w = stitched.shape
    work = np.array(image, dtype=np.float64, copy=True)
    out = np.full((h, w), NO_STITCH, dtype=np.int64)
    if len(palette) == 0:
        return out

    for t in range(w + 2 * (h - 1)):
        y = np.arange(max(0, -(-(t - w + 1) // 2)), min(h - 1, t // 2) + 1)
        x = t - 2 * y
        keep = stitched[y, x]
        y, x = y[keep], x[keep]
        if len(y) == 0:
            continue
        current = work[y, x]
        current[:, 0] = np.clip(current[:, 0], 0, 100)
        d = ciede2000(current[:, np.newaxis, :], palette[np.newaxis, :, :])
        choice = d.argmin(axis=1)
        out[y, x] = choice
        error = current - palette[choice]
        for dy, dx, weight in _SPREAD:
            ny, nx = y + dy, x + dx
            inside = (ny < h) & (nx >= 0) & (nx < w)
            work[ny[inside], nx[inside]] += weight * error[inside]
    return out
