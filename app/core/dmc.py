"""The bundled DMC reference table: DMC number to name and approximate colour."""

import csv
from dataclasses import dataclass
from functools import cache
from pathlib import Path

REFERENCE_CSV = Path(__file__).resolve().parents[2] / "data" / "dmc_reference.csv"


@dataclass(frozen=True, slots=True)
class DmcShade:
    """One DMC thread colour. `dmc` is always a string: "310", "blanc", "B5200"."""

    dmc: str
    name: str
    hex: str


def load_reference(path: Path = REFERENCE_CSV) -> dict[str, DmcShade]:
    """Read a dmc,name,hex CSV into a dict keyed by DMC number, in file order."""
    shades: dict[str, DmcShade] = {}
    with path.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            dmc = row["dmc"].strip()
            if dmc in shades:
                raise ValueError(f"Duplicate DMC number {dmc!r} in {path.name}")
            shades[dmc] = DmcShade(dmc=dmc, name=row["name"].strip(), hex=row["hex"].strip())
    return shades


@cache
def reference() -> dict[str, DmcShade]:
    """The bundled reference table, loaded once."""
    return load_reference()
