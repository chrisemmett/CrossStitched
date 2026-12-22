"""Stitch mode: progress for every stitch type, the bookmark, the log and the stats."""

from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.progress import Tally, log_stitches, stats, tally
from app.export.stitch_json import read_stitch_json, write_stitch_json

ALL_TYPES = (Path(__file__).parent / "fixtures" / "stitch" / "all_types.stitch.json").read_bytes()
# all_types: 8 full stitches, 1 half, 2 quarters, 1 three-quarter, 1 knot and a backstitch
# line 4 squares long: 17 stitches as the key counts them.
TOTAL = 17
DAY = "2026-12-22"


@pytest.fixture
def pattern_id(client: TestClient) -> int:
    r = client.post("/api/patterns/import", files={"file": ("a.stitch.json", ALL_TYPES)})
    assert r.status_code in (200, 201), r.text
    return int(r.json()["id"])


def doc(client: TestClient, pattern_id: int) -> dict:
    return client.get(f"/api/patterns/{pattern_id}").json()


def put(client: TestClient, pattern_id: int, **body: object):
    return client.put(f"/api/patterns/{pattern_id}/progress", json={"day": DAY, **body})


# Counting


def test_tally_counts_every_stitch_type() -> None:
    pattern = read_stitch_json(ALL_TYPES)
    counts = tally(pattern)
    assert (counts.done, counts.total) == (0, TOTAL)
    assert sum(counts.thread_total) == TOTAL
    assert counts.percent == 0.0


def test_log_adds_to_a_day_and_never_goes_below_nothing() -> None:
    log = log_stitches(None, "2026-12-02", 5)
    log = log_stitches(log, "2026-12-01", 3)
    log = log_stitches(log, "2026-12-02", 2)
    assert log == [{"date": "2026-12-01", "stitches": 3}, {"date": "2026-12-02", "stitches": 7}]
    assert log_stitches(log, "2026-12-01", -10) == [{"date": "2026-12-02", "stitches": 7}]
    with pytest.raises(ValueError):
        log_stitches(log, "yesterday", 1)


def test_stats_pace_counts_rest_days_and_estimates_the_finish() -> None:
    counts = Tally(done=100, total=400, thread_done=[100], thread_total=[400])
    log = [{"date": "2026-12-13", "stitches": 60}, {"date": "2026-12-22", "stitches": 40}]
    s = stats(counts, log, date(2026, 12, 22))
    assert s.per_day == 10  # 100 stitches over the ten days since the first one logged
    assert s.finish == date(2027, 1, 21)  # 300 left at 10 a day
    assert (s.days_stitched, s.best_day, s.finished) == (2, 60, False)


def test_stats_use_only_the_last_fortnight_for_the_pace() -> None:
    counts = Tally(done=0, total=1000, thread_done=[0], thread_total=[1000])
    log = [{"date": "2026-01-01", "stitches": 900}, {"date": "2026-12-22", "stitches": 28}]
    s = stats(counts, log, date(2026, 12, 22))
    assert s.per_day == 2
    assert s.best_day == 900


def test_stats_with_nothing_logged_or_nothing_left() -> None:
    nothing = stats(Tally(0, 10, [0], [10]), None, date(2026, 12, 22))
    assert nothing.per_day is None and nothing.finish is None
    done = stats(Tally(10, 10, [10], [10]), [{"date": DAY, "stitches": 10}], date(2026, 12, 22))
    assert done.finished and done.finish is None


# Saving progress


def test_marks_every_stitch_type_and_logs_the_day(client: TestClient, pattern_id: int) -> None:
    mark = {"full": [0, 1], "half": [0], "quarter": [1], "threeQuarter": [0], "back": [0]}
    r = put(client, pattern_id, mark=mark, parked=[2, 1])
    assert r.status_code == 200, r.text
    # two full, a half, a quarter, a three-quarter and four squares of backstitch
    assert r.json()["done"] == 9 and r.json()["total"] == TOTAL and r.json()["today"] == 9
    saved = doc(client, pattern_id)
    assert saved["modified"] == r.json()["modified"]
    assert saved["progress"] == {
        "full": [0, 1],
        "parked": [2, 1],
        "log": [{"date": DAY, "stitches": 9}],
    }
    assert saved["stitches"]["half"][0]["done"] is True
    assert [s.get("done") for s in saved["stitches"]["quarter"]] == [None, True]
    assert saved["stitches"]["back"][0]["done"] is True
    assert "done" not in saved["stitches"]["knot"][0]


