import copy
import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from app.core.convert import ConvertSettings, convert
from app.core.dmc import reference
from app.core.pattern import Pattern, pattern_from_conversion
from app.core.symbols import SYMBOLS
from app.export import stitch_json
from app.export.stitch_json import (
    StitchFileError,
    encode_image,
    read_stitch_json,
    write_stitch_json,
)

FIXTURES = Path(__file__).parent / "fixtures" / "stitch"
ALL_TYPES = (FIXTURES / "all_types.stitch.json").read_text(encoding="utf-8")
HAND_EDITED = (FIXTURES / "hand_edited.stitch.json").read_text(encoding="utf-8")
LATER = "2027-01-01T12:00:00Z"


def without_modified(doc: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in doc.items() if k != "modified"}


def issues_for(doc: dict[str, Any]) -> list[str]:
    with pytest.raises(StitchFileError) as caught:
        read_stitch_json(json.dumps(doc))
    return [str(i) for i in caught.value.issues]


@pytest.fixture
def doc() -> dict[str, Any]:
    return json.loads(ALL_TYPES)


# Round trips


@pytest.mark.parametrize("text", [ALL_TYPES, HAND_EDITED], ids=["all-types", "hand-edited"])
def test_round_trip_changes_nothing_but_modified(text: str) -> None:
    saved = write_stitch_json(read_stitch_json(text), modified=LATER)
    before, after = json.loads(text), json.loads(saved)
    assert after["modified"] == LATER
    assert without_modified(after) == without_modified(before)


@pytest.mark.parametrize("text", [ALL_TYPES, HAND_EDITED], ids=["all-types", "hand-edited"])
def test_second_save_is_byte_identical(text: str) -> None:
    once = write_stitch_json(read_stitch_json(text), modified=LATER)
    twice = write_stitch_json(read_stitch_json(once), modified=LATER)
    assert once == twice


def test_numbers_keep_their_form() -> None:
    saved = json.loads(write_stitch_json(read_stitch_json(HAND_EDITED)))
    assert saved["fabric"]["count"] == 16.0 and isinstance(saved["fabric"]["count"], float)
    assert saved["stitches"]["back"][0]["points"][0] == [0, 0.0]
    assert isinstance(saved["stitches"]["back"][0]["points"][0][1], float)


def test_unknown_fields_survive_at_every_level() -> None:
    saved = json.loads(write_stitch_json(read_stitch_json(HAND_EDITED)))
    assert saved["tags"] == ["flowers", "gift"]
    assert saved["history"] == {"exportedBy": "another tool", "n": None}
    assert saved["grid"]["origin"] == "top-left"
    assert saved["palette"][0]["skeinsOwned"] == 2.5
    assert saved["stitches"]["beads"] == [{"x": 1, "y": 0, "code": "00123"}]
    assert saved["stitches"]["half"][0]["note"] == "fix later"
    assert saved["source"]["credit"] == "my photo"


def test_schema_hint_is_written_first() -> None:
    saved = write_stitch_json(read_stitch_json(HAND_EDITED))
    assert saved.lstrip("{\n ").startswith('"$schema"')


def test_writing_does_not_change_the_pattern() -> None:
    pattern = read_stitch_json(ALL_TYPES)
    write_stitch_json(pattern, modified=LATER)
    assert pattern.modified == "2026-12-20T21:30:00Z"


def test_modified_defaults_to_now() -> None:
    saved = json.loads(write_stitch_json(read_stitch_json(ALL_TYPES)))
    assert saved["modified"] != "2026-12-20T21:30:00Z"
    assert saved["modified"].endswith("Z")


def test_reading_builds_the_model() -> None:
    p = read_stitch_json(ALL_TYPES)
    assert isinstance(p, Pattern)
    assert (p.width, p.height) == (4, 3)
    assert p.full.dtype == np.int16
    assert p.full[0].tolist() == [0, 0, 1, -1]
    assert p.palette[2].dmc == "blanc"
    assert p.quarter[1].strands == 1
    assert p.three_quarter[0].corner == "br"
    assert p.back[0].points[2] == (3.5, 1.5)
    assert p.knot[0].wraps == 2
    assert p.view is not None and p.view.zoom == 1.5
    assert p.source.image is not None


