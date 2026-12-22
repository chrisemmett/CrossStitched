"""Stitching progress and resized canvases: the file format, saving and re-converting."""

import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.core.convert import ConversionResult, ConvertSettings, place_in_frame
from app.core.dmc import reference
from app.core.pattern import Progress, reconvert
from app.export.stitch_json import StitchFileError, read_stitch_json, write_stitch_json
from tests.test_editor import current, pattern_id  # noqa: F401  (fixture)

ALL_TYPES = (Path(__file__).parent / "fixtures" / "stitch" / "all_types.stitch.json").read_text(
    encoding="utf-8"
)
LATER = "2027-01-01T12:00:00Z"


@pytest.fixture
def doc() -> dict[str, Any]:
    return json.loads(ALL_TYPES)


def issues_for(doc: dict[str, Any]) -> list[str]:
    with pytest.raises(StitchFileError) as caught:
        read_stitch_json(json.dumps(doc))
    return [str(i) for i in caught.value.issues]


# The file format


def test_progress_and_frame_round_trip(doc: dict[str, Any]) -> None:
    # all_types: 4 × 3, full = [0, 0, 1, -1, 2, -1, -1, 1, 0, 1, 2, -1]
    doc["progress"] = {"full": [8, 0, 1], "note": "kept"}
    doc["source"]["frame"] = [-2, 1, 4, 3]
    pattern = read_stitch_json(json.dumps(doc))
    assert pattern.progress == Progress([8, 0, 1], extra={"note": "kept"})
    assert pattern.source.frame == (-2, 1, 4, 3)
    saved = json.loads(write_stitch_json(pattern, modified=LATER))
    assert saved["progress"] == {"full": [8, 0, 1], "note": "kept"}
    assert saved["source"]["frame"] == [-2, 1, 4, 3]


def test_files_without_them_stay_without(doc: dict[str, Any]) -> None:
    saved = json.loads(write_stitch_json(read_stitch_json(json.dumps(doc))))
    assert "progress" not in saved and "frame" not in saved["source"]


def test_progress_must_name_stitched_cells_once(doc: dict[str, Any]) -> None:
    doc["progress"] = {"full": [0, 0, 3, 99]}
    assert issues_for(doc) == [
        "progress.full[1]: repeats a cell already marked as stitched",
        "progress.full[2]: cell 3 has no full stitch to mark as stitched",
        "progress.full[3]: cell 99 is outside the 4 × 3 grid",
    ]


def test_a_bad_frame_is_refused(doc: dict[str, Any]) -> None:
    doc["source"]["frame"] = [0, 0, 0, 3]
    assert issues_for(doc) == ["source.frame[2]: must be at least 1"]


# Re-converting


def shade(code: str) -> Any:
    return reference()[code]


def test_place_in_frame_moves_crops_and_drops_unused_threads() -> None:
    grid = np.array([[0, 1], [2, 2]], dtype=np.int16)
    result = ConversionResult(grid, [shade("310"), shade("321"), shade("blanc")], [1, 1, 2], 0)
    placed = place_in_frame(result, (-1, 1, 2, 2), 3, 3)
    # Column 0 of the picture falls off the left; 310 goes with it.
    assert placed.grid.tolist() == [[-1, -1, -1], [0, -1, -1], [1, -1, -1]]
    assert [t.dmc for t in placed.palette] == ["321", "blanc"]
    assert placed.counts == [1, 1]


def test_reconvert_keeps_progress_only_where_the_thread_stays(doc: dict[str, Any]) -> None:
    doc["progress"] = {"full": [0, 2, 4]}
    pattern = read_stitch_json(json.dumps(doc))
    old = [t.dmc for t in pattern.palette]
    # Cell 0 keeps its thread, cell 2 changes, cell 4 is emptied.
    grid = np.full((3, 4), -1, dtype=np.int16)
    grid.flat[0] = 0
    grid.flat[2] = 0
    new = reconvert(
        pattern,
        ConversionResult(grid, [shade(old[0])], [2], 0),
        ConvertSettings(width=20, colours=2),
    )
    assert new.progress is not None and new.progress.full == [0]


# Saving from the editor


