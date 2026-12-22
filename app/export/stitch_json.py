"""Read and write `.stitch.json`, the pattern save format.

Reading validates the whole file and reports every problem with its path
(for example `stitches.back[3].points[1]`); a file with any problem is never
opened. Writing is lossless: fields this version doesn't know are kept, and
opening then saving a file changes nothing but `modified`.
"""

import base64
import binascii
import copy
import io
import json
import math
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

import numpy as np
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError
from numpy.typing import NDArray
from PIL import Image

from app.core.pattern import (
    BackStitch,
    Fabric,
    HalfStitch,
    Knot,
    Meta,
    Pattern,
    Progress,
    QuarterStitch,
    Settings,
    Source,
    Strands,
    Thread,
    ThreeQuarterStitch,
    View,
    utc_now,
)
from app.core.reduce import NO_STITCH

FORMAT = "cross-stitch-pattern"
CURRENT_VERSION = 1
SCHEMA_PATH = Path(__file__).resolve().parents[2] / "docs" / "stitch.schema.json"
THUMBNAIL_MAX = 400
IMAGE_MAX = 2000
MAX_REPORTED_CELLS = 10

# Version n -> a function turning a version n document into version n + 1.
# Add one here, never edit an old one, whenever `version` is bumped.
Migration = Callable[[dict[str, Any]], dict[str, Any]]
MIGRATIONS: dict[int, Migration] = {}


@dataclass(frozen=True, slots=True)
class Issue:
    """One problem in a file. `path` is like `stitches.back[3].points[1]`, or "" for the file."""

    path: str
    message: str

    def __str__(self) -> str:
        return f"{self.path}: {self.message}" if self.path else self.message


class StitchFileError(ValueError):
    """The file can't be opened. `issues` lists every problem found."""

    def __init__(self, issues: Sequence[Issue]) -> None:
        self.issues = list(issues)
        count = len(self.issues)
        summary = "1 problem" if count == 1 else f"{count} problems"
        super().__init__(
            f"This file can't be opened ({summary}):\n" + "\n".join(f"- {i}" for i in self.issues)
        )


# Paths


def format_path(parts: Iterable[str | int]) -> str:
    out = ""
    for part in parts:
        if isinstance(part, int):
            out += f"[{part}]"
        else:
            out += f".{part}" if out else str(part)
    return out


def _sort_key(issue: Issue) -> list[tuple[int, int | str]]:
    """Order issues as they appear: fields by name, list items by number."""
    tokens = re.findall(r"\[(\d+)\]|([^.\[\]]+)", issue.path)
    return [(0, int(n)) if n else (1, name) for n, name in tokens]


# Schema validation


@cache
def published_schema() -> dict[str, Any]:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


@cache
def _validator() -> Draft202012Validator:
    """The published schema, minus the per-cell rule on `stitches.full`.

    Checking 40,000+ cells one by one is slow; NumPy checks them in the semantic pass.
    """
    schema = copy.deepcopy(published_schema())
    schema["properties"]["stitches"]["properties"]["full"] = {"type": "array"}
    return Draft202012Validator(schema)


_TYPE_WORDS = {
    "integer": "a whole number",
    "number": "a number",
    "string": "text",
    "boolean": "true or false",
    "array": "a list",
    "object": "an object",
}
_PATTERN_WORDS = {
    "#/$defs/hex": "must be a colour like #A1B2C3",
    "#/$defs/timestamp": "must be a UTC time like 2026-12-20T20:57:00Z",
    "#/$defs/image": "must be an image as a data URI, like data:image/jpeg;base64,...",
}


