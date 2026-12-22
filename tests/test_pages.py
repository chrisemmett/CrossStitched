from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app


def test_inventory_page_empty_state(client: TestClient) -> None:
    r = client.get("/inventory")
    assert r.status_code == 200
    assert "No threads yet" in r.text


def test_inventory_upload_shows_threads_and_skipped_lines(client: TestClient) -> None:
    files = {"file": ("mine.csv", b"dmc,quantity\n310,3\n9999,1\n", "text/csv")}
    r = client.post("/inventory", files=files)
    assert r.status_code == 200
    assert "Imported 1 thread from mine.csv" in r.text
    assert "Line 3" in r.text
    assert 'id="qty-310"' in r.text and 'value="3"' in r.text
    assert "Black" in r.text


@pytest.mark.parametrize(
    "kwargs",
    [{"files": {"file": ("", b"", "text/csv")}}, {"data": {"file": ""}}, {}],
    ids=["empty-file-part", "empty-string", "nothing"],
)
def test_inventory_upload_without_file_shows_error(client: TestClient, kwargs: dict) -> None:
    r = client.post("/inventory", **kwargs)
    assert r.status_code == 200
    assert "Choose a CSV file" in r.text


def test_settings_save_stitches_per_skein(client: TestClient) -> None:
    r = client.post("/settings/skeins", data={"stitches_per_skein": "1450"})
    assert "Stitches per skein saved" in r.text
    assert 'value="1450"' in r.text


def test_settings_reject_bad_stitches_per_skein(client: TestClient) -> None:
    r = client.post("/settings/skeins", data={"stitches_per_skein": "lots"})
    assert "whole number from 100 to 20,000" in r.text


def test_settings_override_and_reset(client: TestClient) -> None:
    r = client.post("/settings/shades", data={"dmc": "310", "hex": "#222222"})
    assert "DMC 310 now shows as #222222" in r.text
    r = client.post("/settings/shades/310/reset")
    assert r.status_code == 200  # followed the redirect back to settings
    assert "You haven't changed any colours" in r.text


def test_settings_override_unknown_code(client: TestClient) -> None:
    r = client.post("/settings/shades", data={"dmc": "9999", "hex": "#222222"})
    assert "DMC 9999 is not a known DMC colour" in r.text


def test_overrides_survive_a_restart(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CROSSSTITCHED_DB", str(tmp_path / "restart.db"))
    with TestClient(app) as first:
        first.put("/api/shades/310", json={"hex": "#123456"})
        first.put("/api/inventory", files={"file": ("a.csv", b"310,2\n", "text/csv")})
    with TestClient(app) as second:
        assert second.get("/api/inventory").json()["threads"][0]["hex"] == "#123456"


def test_settings_page_links_to_the_source(client: TestClient) -> None:
    page = client.get("/settings").text
    assert "Made with AI, for human creativity." in page
    assert 'href="https://github.com/chrisemmett/CrossStitched"' in page
