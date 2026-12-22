"""Pure helpers for showing a pattern before it is stitched."""

import base64
import io
import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from PIL import Image

from app.core.colour import hex_to_rgb
from app.core.reduce import NO_STITCH

CM_PER_INCH = 2.54
# Stitches per chart page at the default (medium, 3 mm) cell size on A4, and the rows and
# columns each page repeats from its neighbour. Kept in step with app/export/pdf.py (a test
# checks they agree).
PAGE_STITCHES_WIDE, PAGE_STITCHES_HIGH = 61, 85
PAGE_OVERLAP = 2
WIDE_GRID_WARNING = 300


def render_grid(
    full: NDArray[np.integer], palette_hex: Sequence[str], fabric_hex: str
) -> NDArray[np.uint8]:
    """One RGB pixel per stitch: the thread colour, or the fabric where there is no stitch."""
    colours = np.array([hex_to_rgb(h) for h in (*palette_hex, fabric_hex)], dtype=np.uint8)
    # NO_STITCH (-1) indexes the last row: the fabric.
    index = np.where(full == NO_STITCH, len(palette_hex), full)
    return colours[index]


def render_grid_clear(full: NDArray[np.integer], palette_hex: Sequence[str]) -> NDArray[np.uint8]:
    """One RGBA pixel per stitch, see-through where there is no stitch."""
    rgba = np.zeros((*full.shape, 4), dtype=np.uint8)
    rgba[..., :3] = render_grid(full, palette_hex, "#000000")
    rgba[..., 3] = np.where(full == NO_STITCH, 0, 255)
    return rgba


@dataclass(frozen=True, slots=True)
class FinishedSize:
    width_in: float
    height_in: float

    @property
    def width_cm(self) -> float:
        return self.width_in * CM_PER_INCH

    @property
    def height_cm(self) -> float:
        return self.height_in * CM_PER_INCH

    def describe(self) -> str:
        """For example '17.9 × 12.0 cm (7.1 × 4.7 in)'."""
        return (
            f"{self.width_cm:.1f} × {self.height_cm:.1f} cm "
            f"({self.width_in:.1f} × {self.height_in:.1f} in)"
        )


def finished_size(width: int, height: int, fabric_count: float) -> FinishedSize:
    """Stitches ÷ fabric count = inches."""
    if fabric_count <= 0:
        raise ValueError("Fabric count must be positive.")
    return FinishedSize(width / fabric_count, height / fabric_count)


def chart_pages(width: int, height: int) -> int:
    """How many chart pages a grid needs at the default PDF settings."""

    def along(total: int, per_page: int) -> int:
        if total <= per_page:
            return 1
        return 1 + math.ceil((total - per_page) / (per_page - PAGE_OVERLAP))

    return along(width, PAGE_STITCHES_WIDE) * along(height, PAGE_STITCHES_HIGH)


def png_data_uri(pixels: NDArray[np.uint8]) -> str:
    """A lossless PNG data URI, from RGB or RGBA: stitch colours must not blur, so never JPEG."""
    buf = io.BytesIO()
    mode = "RGBA" if pixels.shape[-1] == 4 else "RGB"
    Image.fromarray(np.ascontiguousarray(pixels), mode=mode).save(buf, "PNG", optimize=True)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
