from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("CROSSSTITCHED_DB", str(tmp_path / "test.db"))
    from app.main import app

    with TestClient(app) as c:
        yield c
