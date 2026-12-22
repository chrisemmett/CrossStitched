"""A picture of the pattern as it will look stitched: thread crosses on woven fabric.

Each kind of stitch is drawn once as a small tile, `scale` pixels to the square: how much
of each pixel the thread covers, and how light or dark it is there (a strand is round, so
it is brightest along its middle). The tiles are then laid over the fabric in the stitches'
colours. Backstitch and knots, which don't sit in one square, are drawn the same way over
the squares they cross.
"""

import io
import math
from functools import cache
from itertools import pairwise

import numpy as np
from numpy.typing import NDArray
from PIL import Image

from app.core.colour import hex_to_rgb
from app.core.pattern import Pattern
from app.core.reduce import NO_STITCH

MIN_SCALE, MAX_SCALE = 3, 16
DEFAULT_MAX_SIDE = 3200  # pixels on the long edge, at most
BAND_ROWS = 24  # stitch rows composed at a time, to keep memory steady on big patterns

Tile = tuple[NDArray[np.float32], NDArray[np.float32]]  # (cover 0 to 1, lightness multiplier)
Point = tuple[float, float]

CORNERS: dict[str, Point] = {"tl": (0.0, 0.0), "tr": (1.0, 0.0), "bl": (0.0, 1.0), "br": (1.0, 1.0)}
LEGS: dict[str, tuple[Point, Point]] = {
    "\\": ((0.0, 0.0), (1.0, 1.0)),
    "/": ((0.0, 1.0), (1.0, 0.0)),
}
CENTRE: Point = (0.5, 0.5)


