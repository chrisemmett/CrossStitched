import pytest

from app.core.dmc import DmcShade, reference
from app.core.inventory import (
    InventoryItem,
    Shortfall,
    apply_overrides,
    dmc_sort_key,
    normalise_hex,
    parse_inventory_csv,
    shortfalls,
    skeins_needed,
)


def parse(text: str):
    return parse_inventory_csv(text, reference())


# Parsing: the happy path


def test_basic_file_with_header() -> None:
    result = parse("dmc,quantity\n310,3\nblanc,2\n3865,0.5\n")
    assert result.items == [
        InventoryItem("310", 3.0),
        InventoryItem("blanc", 2.0),
        InventoryItem("3865", 0.5),
    ]
    assert result.problems == []


def test_codes_stay_strings() -> None:
    result = parse("dmc\n310\n")
    assert result.items[0].dmc == "310"
    assert isinstance(result.items[0].dmc, str)


def test_header_is_optional() -> None:
    assert parse("310,3\n").items == [InventoryItem("310", 3.0)]


def test_blank_quantity_and_missing_column_mean_not_set() -> None:
    result = parse("dmc,quantity\n310,\n321\n")
    assert result.items == [InventoryItem("310", None), InventoryItem("321", None)]
    assert result.problems == []


# Parsing: edge cases from the epic


def test_whitespace_is_trimmed() -> None:
    result = parse("dmc,quantity\n  310 ,  3 \n\t321\t,1\n")
    assert result.items == [InventoryItem("310", 3.0), InventoryItem("321", 1.0)]


@pytest.mark.parametrize(
    ("written", "canonical"),
    [
        ("Blanc", "blanc"),
        ("BLANC", "blanc"),
        ("White", "blanc"),
        ("ECRU", "ecru"),
        ("b5200", "B5200"),
        ("DMC 310", "310"),
        ("dmc310", "310"),
    ],
)
def test_case_and_prefixes_are_forgiven(written: str, canonical: str) -> None:
    result = parse(f"dmc,quantity\n{written},1\n")
    assert result.items == [InventoryItem(canonical, 1.0)]
    assert result.problems == []


def test_byte_order_mark_is_ignored() -> None:
    result = parse("\ufeffdmc,quantity\n310,1\n")
    assert result.items == [InventoryItem("310", 1.0)]
    assert result.problems == []


def test_duplicates_are_merged_and_quantities_added() -> None:
    result = parse("dmc,quantity\n310,1\n321,2\n310,0.5\n")
    assert result.items == [InventoryItem("310", 1.5), InventoryItem("321", 2.0)]
    [note] = result.problems
    assert note.line == 4
    assert not note.skipped
    assert "also on line 2" in note.message


def test_duplicate_with_one_quantity_blank_keeps_the_other() -> None:
    result = parse("310,\n310,2\n")
    assert result.items == [InventoryItem("310", 2.0)]


def test_duplicate_with_both_blank_stays_not_set() -> None:
    result = parse("310\nblanc\n310\n")
    assert result.items[0] == InventoryItem("310", None)


def test_unknown_numbers_are_skipped_with_line_numbers() -> None:
    result = parse("dmc,quantity\n310,1\n9999,2\n321,1\n")
    assert [i.dmc for i in result.items] == ["310", "321"]
    [problem] = result.problems
    assert problem.line == 3
    assert problem.skipped
    assert problem.text == "9999,2"
    assert "DMC 9999 is not a known DMC colour" in problem.message


def test_close_typo_gets_a_suggestion() -> None:
    [problem] = parse("blnac,1\n").problems
    assert "Did you mean blanc?" in problem.message


def test_bad_quantity_keeps_thread_without_quantity() -> None:
    result = parse("dmc,quantity\n310,lots\n321,-1\n")
    assert result.items == [InventoryItem("310", None), InventoryItem("321", None)]
    assert [p.line for p in result.problems] == [2, 3]
    assert not any(p.skipped for p in result.problems)


def test_blank_lines_are_ignored_but_line_numbers_still_count() -> None:
    result = parse("dmc,quantity\n\n310,1\n\n0000,1\n")
    assert result.problems[0].line == 5


def test_missing_code_is_reported() -> None:
    [problem] = parse("dmc,quantity\n,3\n").problems
    assert problem.skipped
    assert problem.message == "No DMC number on this line."


def test_empty_file_gives_empty_result() -> None:
    result = parse("")
    assert result.items == []
    assert result.problems == []


# Overrides


def test_overrides_win_over_reference() -> None:
    ref = {"310": DmcShade("310", "Black", "#000000"), "321": DmcShade("321", "Red", "#C72B3B")}
    merged = apply_overrides(ref, {"310": "#111111"})
    assert merged["310"] == DmcShade("310", "Black", "#111111")
    assert merged["321"] is ref["321"]


@pytest.mark.parametrize(("raw", "expected"), [("#a1b2c3", "#A1B2C3"), ("A1B2C3", "#A1B2C3")])
def test_normalise_hex(raw: str, expected: str) -> None:
    assert normalise_hex(raw) == expected


@pytest.mark.parametrize("raw", ["#abc", "red", "#GGGGGG", ""])
def test_normalise_hex_rejects(raw: str) -> None:
    with pytest.raises(ValueError):
        normalise_hex(raw)


# Sorting and skeins


def test_sort_numbers_numerically_then_text_codes() -> None:
    codes = ["blanc", "3865", "310", "B5200", "ecru", "57"]
    assert sorted(codes, key=dmc_sort_key) == ["57", "310", "3865", "B5200", "blanc", "ecru"]


@pytest.mark.parametrize(
    ("stitches", "expected"), [(0, 0), (1, 1), (1600, 1), (1601, 2), (4800, 3)]
)
def test_skeins_needed_rounds_up(stitches: int, expected: int) -> None:
    assert skeins_needed(stitches) == expected


def test_skeins_needed_uses_custom_rate() -> None:
    assert skeins_needed(1000, stitches_per_skein=500) == 2


def test_shortfalls_warn_only_where_quantity_known() -> None:
    counts = {"310": 4000, "321": 1000, "blanc": 9000}
    owned = {"310": 2.0, "321": 1.0, "blanc": None}
    assert shortfalls(counts, owned) == [Shortfall("310", needed=3, owned=2.0)]