def _schema_message(error: ValidationError) -> tuple[list[str | int], str]:
    path: list[str | int] = list(error.absolute_path)
    v, value = error.validator, error.validator_value
    if v == "required":
        missing = re.match(r"'([^']+)'", error.message)
        field = missing.group(1) if missing else "?"
        return path, f'is missing "{field}"'
    if v == "type":
        types = value if isinstance(value, list) else [value]
        return path, "must be " + " or ".join(_TYPE_WORDS.get(t, t) for t in types)
    if v == "minimum":
        return path, f"must be at least {value}"
    if v == "maximum":
        return path, f"must be at most {value}"
    if v == "exclusiveMinimum":
        return path, f"must be more than {value}"
    if v == "const":
        return path, f"must be {json.dumps(value, ensure_ascii=False)}"
    if v == "enum":
        return path, "must be one of " + ", ".join(json.dumps(x, ensure_ascii=False) for x in value)
    if v == "multipleOf" and value == 0.5:
        return path, "must be a whole number or a half (like 12 or 12.5)"
    if v == "minItems":
        return path, f"needs at least {value} items"
    if v == "maxItems":
        return path, f"can have at most {value} items"
    if v == "minLength":
        return path, "must not be empty"
    if v == "maxLength":
        return path, f"must be at most {value} characters"
    if v == "pattern":
        for ref, words in _PATTERN_WORDS.items():
            if _resolves_to(error, ref):
                return path, words
    return path, error.message


def _resolves_to(error: ValidationError, ref: str) -> bool:
    name = ref.rsplit("/", 1)[-1]
    return error.schema == published_schema()["$defs"][name]


def _schema_issues(doc: dict[str, Any]) -> list[Issue]:
    issues = []
    for error in _validator().iter_errors(doc):
        path, message = _schema_message(error)
        issues.append(Issue(format_path(path), message))
    return issues


# Checks the schema can't express


def _image_size(data_uri: str) -> tuple[int, int] | None:
    try:
        raw = base64.b64decode(data_uri.split(",", 1)[1], validate=True)
        with Image.open(io.BytesIO(raw)) as im:
            return im.size
    except (binascii.Error, OSError, ValueError, Image.DecompressionBombError):
        return None