def test_unmarking_takes_it_back_and_leaves_a_clean_file(
    client: TestClient, pattern_id: int
) -> None:
    put(client, pattern_id, mark={"full": [0], "knot": [0]}, parked=[0, 0])
    r = put(client, pattern_id, unmark={"full": [0], "knot": [0]}, parked=None)
    assert r.json()["done"] == 0 and r.json()["today"] == 0
    saved = doc(client, pattern_id)
    assert "progress" not in saved
    assert "done" not in saved["stitches"]["knot"][0]
    # and the file is the one that was imported, apart from when it was saved
    again = read_stitch_json(write_stitch_json(read_stitch_json(ALL_TYPES)))
    assert read_stitch_json(client.get(f"/api/patterns/{pattern_id}").text).knot == again.knot


def test_bookmark_is_kept_unless_it_is_sent(client: TestClient, pattern_id: int) -> None:
    put(client, pattern_id, parked=[3, 2])
    put(client, pattern_id, mark={"full": [4]})
    assert doc(client, pattern_id)["progress"]["parked"] == [3, 2]
    put(client, pattern_id, parked=None)
    assert "parked" not in doc(client, pattern_id)["progress"]


def test_marking_twice_counts_once(client: TestClient, pattern_id: int) -> None:
    put(client, pattern_id, mark={"full": [0]})
    r = put(client, pattern_id, mark={"full": [0, 3]})  # cell 3 has no stitch
    assert r.json()["done"] == 1 and r.json()["today"] == 1
    assert doc(client, pattern_id)["progress"]["full"] == [0]


def test_refuses_a_stale_page_and_a_stitch_that_is_not_there(
    client: TestClient, pattern_id: int
) -> None:
    before = doc(client, pattern_id)
    assert (
        put(client, pattern_id, base="2001-01-01T00:00:00Z", mark={"full": [0]}).status_code == 409
    )
    assert put(client, pattern_id, mark={"half": [5]}).status_code == 422
    assert put(client, pattern_id, day="tomorrow", mark={"full": [0]}).status_code == 422
    assert put(client, 9999, mark={"full": [0]}).status_code == 404
    assert doc(client, pattern_id) == before
    assert put(client, pattern_id, base=before["modified"], mark={"full": [0]}).status_code == 200


def test_progress_survives_an_edit_in_the_editor(client: TestClient, pattern_id: int) -> None:
    put(client, pattern_id, mark={"full": [0], "half": [0]}, parked=[1, 1])
    saved = doc(client, pattern_id)
    r = client.patch(
        f"/api/patterns/{pattern_id}",
        json={"stitches": {"half": saved["stitches"]["half"]}, "done": [0, 1], "day": DAY},
    )
    assert r.status_code == 200, r.text
    after = doc(client, pattern_id)
    assert after["stitches"]["half"][0]["done"] is True
    assert after["progress"]["parked"] == [1, 1]
    assert after["progress"]["log"] == [{"date": DAY, "stitches": 3}]


# The pages


def test_stitch_page_and_progress_on_the_pattern_page(client: TestClient, pattern_id: int) -> None:
    page = client.get(f"/patterns/{pattern_id}/stitch")
    assert page.status_code == 200
    assert f'data-progress-url="/api/patterns/{pattern_id}/progress"' in page.text
    assert "/static/stitch.js" in page.text
    assert client.get("/patterns/9999/stitch").status_code == 404

    html = client.get(f"/patterns/{pattern_id}").text
    assert "Start stitching" in html and f"of {TOTAL} stitches done" in html
    put(client, pattern_id, mark={"full": [0, 1, 2, 4]})
    html = client.get(f"/patterns/{pattern_id}").text
    assert "Carry on stitching" in html
    assert "<strong>4</strong> of 17 stitches done (23.5%)" in html
    assert "Days stitched" in html and "Best day" in html


def test_duplicate_from_the_pattern_page_opens_the_copy(
    client: TestClient, pattern_id: int
) -> None:
    put(client, pattern_id, mark={"full": [0]})
    r = client.post(
        f"/patterns/{pattern_id}/duplicate", data={"then": "view"}, follow_redirects=False
    )
    assert r.status_code == 303
    copy = int(r.headers["location"].split("/")[2].split("?")[0])
    assert copy != pattern_id and r.headers["location"].endswith("?done=duplicated")
    assert "This is the copy" in client.get(r.headers["location"]).text
    assert doc(client, copy)["progress"]["full"] == [0]
    # from the list of patterns it goes back to the list, as before
    r = client.post(f"/patterns/{pattern_id}/duplicate", follow_redirects=False)
    assert r.headers["location"].startswith("/?")