def test_dmc_numbers_stay_text() -> None:
    p = read_stitch_json(ALL_TYPES)
    assert all(isinstance(t.dmc, str) for t in p.palette)


def test_grid_is_one_row_per_line() -> None:
    saved = write_stitch_json(read_stitch_json(ALL_TYPES))
    assert "      0, 0, 1, -1,\n      2, -1, -1, 1,\n      0, 1, 2, -1\n" in saved


def test_stitches_are_one_per_line() -> None:
    saved = write_stitch_json(read_stitch_json(ALL_TYPES))
    assert '{ "x": 1, "y": 1, "t": 2, "corner": "br", "strands": 1 }' in saved


def test_bytes_with_bom_are_read() -> None:
    read_stitch_json(b"\xef\xbb\xbf" + ALL_TYPES.encode())


# Invalid files: every problem, with its path


def test_not_json() -> None:
    with pytest.raises(StitchFileError) as caught:
        read_stitch_json('{"format": ')
    assert "is not valid JSON" in str(caught.value.issues[0])
    assert "line 1" in str(caught.value.issues[0])


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (lambda d: d.update(format="something-else"), 'format: must be "cross-stitch-pattern"'),
        (lambda d: d.update(version=2), "version: is 2, made by a newer CrossStitched"),
        (lambda d: d.update(version="1"), "version: must be a whole number"),
    ],
    ids=["format", "newer", "version-text"],
)
def test_header_problems(doc, change, expected) -> None:
    change(doc)
    assert issues_for(doc)[0].startswith(expected)