def _semantic_issues(doc: dict[str, Any]) -> list[Issue]:
    issues: list[Issue] = []
    add = issues.append
    w, h = doc["grid"]["width"], doc["grid"]["height"]
    palette = doc["palette"]
    n = len(palette)
    stitches = doc["stitches"]

    # Palette: each thread and each symbol once.
    seen_dmc: dict[str, int] = {}
    seen_symbol: dict[str, int] = {}
    for i, thread in enumerate(palette):
        if thread["dmc"] in seen_dmc:
            add(
                Issue(
                    f"palette[{i}].dmc",
                    f"DMC {thread['dmc']} is already palette[{seen_dmc[thread['dmc']]}]",
                )
            )
        seen_dmc.setdefault(thread["dmc"], i)
        if thread["symbol"] in seen_symbol:
            add(
                Issue(
                    f"palette[{i}].symbol",
                    f"symbol {thread['symbol']} is already used by "
                    f"palette[{seen_symbol[thread['symbol']]}]",
                )
            )
        seen_symbol.setdefault(thread["symbol"], i)

    # Full stitches: right length, whole numbers, palette indices or -1.
    full = stitches["full"]
    grid: NDArray[np.int64] | None = None
    bad_type = [i for i, v in enumerate(full) if type(v) is not int]
    if bad_type:
        for i in bad_type[:MAX_REPORTED_CELLS]:
            add(
                Issue(
                    f"stitches.full[{i}]",
                    "must be a whole number: a palette index, or -1 for no stitch",
                )
            )
        _add_more(issues, "stitches.full", len(bad_type))
    elif len(full) != w * h:
        add(
            Issue(
                "stitches.full",
                f"has {len(full)} cells but the grid is {w} × {h}, which needs {w * h}",
            )
        )
    else:
        grid = (
            np.asarray(full, dtype=np.int64).reshape(h, w) if full else np.empty((h, w), np.int64)
        )
        bad = np.flatnonzero((grid.ravel() < NO_STITCH) | (grid.ravel() >= n))
        for i in bad[:MAX_REPORTED_CELLS]:
            value = int(grid.ravel()[i])
            reason = (
                f"uses palette index {value} but the palette has {n} thread{'s' if n != 1 else ''}"
                if value >= 0
                else "must be a palette index, or -1 for no stitch"
            )
            add(Issue(f"stitches.full[{i}]", reason))
        _add_more(issues, "stitches.full", len(bad))

    def check_t(path: str, t: int) -> None:
        if t >= n:
            add(
                Issue(
                    f"{path}.t",
                    f"uses palette index {t} but the palette has {n} thread{'s' if n != 1 else ''}",
                )
            )

    def check_cell(path: str, x: int, y: int) -> bool:
        if x >= w or y >= h:
            add(Issue(path, f"cell ({x}, {y}) is outside the {w} × {h} grid"))
            return False
        if grid is not None and grid[y, x] != NO_STITCH:
            add(
                Issue(
                    path, f"cell ({x}, {y}) has a partial stitch, so stitches.full must be -1 there"
                )
            )
        return True

    # Partial stitches.
    seen: set[tuple[Any, ...]] = set()
    for kind, key in (("half", "half"), ("quarter", "quarter"), ("threeQuarter", "threeQuarter")):
        for i, s in enumerate(stitches[key]):
            path = f"stitches.{key}[{i}]"
            check_t(path, s["t"])
            if not check_cell(path, s["x"], s["y"]):
                continue
            if kind == "threeQuarter" and s["corner"] in _ON_LONG_LEG[s["dir"]]:
                add(
                    Issue(
                        f"{path}.corner",
                        f"the short leg can't go to {s['corner']}: "
                        f"that corner is on the {s['dir']} long leg",
                    )
                )
            ident = (kind, s["x"], s["y"], s.get("dir"), s.get("corner"))
            if ident in seen:
                add(Issue(path, f"repeats another {kind} stitch in cell ({s['x']}, {s['y']})"))
            seen.add(ident)

    # Backstitch and knots sit on grid intersections.
    for i, s in enumerate(stitches["back"]):
        check_t(f"stitches.back[{i}]", s["t"])
        for j, (x, y) in enumerate(s["points"]):
            if x > w or y > h:
                add(
                    Issue(
                        f"stitches.back[{i}].points[{j}]",
                        f"({x}, {y}) is outside the grid (0 to {w}, 0 to {h})",
                    )
                )
    for i, s in enumerate(stitches["knot"]):
        check_t(f"stitches.knot[{i}]", s["t"])
        if s["x"] > w or s["y"] > h:
            add(
                Issue(
                    f"stitches.knot[{i}]",
                    f"({s['x']}, {s['y']}) is outside the grid (0 to {w}, 0 to {h})",
                )
            )

    # Progress: each finished cell once, and only where there is a full stitch.
    done = doc.get("progress", {}).get("full", [])
    seen_done: set[int] = set()
    bad_done = []
    for k, i in enumerate(done):
        if i in seen_done:
            bad_done.append((k, "repeats a cell already marked as stitched"))
        elif i >= w * h:
            bad_done.append((k, f"cell {i} is outside the {w} × {h} grid"))
        elif grid is not None and grid.ravel()[i] == NO_STITCH:
            bad_done.append((k, f"cell {i} has no full stitch to mark as stitched"))
        seen_done.add(i)
    for k, message in bad_done[:MAX_REPORTED_CELLS]:
        add(Issue(f"progress.full[{k}]", message))
    _add_more(issues, "progress.full", len(bad_done))
    parked = doc.get("progress", {}).get("parked")
    if parked is not None and (parked[0] >= w or parked[1] >= h):
        add(
            Issue(
                "progress.parked",
                f"square ({parked[0]}, {parked[1]}) is outside the {w} × {h} grid",
            )
        )
    seen_days: set[str] = set()
    for k, entry in enumerate(doc.get("progress", {}).get("log", [])):
        if entry["date"] in seen_days:
            add(Issue(f"progress.log[{k}].date", f"{entry['date']} is already in the log"))
        seen_days.add(entry["date"])

    # Pictures: readable and not too big.
    for key, limit in (("thumbnail", THUMBNAIL_MAX), ("image", IMAGE_MAX)):
        if key not in doc["source"]:
            continue
        size = _image_size(doc["source"][key])
        if size is None:
            add(Issue(f"source.{key}", "is not a readable image"))
        elif max(size) > limit:
            add(
                Issue(
                    f"source.{key}",
                    f"is {size[0]} × {size[1]} px; the limit is {limit} px on the long edge",
                )
            )

    return issues


# A three-quarter stitch's short leg must start from a corner the long leg doesn't touch.
_ON_LONG_LEG = {"/": {"bl", "tr"}, "\\": {"tl", "br"}}


