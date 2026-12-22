"""Threads worth buying: the ranking, and the fragment under the conversion preview."""

import numpy as np
from fastapi.testclient import TestClient

from app.core.convert import Background, ConvertSettings
from app.core.dmc import reference
from app.core.suggest import picture_colours, suggest_threads
from tests.test_convert_pages import import_threads, photo, upload

REF = reference()


def halves(left: tuple[int, int, int], right: tuple[int, int, int]) -> np.ndarray:
    rgba = np.full((40, 80, 4), 255, np.uint8)
    rgba[:, :40, :3] = left
    rgba[:, 40:, :3] = right
    return rgba


def shades(*codes: str) -> list:
    return [REF[c] for c in codes]


def test_the_missing_colour_is_suggested_first() -> None:
    picture = halves((200, 30, 30), (255, 255, 255))
    owned = shades("310", "blanc")
    found = suggest_threads(
        picture, owned, shades("699", "321", "820"), ConvertSettings(width=20, colours=2)
    )
    assert [s.shade.dmc for s in found] == ["321"]  # green and blue would not help at all
    assert found[0].stitches == 100  # the red half of a 20 × 10 grid
    assert found[0].improvement > 0.75  # DMC 321 is close to this red, not exact


def test_nothing_is_suggested_when_the_threads_already_match() -> None:
    picture = halves((0, 0, 0), (252, 251, 248))
    settings = ConvertSettings(width=20, colours=2)
    assert suggest_threads(picture, shades("310", "blanc"), shades("321", "820"), settings) == []
    assert suggest_threads(picture, [], shades("321"), settings) == []
    assert suggest_threads(picture, shades("310"), [], settings) == []


def test_best_first_and_no_more_than_asked() -> None:
    rgba = np.full((30, 90, 4), 255, np.uint8)
    rgba[:, :60, :3] = (200, 30, 30)  # mostly red
    rgba[:, 60:, :3] = (30, 30, 200)  # some blue
    others = shades("321", "820", "699", "blanc")
    found = suggest_threads(rgba, shades("310", "415"), others, ConvertSettings(width=30), top=2)
    assert [s.shade.dmc for s in found] == ["321", "820"]
    assert found[0].improvement > found[1].improvement


def test_removed_background_is_not_counted() -> None:
    picture = halves((200, 30, 30), (255, 255, 255))
    settings = ConvertSettings(width=20, colours=2, background=Background(((0.1, 0.5),)))
    colours, weights = picture_colours(picture, settings)
    assert weights.sum() == 100 and len(colours) == 1  # only the white half is left
    assert suggest_threads(picture, shades("310", "blanc"), shades("321"), settings) == []


def test_preview_asks_for_suggestions_only_with_an_inventory(client: TestClient) -> None:
    upload_id = upload(client, photo())
    r = client.post(f"/convert/{upload_id}/preview", data={"width": "20"})
    assert "/suggestions" not in r.text  # every shade is available: nothing to buy
    import_threads(client, "dmc\n310\nblanc\n")
    r = client.post(f"/convert/{upload_id}/preview", data={"width": "20"})
    assert f'hx-post="/convert/{upload_id}/suggestions"' in r.text


def test_suggestions_fragment_names_threads_to_buy(client: TestClient) -> None:
    import_threads(client, "dmc\n310\nblanc\n")
    upload_id = upload(client, photo())  # red, blue and a white stripe
    r = client.post(f"/convert/{upload_id}/suggestions", data={"width": "20", "colours": "3"})
    assert r.status_code == 200
    assert "Worth buying" in r.text and "% closer" in r.text
    # With the whole picture already matched, there is nothing to show.
    import_threads(client, "dmc\n" + "\n".join(REF) + "\n")
    r = client.post(f"/convert/{upload_id}/suggestions", data={"width": "20", "colours": "3"})
    assert r.status_code == 200 and r.text.strip() == ""


def test_reconvert_suggests_too(client: TestClient) -> None:
    import_threads(client, "dmc\n310\nblanc\n")
    upload_id = upload(client, photo())
    r = client.post(f"/convert/{upload_id}", data={"width": "20"}, follow_redirects=False)
    pattern_id = r.headers["location"].rsplit("/", 1)[1]
    r = client.post(f"/patterns/{pattern_id}/reconvert/preview", data={"colours": "3"})
    assert f'hx-post="/patterns/{pattern_id}/reconvert/suggestions"' in r.text
    r = client.post(f"/patterns/{pattern_id}/reconvert/suggestions", data={"colours": "3"})
    assert "Worth buying" in r.text