def test_patch_saves_progress(client: TestClient, pattern_id: int) -> None:  # noqa: F811
    doc = current(client, pattern_id)
    stitched = [i for i, v in enumerate(doc["stitches"]["full"]) if v >= 0][:3]
    body = {"done": list(reversed(stitched)), "day": "2026-12-21"}
    r = client.patch(f"/api/patterns/{pattern_id}", json=body)
    assert r.status_code == 200
    assert current(client, pattern_id)["progress"] == {
        "full": sorted(stitched),
        "log": [{"date": "2026-12-21", "stitches": 3}],
    }
    # Unmarking them the same day takes them off the log again.
    client.patch(f"/api/patterns/{pattern_id}", json={"done": [], "day": "2026-12-21"})
    assert "progress" not in current(client, pattern_id)


def test_patch_refuses_progress_on_an_empty_cell(client: TestClient, pattern_id: int) -> None:  # noqa: F811
    doc = current(client, pattern_id)
    full = doc["stitches"]["full"]
    full[0] = -1
    r = client.patch(
        f"/api/patterns/{pattern_id}",
        json={"palette": [{"dmc": t["dmc"], "symbol": t["symbol"]} for t in doc["palette"]],
              "full": full, "done": [0]},
    )  # fmt: skip
    assert r.status_code == 422
    assert r.json()["detail"]["issues"][0]["path"] == "progress.full[0]"


def test_patch_resizes_the_canvas(client: TestClient, pattern_id: int) -> None:  # noqa: F811
    doc = current(client, pattern_id)
    w, h = doc["grid"]["width"], doc["grid"]["height"]
    full = np.array(doc["stitches"]["full"]).reshape(h, w)
    # Two empty columns on the left, the bottom row trimmed.
    bigger = np.full((h - 1, w + 2), -1)
    bigger[:, 2:] = full[: h - 1]
    r = client.patch(
        f"/api/patterns/{pattern_id}",
        json={
            "grid": {"width": w + 2, "height": h - 1},
            "full": bigger.ravel().tolist(),
            "frame": [2, 0, w, h],
        },
    )
    assert r.status_code == 200, r.text
    saved = current(client, pattern_id)
    assert saved["grid"] == {"width": w + 2, "height": h - 1}
    assert saved["source"]["frame"] == [2, 0, w, h]
    client.patch(f"/api/patterns/{pattern_id}", json={"frame": None})
    assert "frame" not in current(client, pattern_id)["source"]


def test_patch_resize_needs_the_stitches(client: TestClient, pattern_id: int) -> None:  # noqa: F811
    r = client.patch(f"/api/patterns/{pattern_id}", json={"grid": {"width": 30, "height": 30}})
    assert r.status_code == 422
    r = client.patch(f"/api/patterns/{pattern_id}", json={"grid": {"width": 2, "height": 30}})
    assert r.status_code == 422


def test_reconvert_after_a_resize_fills_only_the_frame(
    client: TestClient,
    pattern_id: int,  # noqa: F811
) -> None:
    doc = current(client, pattern_id)
    w, h = doc["grid"]["width"], doc["grid"]["height"]
    full = np.full((h, w + 3), -1)
    full[:, 3:] = np.array(doc["stitches"]["full"]).reshape(h, w)
    client.patch(
        f"/api/patterns/{pattern_id}",
        json={"grid": {"width": w + 3, "height": h}, "full": full.ravel().tolist(),
              "frame": [3, 0, w, h]},
    )  # fmt: skip
    r = client.post(f"/api/patterns/{pattern_id}/reconvert", json={"colours": 3})
    assert r.status_code == 200, r.text
    after = np.array(current(client, pattern_id)["stitches"]["full"]).reshape(h, w + 3)
    assert (after[:, :3] == -1).all()
    assert (after[:, 3:] >= 0).any()


# Tidying in the editor


def test_tidy_merges_strays_without_saving(client: TestClient) -> None:
    full = [0, 0, 0, 0, 1, 0, 0, 0, 0]
    body = {"width": 3, "height": 3, "full": full, "hexes": ["#000000", "#FFFFFF"]}
    r = client.post("/api/tidy", json=body)
    assert r.status_code == 200
    assert r.json() == {"full": [0] * 9, "changed": 1}


def test_tidy_refuses_a_grid_that_does_not_fit(client: TestClient) -> None:
    body = {"width": 3, "height": 3, "full": [0] * 8, "hexes": ["#000000"]}
    assert client.post("/api/tidy", json=body).status_code == 422
    body = {"width": 3, "height": 3, "full": [2] * 9, "hexes": ["#000000"]}
    assert client.post("/api/tidy", json=body).status_code == 422