def _add_more(issues: list[Issue], path: str, total: int) -> None:
    if total > MAX_REPORTED_CELLS:
        issues.append(Issue(path, f"and {total - MAX_REPORTED_CELLS} more cells like these"))


# Reading


def _migrate(doc: dict[str, Any]) -> dict[str, Any]:
    version = doc["version"]
    while version < CURRENT_VERSION:
        doc = MIGRATIONS[version](doc)
        version += 1
        doc["version"] = version
    return doc


def _header_issues(doc: Any) -> list[Issue]:
    if not isinstance(doc, dict):
        return [Issue("", "is not a CrossStitched pattern: expected a JSON object")]
    if doc.get("format") != FORMAT:
        return [
            Issue("format", f'must be "{FORMAT}"; this doesn\'t look like a CrossStitched pattern')
        ]
    version = doc.get("version")
    if type(version) is not int:
        return [Issue("version", "must be a whole number")]
    if version > CURRENT_VERSION:
        return [
            Issue(
                "version",
                f"is {version}, made by a newer CrossStitched; "
                f"this one reads up to {CURRENT_VERSION}",
            )
        ]
    if version < CURRENT_VERSION and any(
        v not in MIGRATIONS for v in range(version, CURRENT_VERSION)
    ):
        return [Issue("version", f"is {version}, which this CrossStitched can't upgrade")]
    return []


def read_stitch_json(data: str | bytes) -> Pattern:
    """Parse and validate a `.stitch.json` file. Raises StitchFileError listing every problem."""
    try:
        text = data.decode("utf-8-sig") if isinstance(data, bytes) else data.lstrip("\ufeff")
        doc = json.loads(text)
    except UnicodeDecodeError:
        raise StitchFileError([Issue("", "is not a text file in UTF-8")]) from None
    except json.JSONDecodeError as e:
        raise StitchFileError(
            [Issue("", f"is not valid JSON: {e.msg} (line {e.lineno}, column {e.colno})")]
        ) from None

    header = _header_issues(doc)
    if header:
        raise StitchFileError(header)
    doc = _migrate(doc)

    # Schema errors come in no set order, so sort them; the whole-file checks run in file
    # order already. The whole-file checks rely on the structure, so they only run after.
    issues = sorted(_schema_issues(doc), key=_sort_key) or _semantic_issues(doc)
    if issues:
        raise StitchFileError(issues)
    return _from_dict(doc)


def _split(obj: dict[str, Any], known: Iterable[str]) -> tuple[dict[str, Any], dict[str, Any]]:
    known = set(known)
    return (
        {k: v for k, v in obj.items() if k in known},
        {k: v for k, v in obj.items() if k not in known},
    )


def _build(cls: type, obj: dict[str, Any], known: Sequence[str]) -> Any:
    fields, extra = _split(obj, known)
    return cls(**fields, extra=extra)


