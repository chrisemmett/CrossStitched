"""The stitcher's thread inventory: CSV parsing, shade overrides and skein estimates.

Everything here is pure: plain data in, plain data out, no database or web layer.
"""

import csv
import difflib
import io
import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace

from app.core.dmc import DmcShade

DEFAULT_STITCHES_PER_SKEIN = 1600
HEX_RE = re.compile(r"^#?([0-9A-Fa-f]{6})$")
_DMC_PREFIX = re.compile(r"^dmc[\s#:-]*", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class InventoryItem:
    """One owned thread. `quantity` is skeins, or None when not given."""

    dmc: str
    quantity: float | None = None


@dataclass(frozen=True, slots=True)
class RowProblem:
    """Something wrong with one line of the CSV. `skipped` means the thread was not imported."""

    line: int
    text: str
    message: str
    skipped: bool


@dataclass(frozen=True, slots=True)
class ParseResult:
    items: list[InventoryItem]
    problems: list[RowProblem]


def _lookup_table(reference: Mapping[str, DmcShade]) -> dict[str, str]:
    """Map lower-cased codes to the canonical spelling, so "Blanc" and "b5200" match."""
    table = {code.lower(): code for code in reference}
    table["white"] = "blanc"  # DMC sells blanc as "White" in some countries
    return table


def _normalise_code(raw: str) -> str:
    code = _DMC_PREFIX.sub("", raw.strip())
    return code.strip().lower()


def _parse_quantity(raw: str) -> float | None:
    """Parse skeins: blank means not given. Raises ValueError for anything else invalid."""
    text = raw.strip()
    if not text:
        return None
    value = float(text)  # raises ValueError on rubbish
    if not math.isfinite(value) or value < 0:
        raise ValueError(text)
    return value


def resolve_dmc(raw: str, reference: Mapping[str, DmcShade]) -> str | None:
    """The DMC number a person typed, as the table spells it: "DMC 310", "Blanc" and "white"
    all work. None if there is no such shade."""
    return _lookup_table(reference).get(_normalise_code(raw))


def closest_dmc(raw: str, reference: Mapping[str, DmcShade]) -> str | None:
    """A shade whose number is nearly what was typed, for a "did you mean"."""
    lookup = _lookup_table(reference)
    hint = difflib.get_close_matches(_normalise_code(raw), lookup, n=1, cutoff=0.8)
    return lookup[hint[0]] if hint else None


def inventory_csv(items: Iterable[InventoryItem]) -> str:
    """The inventory as a `dmc,quantity` CSV that imports back to the same list."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["dmc", "quantity"])
    for item in sorted(items, key=lambda i: dmc_sort_key(i.dmc)):
        writer.writerow([item.dmc, "" if item.quantity is None else f"{item.quantity:g}"])
    return out.getvalue()


def parse_inventory_csv(text: str, reference: Mapping[str, DmcShade]) -> ParseResult:
    """Parse an inventory CSV (`dmc,quantity`, header optional).

    Never fails on bad rows: unknown DMC numbers are skipped and reported, bad
    quantities keep the thread with no quantity, and duplicates are merged with
    their quantities added together. Line numbers count from 1, header included.
    """
    lookup = _lookup_table(reference)
    rows = list(csv.reader(io.StringIO(text.lstrip("\ufeff"))))

    start = 0
    if rows and rows[0] and rows[0][0].strip().lower() in {"dmc", "dmc number", "number"}:
        start = 1

    merged: dict[str, InventoryItem] = {}
    first_line: dict[str, int] = {}
    problems: list[RowProblem] = []

    for index, row in enumerate(rows[start:], start=start + 1):
        cells = [c.strip() for c in row]
        if not any(cells):
            continue
        original = ",".join(row)
        raw_code = cells[0]
        if not raw_code:
            problems.append(RowProblem(index, original, "No DMC number on this line.", True))
            continue

        code = lookup.get(_normalise_code(raw_code))
        if code is None:
            hint = closest_dmc(raw_code, reference)
            suggestion = f" Did you mean {hint}?" if hint else ""
            message = f"DMC {raw_code} is not a known DMC colour.{suggestion}"
            problems.append(RowProblem(index, original, message, True))
            continue

        quantity: float | None = None
        raw_quantity = cells[1] if len(cells) > 1 else ""
        try:
            quantity = _parse_quantity(raw_quantity)
        except ValueError:
            message = (
                f"Quantity '{raw_quantity}' is not a number of skeins; "
                f"DMC {code} was imported without a quantity."
            )
            problems.append(RowProblem(index, original, message, False))

        if code in merged:
            previous = merged[code].quantity
            total = (previous or 0) + (quantity or 0)
            if previous is None and quantity is None:
                total = None
            merged[code] = InventoryItem(code, total)
            message = (
                f"DMC {code} is also on line {first_line[code]}; "
                "the two lines were combined and their quantities added."
            )
            problems.append(RowProblem(index, original, message, False))
        else:
            merged[code] = InventoryItem(code, quantity)
            first_line[code] = index

    return ParseResult(items=list(merged.values()), problems=problems)


def normalise_hex(value: str) -> str:
    """Return `#RRGGBB` in upper case, or raise ValueError."""
    match = HEX_RE.match(value.strip())
    if not match:
        raise ValueError(f"'{value}' is not a colour like #A1B2C3.")
    return "#" + match.group(1).upper()


def apply_overrides(
    reference: Mapping[str, DmcShade], overrides: Mapping[str, str]
) -> dict[str, DmcShade]:
    """The shades to use everywhere: the user's hex overrides win over the reference table."""
    return {
        code: replace(shade, hex=overrides[code]) if code in overrides else shade
        for code, shade in reference.items()
    }


def dmc_sort_key(code: str) -> tuple[int, int, str]:
    """Order codes as on a shade card: numbers in numeric order, then text codes."""
    return (0, int(code), "") if code.isdigit() else (1, 0, code.lower())


def skeins_needed(stitches: int, stitches_per_skein: int = DEFAULT_STITCHES_PER_SKEIN) -> int:
    """Whole skeins to buy for a stitch count, rounded up."""
    if stitches_per_skein <= 0:
        raise ValueError("stitches_per_skein must be positive")
    return math.ceil(stitches / stitches_per_skein) if stitches > 0 else 0


@dataclass(frozen=True, slots=True)
class Shortfall:
    dmc: str
    needed: int
    owned: float


def shortfalls(
    stitch_counts: Mapping[str, int],
    inventory: Mapping[str, float | None],
    stitches_per_skein: int = DEFAULT_STITCHES_PER_SKEIN,
) -> list[Shortfall]:
    """Threads where a pattern needs more skeins than are owned. Warn only, never block.

    Threads with no quantity recorded are not flagged: we cannot know.
    """
    result = []
    for code, count in stitch_counts.items():
        owned = inventory.get(code)
        if owned is None:
            continue
        needed = skeins_needed(count, stitches_per_skein)
        if needed > owned:
            result.append(Shortfall(code, needed, owned))
    return sorted(result, key=lambda s: dmc_sort_key(s.dmc))
