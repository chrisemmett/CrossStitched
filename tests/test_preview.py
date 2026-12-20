import base64
import io

import numpy as np
import pytest
from PIL import Image

from app.core.preview import chart_pages, finished_size, png_data_uri, render_grid


def test_render_grid_uses_thread_and_fabric_colours() -> None:
    full = np.array([[0, 1], [-1, 0]], dtype=np.int16)
    rgb = render_grid(full, ["#FF0000", "#0000FF"], "#F5F1E6")
    assert rgb.shape == (2, 2, 3)
    assert rgb[0, 0].tolist() == [255, 0, 0]
    assert rgb[0, 1].tolist() == [0, 0, 255]
    assert rgb[1, 0].tolist() == [0xF5, 0xF1, 0xE6]


def test_render_grid_with_no_stitches_is_all_fabric() -> None:
    rgb = render_grid(np.full((3, 4), -1, np.int16), [], "#000000")
    assert (rgb == 0).all()


def test_finished_size() -> None:
    size = finished_size(140, 70, 14)
    assert size.width_in == 10
    assert size.height_in == 5
    assert size.describe() == "25.4 × 12.7 cm (10.0 × 5.0 in)"


def test_finished_size_rejects_zero_count() -> None:
    with pytest.raises(ValueError):
        finished_size(10, 10, 0)


@pytest.mark.parametrize(
    ("w", "h", "pages"),
    [(61, 85, 1), (62, 85, 2), (120, 85, 2), (121, 85, 3), (100, 100, 4), (1, 1, 1)],
)
def test_chart_pages(w: int, h: int, pages: int) -> None:
    assert chart_pages(w, h) == pages


@pytest.mark.parametrize(("w", "h"), [(61, 85), (62, 86), (200, 200), (400, 37), (7, 400)])
def test_chart_pages_matches_the_pdf_layout(w: int, h: int) -> None:
    from app.export.pdf import page_count

    assert chart_pages(w, h) == page_count(w, h)


def test_png_data_uri_is_lossless() -> None:
    rgb = np.random.default_rng(1).integers(0, 256, (5, 7, 3), dtype=np.uint8)
    uri = png_data_uri(rgb)
    assert uri.startswith("data:image/png;base64,")
    back = np.asarray(Image.open(io.BytesIO(base64.b64decode(uri.split(",", 1)[1]))))
    assert (back == rgb).all()