def _from_dict(doc: dict[str, Any]) -> Pattern:
    top = (
        "format", "version", "name", "created", "modified", "meta", "grid", "fabric",
        "settings", "strands", "palette", "stitches", "view", "source", "progress",
    )  # fmt: skip
    known, extra = _split(doc, top)
    grid_known, grid_extra = _split(known["grid"], ("width", "height"))
    stitch_keys = ("full", "half", "quarter", "threeQuarter", "back", "knot")
    st, stitches_extra = _split(known["stitches"], stitch_keys)
    w, h = grid_known["width"], grid_known["height"]
    full = np.asarray(st["full"], dtype=np.int16).reshape(h, w)

    view = None
    if "view" in known:
        fields, view_extra = _split(known["view"], ("zoom", "symbols", "scroll"))
        view = View(fields["zoom"], fields["symbols"], tuple(fields["scroll"]), view_extra)

    source_known, source_extra = _split(known["source"], ("thumbnail", "image", "frame"))
    frame = source_known.get("frame")
    progress = None
    if "progress" in known:
        fields, progress_extra = _split(known["progress"], ("full", "parked", "log"))
        parked = fields.get("parked")
        progress = Progress(
            full=list(fields.get("full", [])),
            parked=(parked[0], parked[1]) if parked is not None else None,
            log=fields.get("log"),
            extra=progress_extra,
        )

    return Pattern(
        name=known["name"],
        created=known["created"],
        modified=known["modified"],
        full=full,
        palette=[_build(Thread, t, ("dmc", "name", "hex", "symbol")) for t in known["palette"]],
        source=Source(
            thumbnail=source_known["thumbnail"],
            image=source_known.get("image"),
            frame=tuple(frame) if frame is not None else None,
            extra=source_extra,
        ),
        fabric=_build(Fabric, known["fabric"], ("count", "colour")),
        settings=_build(Settings, known["settings"], ("colours", "tidy", "dither", "background")),
        strands=_build(Strands, known["strands"], ("full", "partial", "back", "knot")),
        half=[_build(HalfStitch, s, ("x", "y", "t", "dir", "strands", "done")) for s in st["half"]],
        quarter=[
            _build(QuarterStitch, s, ("x", "y", "t", "corner", "strands", "done"))
            for s in st["quarter"]
        ],
        three_quarter=[
            _build(ThreeQuarterStitch, s, ("x", "y", "t", "dir", "corner", "strands", "done"))
            for s in st["threeQuarter"]
        ],
        back=[
            BackStitch(
                t=s["t"],
                points=[tuple(p) for p in s["points"]],
                strands=s.get("strands"),
                done=s.get("done"),
                extra=_split(s, ("t", "points", "strands", "done"))[1],
            )
            for s in st["back"]
        ],
        knot=[_build(Knot, s, ("x", "y", "t", "wraps", "strands", "done")) for s in st["knot"]],
        meta=_build(Meta, known["meta"], ("author", "notes", "copyright"))
        if "meta" in known
        else None,
        view=view,
        progress=progress,
        extra=extra,
        grid_extra=grid_extra,
        stitches_extra=stitches_extra,
    )


# Writing


def _obj(fields: Iterable[tuple[str, Any]], extra: dict[str, Any]) -> dict[str, Any]:
    """Known fields in order (None means absent), then unknown ones as they were."""
    out = {k: v for k, v in fields if v is not None}
    out.update(extra)
    return out


def _fields(obj: Any, names: Sequence[str]) -> dict[str, Any]:
    """A dataclass as a JSON object: the named fields (None skipped), then its extras."""
    return _obj([(n, getattr(obj, n)) for n in names], obj.extra)


def _back(s: BackStitch) -> dict[str, Any]:
    return _obj(
        [
            ("t", s.t),
            ("points", [list(pt) for pt in s.points]),
            ("strands", s.strands),
            ("done", s.done),
        ],
        s.extra,
    )


def pattern_to_dict(pattern: Pattern, *, modified: str | None = None) -> dict[str, Any]:
    p = pattern
    cell = ("x", "y", "t")
    stitches = _obj(
        [
            ("full", p.full.ravel().tolist()),
            ("half", [_fields(s, (*cell, "dir", "strands", "done")) for s in p.half]),
            ("quarter", [_fields(s, (*cell, "corner", "strands", "done")) for s in p.quarter]),
            (
                "threeQuarter",
                [_fields(s, (*cell, "dir", "corner", "strands", "done")) for s in p.three_quarter],
            ),
            ("back", [_back(s) for s in p.back]),
            ("knot", [_fields(s, (*cell, "wraps", "strands", "done")) for s in p.knot]),
        ],
        p.stitches_extra,
    )
    view = None
    if p.view:
        view = _obj(
            [("zoom", p.view.zoom), ("symbols", p.view.symbols), ("scroll", list(p.view.scroll))],
            p.view.extra,
        )
    body = _obj(
        [
            ("format", FORMAT),
            ("version", CURRENT_VERSION),
            ("name", p.name),
            ("created", p.created),
            ("modified", modified or p.modified),
            ("meta", _fields(p.meta, ("author", "notes", "copyright")) if p.meta else None),
            ("grid", _obj([("width", p.width), ("height", p.height)], p.grid_extra)),
            ("fabric", _fields(p.fabric, ("count", "colour"))),
            ("settings", _fields(p.settings, ("colours", "tidy", "dither", "background"))),
            ("strands", _fields(p.strands, ("full", "partial", "back", "knot"))),
            ("palette", [_fields(t, ("dmc", "name", "hex", "symbol")) for t in p.palette]),
            ("stitches", stitches),
            ("view", view),
            (
                "source",
                _obj(
                    [
                        ("thumbnail", p.source.thumbnail),
                        ("image", p.source.image),
                        ("frame", list(p.source.frame) if p.source.frame else None),
                    ],
                    p.source.extra,
                ),
            ),
            (
                "progress",
                _obj(
                    [
                        ("full", list(p.progress.full)),
                        ("parked", list(p.progress.parked) if p.progress.parked else None),
                        ("log", p.progress.log),
                    ],
                    p.progress.extra,
                )
                if p.progress
                else None,
            ),
        ],
        {k: v for k, v in p.extra.items() if not k.startswith("$")},
    )
    # "$schema" and similar editor hints read best at the top.
    return {k: v for k, v in p.extra.items() if k.startswith("$")} | body


