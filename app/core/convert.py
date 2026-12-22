"""The conversion pipeline: image in, stitch grid and palette out.

Steps: crop, resize with area averaging (one pixel becomes one stitch), convert
to CIELAB, match to the owned threads with CIEDE2000, reduce to N threads,
optionally dither, optionally tidy stray stitches.
"""

import io
import warnings
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from numpy.typing import NDArray
from PIL import Image, ImageOps
from skimage.measure import label

from app.core.colour import ciede2000, hexes_to_lab, rgb_to_lab
from app.core.dither import dither
from app.core.dmc import DmcShade
from app.core.inventory import dmc_sort_key
from app.core.reduce import NO_STITCH, TIDY_LEVELS, confetti_score, reduce_colours, tidy

MIN_WIDTH, MAX_WIDTH = 20, 400
MIN_COLOURS, MAX_COLOURS = 2, 60
ALPHA_THRESHOLD = 128  # cells less than half opaque become "no stitch"
MIN_TOLERANCE, MAX_TOLERANCE, DEFAULT_TOLERANCE = 1, 50, 12
MAX_BACKGROUND_POINTS = 12

RGBA = NDArray[np.uint8]


@dataclass(frozen=True, slots=True)
class Crop:
    """A rectangle in source pixels: left and top inclusive, right and bottom exclusive."""

    left: int
    top: int
    right: int
    bottom: int


