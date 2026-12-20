from pathlib import Path

import pytest

from app import db


def test_migrate_fresh_database_reaches_latest(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "a.db")
    assert db.schema_version(conn) == 0
    assert db.migrate(conn) == len(db.MIGRATIONS)
    conn.execute("INSERT INTO settings (key, value) VALUES ('fabric_count', '14')")
    assert conn.execute("SELECT value FROM settings").fetchone()["value"] == "14"


def test_migrate_is_idempotent(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "a.db")
    db.migrate(conn)
    assert db.migrate(conn) == len(db.MIGRATIONS)


def test_newer_database_is_refused(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "a.db")
    conn.execute(f"PRAGMA user_version = {len(db.MIGRATIONS) + 1}")
    with pytest.raises(RuntimeError, match="newer than this app"):
        db.migrate(conn)


def test_db_path_honours_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CROSSSTITCHED_DB", str(tmp_path / "x.db"))
    assert db.db_path() == tmp_path / "x.db"