def write_stitch_json(pattern: Pattern, *, modified: str | None = None) -> str:
    """The file text. `modified` defaults to now; the pattern object itself is not changed."""
    doc = pattern_to_dict(pattern, modified=modified or utc_now())
    return _Formatter(pattern.width).dump(doc) + "\n"


class _Formatter:
    """Readable JSON for hand editing: the grid one row per line, each stitch on one line."""

    INLINE_LIMIT = 100

    def __init__(self, width: int) -> None:
        self.width = width

    def dump(self, value: Any) -> str:
        return self._value(value, 0, ())

    def _scalar(self, value: Any) -> str:
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError("Patterns can't hold NaN or infinity.")
        return json.dumps(value, ensure_ascii=False)

    def _inline(self, value: Any) -> str | None:
        """One-line form if the value is made of scalars and short lists only."""
        if isinstance(value, dict):
            parts = []
            for k, v in value.items():
                inner = self._inline(v)
                if inner is None:
                    return None
                parts.append(f"{json.dumps(k, ensure_ascii=False)}: {inner}")
            return "{ " + ", ".join(parts) + " }" if parts else "{}"
        if isinstance(value, list):
            parts = []
            for v in value:
                if isinstance(v, dict):
                    return None
                inner = self._inline(v)
                if inner is None:
                    return None
                parts.append(inner)
            return "[" + ", ".join(parts) + "]"
        return self._scalar(value)

    def _value(self, value: Any, depth: int, path: tuple[str, ...]) -> str:
        pad, inner_pad = "  " * depth, "  " * (depth + 1)
        if path == ("stitches", "full") and isinstance(value, list) and value:
            rows = [value[i : i + self.width] for i in range(0, len(value), self.width)]
            body = ",\n".join(inner_pad + ", ".join(str(v) for v in row) for row in rows)
            return "[\n" + body + "\n" + pad + "]"
        if isinstance(value, dict):
            if not value:
                return "{}"
            if depth > 0:
                one_line = self._inline(value)
                if one_line is not None and len(one_line) <= self.INLINE_LIMIT:
                    return one_line
            items = [
                f"{inner_pad}{self._scalar(k)}: {self._value(v, depth + 1, (*path, k))}"
                for k, v in value.items()
            ]
            return "{\n" + ",\n".join(items) + "\n" + pad + "}"
        if isinstance(value, list):
            if not value:
                return "[]"
            one_line = self._inline(value)
            if one_line is not None and len(one_line) <= self.INLINE_LIMIT:
                return one_line
            items = [inner_pad + self._value(v, depth + 1, path) for v in value]
            return "[\n" + ",\n".join(items) + "\n" + pad + "]"
        return self._scalar(value)


# Pictures


def encode_image(rgba: NDArray[np.uint8], max_side: int) -> str:
    """A data URI for an RGBA image, shrunk to `max_side` px on its long edge.

    JPEG when fully opaque (small), PNG when it has transparency.
    """
    im = Image.fromarray(np.ascontiguousarray(rgba), mode="RGBA")
    im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    if (np.asarray(im)[..., 3] == 255).all():
        im.convert("RGB").save(buf, "JPEG", quality=85, optimize=True)
        mime = "jpeg"
    else:
        im.save(buf, "PNG", optimize=True)
        mime = "png"
    return f"data:image/{mime};base64," + base64.b64encode(buf.getvalue()).decode("ascii")