def test_not_an_object() -> None:
    with pytest.raises(StitchFileError):
        read_stitch_json("[1, 2]")


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (lambda d: d.pop("name"), 'is missing "name"'),
        (lambda d: d["grid"].update(width="4"), "grid.width: must be a whole number"),
        (lambda d: d["fabric"].update(colour="cream"), "fabric.colour: must be a colour like #A1B2C3"),
        (lambda d: d.update(created="yesterday"), "created: must be a UTC time like"),
        (lambda d: d["settings"].update(colours=61), "settings.colours: must be at most 60"),
        (lambda d: d["settings"].update(tidy=3), "settings.tidy: must be one of 0, 1, 2"),
        (lambda d: d["strands"].update(full=0), "strands.full: must be at least 1"),
        (lambda d: d["palette"][1].pop("symbol"), 'palette[1]: is missing "symbol"'),
        (lambda d: d["palette"][1].update(dmc=3371), "palette[1].dmc: must be text"),
        (lambda d: d["stitches"]["half"][0].update(dir="|"), 'stitches.half[0].dir: must be one of "/", "\\\\"'),
        (lambda d: d["stitches"]["quarter"][0].update(corner="middle"), "stitches.quarter[0].corner: must be one of"),
        (lambda d: d["stitches"]["back"][0].update(points=[[1, 1]]), "stitches.back[0].points: needs at least 2 items"),
        (lambda d: d["stitches"]["back"][0]["points"][1].__setitem__(0, 1.25), "stitches.back[0].points[1][0]: must be a whole number or a half"),
        (lambda d: d["stitches"]["knot"][0].update(wraps=4), "stitches.knot[0].wraps: must be at most 3"),
        (lambda d: d["stitches"].pop("knot"), 'stitches: is missing "knot"'),
        (lambda d: d["source"].update(thumbnail="photo.jpg"), "source.thumbnail: must be an image as a data URI"),
        (lambda d: d["view"].update(zoom=20), "view.zoom: must be at most 8"),
    ],
    ids=lambda v: v if isinstance(v, str) else "",
)  # fmt: skip
def test_schema_problems_name_their_path(doc, change, expected) -> None:
    change(doc)
    assert any(issue.startswith(expected) or expected in issue for issue in issues_for(doc))


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (lambda d: d["stitches"]["full"].pop(), "stitches.full: has 11 cells but the grid is 4 × 3, which needs 12"),
        (lambda d: d["stitches"]["full"].__setitem__(5, 7), "stitches.full[5]: uses palette index 7 but the palette has 3 threads"),
        (lambda d: d["stitches"]["full"].__setitem__(5, -2), "stitches.full[5]: must be a palette index, or -1"),
        (lambda d: d["stitches"]["full"].__setitem__(5, 1.5), "stitches.full[5]: must be a whole number"),
        (lambda d: d["palette"][2].update(dmc="987"), "palette[2].dmc: DMC 987 is already palette[0]"),
        (lambda d: d["palette"][2].update(symbol="×"), "palette[2].symbol: symbol × is already used by palette[0]"),
        (lambda d: d["stitches"]["half"][0].update(t=3), "stitches.half[0].t: uses palette index 3"),
        (lambda d: d["stitches"]["half"][0].update(x=4), "stitches.half[0]: cell (4, 0) is outside the 4 × 3 grid"),
        (lambda d: d["stitches"]["half"][0].update(x=0), "stitches.half[0]: cell (0, 0) has a partial stitch, so stitches.full must be -1 there"),
        (lambda d: d["stitches"]["quarter"][1].update(corner="tl"), "stitches.quarter[1]: repeats another quarter stitch in cell (1, 1)"),
        (lambda d: d["stitches"]["threeQuarter"][0].update(corner="tr"), "stitches.threeQuarter[0].corner: the short leg can't go to tr"),
        (lambda d: d["stitches"]["back"][0]["points"].append([4.5, 0]), "stitches.back[0].points[3]: (4.5, 0) is outside the grid"),
        (lambda d: d["stitches"]["knot"][0].update(y=3.5), "stitches.knot[0]: (3.5, 3.5) is outside the grid"),
        (lambda d: d["source"].update(thumbnail="data:image/png;base64,AAAA"), "source.thumbnail: is not a readable image"),
    ],
    ids=lambda v: v if isinstance(v, str) else "",
)  # fmt: skip
def test_whole_file_problems_name_their_path(doc, change, expected) -> None:
    change(doc)
    found = issues_for(doc)
    assert any(issue.startswith(expected) for issue in found), found


def test_oversized_thumbnail_is_refused(doc) -> None:
    doc["source"]["thumbnail"] = encode_image(np.zeros((500, 100, 4), np.uint8) + 255, 1000)
    assert any("is 100 × 500 px; the limit is 400 px" in i for i in issues_for(doc))


def test_every_problem_is_reported_in_file_order(doc) -> None:
    doc["fabric"]["colour"] = "cream"
    doc["stitches"]["knot"][0]["wraps"] = 9
    doc["palette"][0]["hex"] = "green"
    doc["grid"]["height"] = 0
    paths = [i.split(":")[0] for i in issues_for(doc)]
    assert paths == ["fabric.colour", "grid.height", "palette[0].hex", "stitches.knot[0].wraps"]


def test_many_bad_cells_are_summarised(doc) -> None:
    doc["grid"] = {"width": 20, "height": 1}
    doc["stitches"]["full"] = [9] * 20
    doc["stitches"].update(half=[], quarter=[], threeQuarter=[], back=[], knot=[])
    found = issues_for(doc)
    assert len(found) == 11
    assert found[-1] == "stitches.full: and 10 more cells like these"


def test_error_message_lists_everything() -> None:
    bad = json.loads(ALL_TYPES)
    bad["name"] = ""
    bad["grid"]["width"] = -1
    with pytest.raises(StitchFileError) as caught:
        read_stitch_json(json.dumps(bad))
    text = str(caught.value)
    assert text.startswith("This file can't be opened (2 problems):")
    assert "- grid.width: must be at least 1" in text
    assert "- name: must not be empty" in text


