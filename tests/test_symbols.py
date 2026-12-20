import pytest

from app.core.symbols import MAX_SYMBOLS, SYMBOLS, assign_symbols


def test_sixty_distinct_symbols() -> None:
    assert MAX_SYMBOLS == 60
    assert len(set(SYMBOLS)) == 60


@pytest.mark.parametrize("confusable", ["O", "0", "I", "l", "1", "X", "6", "9", "♦"])
def test_look_alikes_are_left_out(confusable: str) -> None:
    assert confusable not in SYMBOLS


def test_assign_takes_most_distinct_first() -> None:
    assert assign_symbols(3) == ["■", "●", "▲"]


def test_assign_skips_symbols_in_use() -> None:
    assert assign_symbols(2, taken={"■", "▲"}) == ["●", "◆"]


def test_assign_refuses_more_than_sixty() -> None:
    with pytest.raises(ValueError, match="at most 60"):
        assign_symbols(61)
