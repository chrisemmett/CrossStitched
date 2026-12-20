import numpy as np
import pytest

from app.core.convert import ConversionResult, ConvertSettings
from app.core.dmc import reference
from app.core.pattern import (
    BackStitch,
    HalfStitch,
    Knot,
    Pattern,
    Source,
    Thread,
    pattern_from_conversion,
    reconvert,
)

NOW = "2026-12-20T20:00:00Z"
LATER = "2026-12-21T09:00:00Z"


def shade(code: str):
    return reference()[code]


def result(grid: list[list[int]], codes: list[str]) -> ConversionResult:
    g = np.array(grid, dtype=np.int16)
    counts = [int((g == i).sum()) for i in range(len(codes))]
    return ConversionResult(g, [shade(c) for c in codes], counts, 0)


@pytest.fixture
def pattern() -> Pattern:
    p = pattern_from_conversion(
        result([[0, 1, 2], [0, 1, 2]], ["310", "321", "blanc"]),
        name="Test",
        settings=ConvertSettings(width=20, colours=3),
        thumbnail="data:image/png;base64,AA==",
        now=NOW,
    )
    p.half.append(HalfStitch(x=1, y=0, t=1, dir="/"))
    p.back.append(BackStitch(t=2, points=[(0, 0), (3, 2)]))
    p.knot.append(Knot(x=1.5, y=1.5, t=0, wraps=2))
    p.full[0, 1] = -1
    return p


def test_reconvert_keeps_other_stitches_and_their_threads(pattern: Pattern) -> None:
    new = reconvert(
        pattern,
        result([[0, 0, 1], [1, 1, 0]], ["3865", "310"]),
        ConvertSettings(width=20, colours=2),
        now=LATER,
    )
    codes = [t.dmc for t in new.palette]
    assert codes == ["3865", "310", "321", "blanc"]
    # 310 keeps its symbol, the newcomer gets one not already used.
    old_symbols = {t.dmc: t.symbol for t in pattern.palette}
    assert new.palette[1].symbol == old_symbols["310"]
    assert new.palette[0].symbol not in {t.symbol for t in new.palette[1:]}
    assert len({t.symbol for t in new.palette}) == 4
    # Indices follow their threads.
    assert new.palette[new.half[0].t].dmc == "321"
    assert new.palette[new.back[0].t].dmc == "blanc"
    assert new.palette[new.knot[0].t].dmc == "310"
    # The half stitch's cell stays empty in full.
    assert new.full[0, 1] == -1
    assert new.full.tolist() == [[0, -1, 1], [1, 1, 0]]
    assert new.modified == LATER
    assert new.settings.colours == 2


def test_reconvert_does_not_touch_the_original(pattern: Pattern) -> None:
    before = pattern.full.copy()
    reconvert(pattern, result([[0, 0, 0], [0, 0, 0]], ["3865"]), ConvertSettings(width=20))
    assert (pattern.full == before).all()
    assert pattern.half[0].t == 1


def test_reconvert_refuses_a_different_size(pattern: Pattern) -> None:
    with pytest.raises(ValueError, match="same width"):
        reconvert(pattern, result([[0, 0]], ["310"]), ConvertSettings(width=20))


def test_reconvert_refuses_more_than_60_threads() -> None:
    codes = [c for c in reference() if c.isdigit()][:61]
    grid = np.arange(60, dtype=np.int16).reshape(1, 60)
    base = Pattern(
        name="Wide",
        created=NOW,
        modified=NOW,
        full=np.full((1, 60), -1, np.int16),
        palette=[Thread(codes[60], "x", "#000000", "●")],
        source=Source(thumbnail="data:image/png;base64,AA=="),
        knot=[Knot(x=0, y=0, t=0, wraps=1)],
    )
    new = result(grid.tolist(), codes[:60])
    with pytest.raises(ValueError, match="limit is 60"):
        reconvert(base, new, ConvertSettings(width=20, colours=60))