# Versions and migrations


def test_older_version_is_migrated(doc, monkeypatch) -> None:
    """Pretend version 2 is current and version 1 needs renaming a field."""

    def v1_to_v2(d: dict[str, Any]) -> dict[str, Any]:
        d = copy.deepcopy(d)
        d["meta"]["notes"] = d["meta"]["notes"].upper()
        return d

    monkeypatch.setattr(stitch_json, "CURRENT_VERSION", 2)
    monkeypatch.setitem(stitch_json.MIGRATIONS, 1, v1_to_v2)
    schema = copy.deepcopy(stitch_json.published_schema())
    schema["properties"]["version"] = {"const": 2}
    stitch_json.published_schema.cache_clear()
    stitch_json._validator.cache_clear()
    monkeypatch.setattr(stitch_json, "published_schema", lambda: schema)
    try:
        pattern = read_stitch_json(json.dumps(doc))
        assert pattern.meta is not None and pattern.meta.notes == "EVERY STITCH TYPE"
        assert json.loads(write_stitch_json(pattern))["version"] == 2
    finally:
        stitch_json._validator.cache_clear()


def test_version_without_migration_is_refused(doc, monkeypatch) -> None:
    monkeypatch.setattr(stitch_json, "CURRENT_VERSION", 2)
    assert issues_for(doc) == ["version: is 1, which this CrossStitched can't upgrade"]


# The published schema itself


def test_published_schema_accepts_the_fixtures() -> None:
    from jsonschema import Draft202012Validator

    validator = Draft202012Validator(stitch_json.published_schema())
    for text in (ALL_TYPES, HAND_EDITED):
        assert list(validator.iter_errors(json.loads(text))) == []


def test_published_schema_checks_each_cell_for_editors() -> None:
    from jsonschema import Draft202012Validator

    doc = json.loads(ALL_TYPES)
    doc["stitches"]["full"][3] = -5
    errors = list(Draft202012Validator(stitch_json.published_schema()).iter_errors(doc))
    assert [list(e.absolute_path) for e in errors] == [["stitches", "full", 3]]


# New patterns from a conversion


def test_new_pattern_from_conversion_round_trips() -> None:
    rgba = np.zeros((30, 40, 4), np.uint8)
    rgba[..., 3] = 255
    rgba[:, 20:, :3] = 255
    settings = ConvertSettings(width=40, colours=4)
    result = convert(rgba, list(reference().values()), settings)
    pattern = pattern_from_conversion(
        result,
        name="Test",
        settings=settings,
        thumbnail=encode_image(rgba, 400),
        now="2026-12-20T20:57:00Z",
    )
    assert [t.symbol for t in pattern.palette] == list(SYMBOLS[: len(result.palette)])
    assert pattern.created == pattern.modified == "2026-12-20T20:57:00Z"
    text = write_stitch_json(pattern, modified=LATER)
    again = read_stitch_json(text)
    np.testing.assert_array_equal(again.full, pattern.full)
    assert again.settings.colours == 4


def test_encode_image_shrinks_and_picks_format() -> None:
    opaque = encode_image(np.full((1000, 500, 4), 255, np.uint8), 400)
    assert opaque.startswith("data:image/jpeg;base64,")
    clear = np.zeros((10, 10, 4), np.uint8)
    assert encode_image(clear, 400).startswith("data:image/png;base64,")


def test_200_by_200_file_size_is_in_the_expected_range() -> None:
    rng = np.random.default_rng(0)
    pattern = read_stitch_json(ALL_TYPES)
    pattern.full = rng.integers(-1, 3, (200, 200)).astype(np.int16)
    pattern.half = pattern.quarter = pattern.three_quarter = []
    pattern.source.image = None
    size_kb = len(write_stitch_json(pattern).encode()) / 1024
    assert 80 < size_kb < 160
