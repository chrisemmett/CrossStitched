"""Chart symbols: 60 shapes that stay distinct when printed in black and white.

Ordered from most to least distinct, so a pattern with few colours gets the
clearest symbols. Look-alikes are left out on purpose: no letter O (circle),
I or L (line), X (cross), no digits 0, 1, 6 or 9 (6 and 9 mirror each other),
and no diamond suit (clashes with the filled diamond).
"""

from collections.abc import Iterable

SYMBOLS: tuple[str, ...] = (
    # Bold shapes, filled then outlined
    "■", "●", "▲", "◆", "×", "★",
    "□", "○", "△", "◇", "+", "☆",
    "▼", "♥", "♣", "♠", "▽", "♡",
    "◐", "◑", "◒", "▶", "◀", "▷", "◁",
    # Marks and arrows
    "=", "#", "%", "&", "@", "↑", "↓", "←", "→",
    # Letters
    "A", "B", "C", "D", "E", "F", "G", "H", "K", "M",
    "N", "P", "R", "S", "T", "U", "V", "W", "Y", "Z",
    # Digits
    "2", "3", "4", "5", "7", "8",
)  # fmt: skip

MAX_SYMBOLS = len(SYMBOLS)


def assign_symbols(count: int, taken: Iterable[str] = ()) -> list[str]:
    """The first `count` symbols not already in use, in order of distinctness."""
    used = set(taken)
    free = [s for s in SYMBOLS if s not in used]
    if count > len(free):
        raise ValueError(f"Only {len(free)} chart symbols are free; a pattern can have at most 60.")
    return free[:count]