def scale_for(width: int, height: int, max_side: int = DEFAULT_MAX_SIDE) -> int:
    """Pixels per stitch: as large as fits `max_side`, within sensible limits."""
    return max(MIN_SCALE, min(MAX_SCALE, max_side // max(width, height, 1)))


def thread_radius(strands: int) -> float:
    """Half the width of a leg, in squares: two strands cover the square, six bulge."""
    return min(0.36, 0.15 + 0.055 * strands)


def _strand(xs: NDArray, ys: NDArray, a: Point, b: Point, radius: float, scale: float) -> Tile:
    """One length of thread from `a` to `b` (in squares) sampled at pixel centres `xs`, `ys`."""
    ax, ay = a
    dx, dy = b[0] - ax, b[1] - ay
    length = math.hypot(dx, dy) or 1.0
    along = np.clip(((xs - ax) * dx + (ys - ay) * dy) / length**2, 0, 1)
    distance = np.hypot(xs - (ax + along * dx), ys - (ay + along * dy))
    cover = np.clip((radius - distance) * scale + 0.5, 0, 1)
    across = np.clip(distance / radius, 0, 1)
    # Round in section, with a faint twist along its length.
    light = 0.74 + 0.36 * (1 - across**2) + 0.035 * np.sin(along * length * 2 * math.pi * 3.2)
    return cover.astype(np.float32), light.astype(np.float32)


def _over(under: Tile, top: Tile, shadow: float = 0.22) -> Tile:
    """`top` laid over `under`, which is shaded a little where the top thread passes."""
    cover_u, light_u = under
    cover_t, light_t = top
    cover = 1 - (1 - cover_u) * (1 - cover_t)
    light = light_u * (1 - shadow * np.clip(cover_t * 2, 0, 1)) * (1 - cover_t) + light_t * cover_t
    return cover, light


def _inset(a: Point, b: Point, by: float) -> tuple[Point, Point]:
    """The segment shortened at both ends, so a leg's round end tucks into its hole."""
    length = math.hypot(b[0] - a[0], b[1] - a[1]) or 1.0
    ux, uy = (b[0] - a[0]) / length * by, (b[1] - a[1]) / length * by
    return (a[0] + ux, a[1] + uy), (b[0] - ux, b[1] - uy)


def _grid(scale: int) -> tuple[NDArray, NDArray]:
    centres = (np.arange(scale) + 0.5) / scale
    return np.meshgrid(centres, centres)


@cache
def stitch_tile(scale: int, kind: str, direction: str, corner: str, strands: int) -> Tile:
    """The tile for a stitch in one square. `kind` is full, half, quarter or threeQuarter."""
    xs, ys = _grid(scale)
    radius = thread_radius(strands)

    def leg(a: Point, b: Point) -> Tile:
        return _strand(xs, ys, *_inset(a, b, radius * 0.6), radius, scale)

    if kind == "full":
        return _over(leg(*LEGS["\\"]), leg(*LEGS["/"]))
    if kind == "half":
        return leg(*LEGS[direction])
    short = _strand(xs, ys, _inset(CORNERS[corner], CENTRE, radius * 0.6)[0], CENTRE, radius, scale)
    if kind == "quarter":
        return short
    return _over(short, leg(*LEGS[direction]))


@cache
def fabric_tile(scale: int) -> NDArray[np.float32]:
    """Aida, one square of it, as a lightness multiplier: a soft weave with a hole at each
    corner, where the needle goes."""
    xs, ys = _grid(scale)
    weave = 0.975 + 0.025 * np.cos(xs * 4 * math.pi) * np.cos(ys * 4 * math.pi)
    corner = np.hypot(np.minimum(xs, 1 - xs), np.minimum(ys, 1 - ys))
    hole = np.clip((0.1 - corner) * scale * 0.9 + 0.5, 0, 1)
    return (weave * (1 - 0.26 * hole)).astype(np.float32)


def _blend(out: NDArray[np.uint8], y0: int, x0: int, tile: Tile, rgb: NDArray[np.float32]) -> None:
    """Lay one tile over the picture at pixel (x0, y0), clipped to the picture."""
    cover, light = tile
    th, tw = cover.shape
    ya, xa = max(y0, 0), max(x0, 0)
    yb, xb = min(y0 + th, out.shape[0]), min(x0 + tw, out.shape[1])
    if ya >= yb or xa >= xb:
        return
    c = cover[ya - y0 : yb - y0, xa - x0 : xb - x0, np.newaxis]
    shade = light[ya - y0 : yb - y0, xa - x0 : xb - x0, np.newaxis]
    under = out[ya:yb, xa:xb].astype(np.float32)
    out[ya:yb, xa:xb] = np.clip(under * (1 - c) + rgb * shade * c, 0, 255).astype(np.uint8)


def _patch(a: Point, b: Point, reach: float, scale: int) -> tuple[int, int, NDArray, NDArray]:
    """Pixel centres, in squares, of the box around a segment plus `reach` squares each way."""
    x0 = math.floor((min(a[0], b[0]) - reach) * scale)
    y0 = math.floor((min(a[1], b[1]) - reach) * scale)
    x1 = math.ceil((max(a[0], b[0]) + reach) * scale)
    y1 = math.ceil((max(a[1], b[1]) + reach) * scale)
    xs, ys = np.meshgrid((np.arange(x0, x1) + 0.5) / scale, (np.arange(y0, y1) + 0.5) / scale)
    return x0, y0, xs, ys


def render_realistic(
    pattern: Pattern,
    *,
    scale: int | None = None,
    margin: int = 0,
    max_side: int = DEFAULT_MAX_SIDE,
) -> NDArray[np.uint8]:
    """The stitched pattern as an RGB image, `scale` pixels per stitch, with `margin` squares
    of bare fabric all round. Stitches that name a thread outside the palette are skipped.
    """
    h, w = pattern.height + 2 * margin, pattern.width + 2 * margin
    s = scale or scale_for(w, h, max_side)
    n = len(pattern.palette)
    colours = np.array(
        [hex_to_rgb(t.hex) for t in pattern.palette] or [(0, 0, 0)], dtype=np.float32
    )
    fabric = np.array(hex_to_rgb(pattern.fabric.colour), dtype=np.float32)
    grid = np.full((h, w), NO_STITCH, dtype=np.int16)
    grid[margin : margin + pattern.height, margin : margin + pattern.width] = pattern.full

    ground = fabric_tile(s)[..., np.newaxis] * fabric  # one square of fabric, (s, s, 3)
    cover, light = stitch_tile(s, "full", "/", "tl", pattern.strands.full)
    out = np.empty((h * s, w * s, 3), dtype=np.uint8)
    for top in range(0, h, BAND_ROWS):
        band = grid[top : top + BAND_ROWS]
        rows = band.shape[0]
        stitched = np.repeat(np.repeat(band >= 0, s, axis=0), s, axis=1)[..., np.newaxis]
        thread = np.repeat(np.repeat(colours[np.maximum(band, 0)], s, axis=0), s, axis=1)
        c = np.tile(cover, (rows, w))[..., np.newaxis] * stitched
        shade = np.tile(light, (rows, w))[..., np.newaxis]
        pixels = np.tile(ground, (rows, w, 1)) * (1 - c) + thread * shade * c
        out[top * s : (top + rows) * s] = np.clip(pixels, 0, 255).astype(np.uint8)

    def colour(t: int) -> NDArray[np.float32] | None:
        return colours[t] if 0 <= t < n else None

    partials = (
        [("quarter", st, "/", st.corner) for st in pattern.quarter]
        + [("half", st, st.dir, "tl") for st in pattern.half]
        + [("threeQuarter", st, st.dir, st.corner) for st in pattern.three_quarter]
    )
    for kind, st, direction, corner in partials:
        rgb = colour(st.t)
        if rgb is None or not (0 <= st.x < pattern.width and 0 <= st.y < pattern.height):
            continue
        tile = stitch_tile(s, kind, direction, corner, st.strands or pattern.strands.partial)
        _blend(out, (st.y + margin) * s, (st.x + margin) * s, tile, rgb)

    for line in pattern.back:
        rgb = colour(line.t)
        if rgb is None:
            continue
        radius = 0.05 + 0.025 * (line.strands or pattern.strands.back)
        points = [(x + margin, y + margin) for x, y in line.points]
        for a, b in pairwise(points):
            x0, y0, xs, ys = _patch(a, b, radius + 1 / s, s)
            _blend(out, y0, x0, _strand(xs, ys, a, b, radius, s), rgb)

    for knot in pattern.knot:
        rgb = colour(knot.t)
        if rgb is None:
            continue
        radius = 0.15 + 0.03 * knot.wraps
        centre = (knot.x + margin, knot.y + margin)
        x0, y0, xs, ys = _patch(centre, centre, radius + 1 / s, s)
        distance = np.hypot(xs - centre[0], ys - centre[1])
        cover_k = np.clip((radius - distance) * s + 0.5, 0, 1).astype(np.float32)
        # A bead of thread: lit from the top left.
        glint = np.hypot(xs - centre[0] + radius * 0.3, ys - centre[1] + radius * 0.3) / radius
        light_k = (1.18 - 0.42 * np.clip(glint, 0, 1.4)).astype(np.float32)
        _blend(out, y0, x0, (cover_k, light_k), rgb)
    return out


def png_bytes(rgb: NDArray[np.uint8]) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(rgb, mode="RGB").save(buf, "PNG", compress_level=6)
    return buf.getvalue()
