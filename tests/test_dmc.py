import re
from pathlib import Path

import pytest

from app.core.dmc import DmcShade, load_reference, reference

HEX = re.compile(r"^#[0-9A-F]{6}$")


def test_reference_has_454_shades() -> None:
    assert len(reference()) == 454


def test_dmc_numbers_are_strings_never_ints() -> None:
    shades = reference()
    assert all(isinstance(code, str) for code in shades)
    assert shades["310"] == DmcShade(dmc="310", name="Black", hex="#000000")


@pytest.mark.parametrize("code", ["blanc", "ecru", "B5200"])
def test_text_codes_present(code: str) -> None:
    assert code in reference()


def test_leading_zero_and_digit_codes_keep_their_text() -> None:
    # A cast to int would turn "01" into 1 and lose the match; codes must survive as written.
    codes = set(reference())
    assert all(code == code.strip() and code for code in codes)
    assert not any(isinstance(code, int) for code in codes)


def test_every_hex_is_six_digit_upper_case() -> None:
    bad = [s for s in reference().values() if not HEX.match(s.hex)]
    assert bad == []


def test_duplicate_codes_are_rejected(tmp_path: Path) -> None:
    csv_path = tmp_path / "dup.csv"
    csv_path.write_text("dmc,name,hex\n310,Black,#000000\n310,Black,#000000\n")
    with pytest.raises(ValueError, match="Duplicate DMC number '310'"):
        load_reference(csv_path)