@dataclass(frozen=True, slots=True)
class Background:
    """The backdrop to leave unstitched: where it was clicked, as fractions (0 to 1) of the
    cropped picture, and how far a square's colour may be from the clicked one (CIEDE2000)
    and still count as backdrop. Each click removes the squares joined to it."""

    points: tuple[tuple[float, float], ...]
    tolerance: float = DEFAULT_TOLERANCE

    def __post_init__(self) -> None:
        if not 1 <= len(self.points) <= MAX_BACKGROUND_POINTS:
            raise ValueError(f"Pick the background in 1 to {MAX_BACKGROUND_POINTS} places.")
        if any(not (0 <= x <= 1 and 0 <= y <= 1) for x, y in self.points):
            raise ValueError("A background point must lie inside the picture.")
        if not MIN_TOLERANCE <= self.tolerance <= MAX_TOLERANCE:
            raise ValueError(f"Background tolerance must be {MIN_TOLERANCE} to {MAX_TOLERANCE}.")

    def as_dict(self) -> dict[str, Any]:
        """As `settings.background` in a .stitch.json file."""
        return {
            "points": [[round(x, 4), round(y, 4)] for x, y in self.points],
            "tolerance": self.tolerance,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Background":
        return cls(tuple((float(x), float(y)) for x, y in raw["points"]), raw["tolerance"])


@dataclass(frozen=True, slots=True)
class ConvertSettings:
    width: int = 100
    colours: int = 20
    tidy: int = 0
    dither: bool = False
    crop: Crop | None = None
    height: int | None = None  # set only when re-converting, so the grid keeps its exact size
    background: Background | None = None

    def __post_init__(self) -> None:
        if not MIN_WIDTH <= self.width <= MAX_WIDTH:
            raise ValueError(f"Grid width must be {MIN_WIDTH} to {MAX_WIDTH} stitches.")
        if not MIN_COLOURS <= self.colours <= MAX_COLOURS:
            raise ValueError(f"Colours must be {MIN_COLOURS} to {MAX_COLOURS}.")
        if self.tidy not in TIDY_LEVELS:
            raise ValueError("Tidy must be off, 1 or 2.")
        if self.height is not None and not 1 <= self.height <= 4 * MAX_WIDTH:
            raise ValueError("Grid height is out of range.")


@dataclass(frozen=True, slots=True)
class ConversionResult:
    """`grid` holds palette indices, or NO_STITCH (-1). `counts[i]` is stitches of palette[i]."""

    grid: NDArray[np.int16]
    palette: list[DmcShade]
    counts: list[int]
    confetti: int
    notes: list[str] = field(default_factory=list)

    @property
    def height(self) -> int:
        return int(self.grid.shape[0])

    @property
    def width(self) -> int:
        return int(self.grid.shape[1])


def load_image(data: bytes, max_side: int | None = None) -> RGBA:
    """Decode image bytes to an (h, w, 4) uint8 RGBA array, upright per its EXIF orientation.

    With `max_side`, the picture is shrunk to fit (alpha premultiplied, so
    transparent areas don't darken edges). Raises ValueError for anything
    that isn't a readable image, including suspiciously huge ones.
    """
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as im:
                if max_side is not None:
                    im.draft("RGB", (max_side, max_side))  # fast JPEG decode at reduced size
                upright = ImageOps.exif_transpose(im)
                rgba = upright.convert("RGBA")
    except (Image.DecompressionBombWarning, Image.DecompressionBombError) as e:
        raise ValueError("That picture is too large to open safely.") from e
    except (OSError, SyntaxError, ValueError) as e:
        raise ValueError(
            "That file isn't a picture this app can read. Try saving it as JPEG or PNG."
        ) from e
    if max_side is not None and max(rgba.size) > max_side:
        premultiplied = rgba.convert("RGBa")
        premultiplied.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        rgba = premultiplied.convert("RGBA")
    return np.asarray(rgba, dtype=np.uint8).copy()


def grid_size(source_width: int, source_height: int, width: int) -> tuple[int, int]:
    """(width, height) in stitches: height = width x aspect ratio, rounded, at least 1."""
    return width, max(1, round(width * source_height / source_width))


def crop_and_resize(
    rgba: RGBA, width: int, crop: Crop | None = None, height: int | None = None
) -> RGBA:
    """Crop, then shrink to `width` stitches wide with a box filter (area averaging).

    Colours are averaged premultiplied by alpha, so transparent pixels don't
    darken the cells they share with opaque ones.
    """
    if rgba.ndim != 3 or rgba.shape[2] != 4:
        raise ValueError("Expected an RGBA image array of shape (height, width, 4).")
    h, w = rgba.shape[:2]
    if crop is not None:
        if not (0 <= crop.left < crop.right <= w and 0 <= crop.top < crop.bottom <= h):
            raise ValueError("The crop must lie inside the picture.")
        rgba = rgba[crop.top : crop.bottom, crop.left : crop.right]
        h, w = rgba.shape[:2]
    size = (width, height) if height is not None else grid_size(w, h, width)
    image = Image.fromarray(np.ascontiguousarray(rgba), mode="RGBA").convert("RGBa")
    return np.asarray(image.resize(size, Image.Resampling.BOX).convert("RGBA"), dtype=np.uint8)


def background_mask(small: RGBA, background: Background) -> NDArray[np.bool_]:
    """Which squares of a grid-sized picture are backdrop: for each point, the squares joined
    to it (edge to edge) whose colour is within the tolerance of the square clicked."""
    h, w = small.shape[:2]
    opaque = small[..., 3] >= ALPHA_THRESHOLD
    lab = rgb_to_lab(small[..., :3])
    mask = np.zeros((h, w), dtype=bool)
    for fx, fy in background.points:
        x, y = min(int(fx * w), w - 1), min(int(fy * h), h - 1)
        if not opaque[y, x] or mask[y, x]:
            continue
        clicked = np.broadcast_to(lab[y, x], lab.shape)
        close = opaque & (ciede2000(lab, clicked) <= background.tolerance)
        regions = label(close, connectivity=1)
        mask |= regions == regions[y, x]
    return mask


def convert(rgba: RGBA, threads: Sequence[DmcShade], settings: ConvertSettings) -> ConversionResult:
    """Turn an RGBA image into a stitch grid using only `threads` (the inventory).

    `threads` must already carry the user's colour overrides.
    """
    if not threads:
        raise ValueError("Add some threads to your inventory first.")
    threads = sorted(threads, key=lambda t: dmc_sort_key(t.dmc))
    notes: list[str] = []

    n = settings.colours
    if n > len(threads):
        n = len(threads)
        notes.append(
            f"You asked for {settings.colours} colours but have {len(threads)} threads, "
            f"so the pattern uses at most {n}."
        )

    small = crop_and_resize(rgba, settings.width, settings.crop, settings.height)
    stitched = small[..., 3] >= ALPHA_THRESHOLD
    h, w = stitched.shape
    if settings.background is not None and stitched.any():
        stitched &= ~background_mask(small, settings.background)
        if not stitched.any():
            notes.append("Everything counted as background, so there is nothing to stitch.")
            return ConversionResult(np.full((h, w), NO_STITCH, np.int16), [], [], 0, notes)
    if not stitched.any():
        notes.append("The picture is fully transparent, so there is nothing to stitch.")
        return ConversionResult(np.full((h, w), NO_STITCH, np.int16), [], [], 0, notes)

    pixels = small[..., :3][stitched]
    unique, inverse, weights = np.unique(pixels, axis=0, return_inverse=True, return_counts=True)
    unique_lab = rgb_to_lab(unique)
    palette_lab = hexes_to_lab([t.hex for t in threads])

    assignment, kept = reduce_colours(unique_lab, weights, palette_lab, n)

    if settings.dither:
        image_lab = np.zeros((h, w, 3))
        image_lab[stitched] = unique_lab[inverse.ravel()]
        local = dither(image_lab, stitched, palette_lab[kept])
        grid = np.where(local == NO_STITCH, NO_STITCH, kept[np.maximum(local, 0)])
    else:
        grid = np.full((h, w), NO_STITCH, dtype=np.int64)
        grid[stitched] = assignment[inverse.ravel()]

    grid = tidy(grid, settings.tidy, palette_lab)

    # Compact the palette to the threads actually used, in shade-card order.
    used = np.unique(grid[grid != NO_STITCH])
    remap = np.full(len(threads), NO_STITCH, dtype=np.int64)
    remap[used] = np.arange(len(used))
    final = np.where(grid == NO_STITCH, NO_STITCH, remap[np.maximum(grid, 0)]).astype(np.int16)
    counts = np.bincount(final[final != NO_STITCH], minlength=len(used))

    if len(used) < n:
        notes.append(f"This picture only needed {len(used)} colours.")

    return ConversionResult(
        grid=final,
        palette=[threads[i] for i in used],
        counts=[int(c) for c in counts],
        confetti=confetti_score(final),
        notes=notes,
    )


def place_in_frame(
    result: ConversionResult, frame: tuple[int, int, int, int], width: int, height: int
) -> ConversionResult:
    """A conversion of a picture that sits at `frame` (x, y, width, height, in stitches) on a
    `width` × `height` grid, as after the canvas was resized: the converted grid is moved
    there, anything off the grid is dropped and squares outside the picture stay empty.
    Threads left with no stitches are dropped from the palette.
    """
    fx, fy, fw, fh = frame
    if result.grid.shape != (fh, fw):
        raise ValueError("The conversion is not the size of the picture's frame.")
    grid = np.full((height, width), NO_STITCH, dtype=np.int16)
    x0, y0 = max(fx, 0), max(fy, 0)
    x1, y1 = min(fx + fw, width), min(fy + fh, height)
    if x1 > x0 and y1 > y0:
        grid[y0:y1, x0:x1] = result.grid[y0 - fy : y1 - fy, x0 - fx : x1 - fx]
    used = np.unique(grid[grid != NO_STITCH])
    remap = np.full(max(len(result.palette), 1), NO_STITCH, dtype=np.int64)
    remap[used] = np.arange(len(used))
    grid = np.where(grid == NO_STITCH, NO_STITCH, remap[np.maximum(grid, 0)]).astype(np.int16)
    counts = np.bincount(grid[grid != NO_STITCH], minlength=len(used))
    return ConversionResult(
        grid=grid,
        palette=[result.palette[i] for i in used],
        counts=[int(c) for c in counts],
        confetti=confetti_score(grid),
        notes=result.notes,
    )
