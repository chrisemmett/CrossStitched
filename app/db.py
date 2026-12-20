"""SQLite access and schema migrations.

Migrations are numbered by their position in MIGRATIONS and tracked with
SQLite's `user_version` pragma. Only ever append to the list.
"""

import os
import sqlite3
from pathlib import Path

DEFAULT_DB_PATH = Path(__file__).resolve().parents[1] / "instance" / "crossstitched.db"

MIGRATIONS: list[str] = [
    # 1: settings, a key-value store for app-wide preferences.
    """
    CREATE TABLE settings (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    """,
]


def db_path() -> Path:
    """Where the database lives; override with the CROSSSTITCHED_DB environment variable."""
    return Path(os.environ.get("CROSSSTITCHED_DB", DEFAULT_DB_PATH))


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    """Open a connection with foreign keys on and rows addressable by column name."""
    target = Path(path) if path is not None else db_path()
    if str(target) != ":memory:":
        target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def schema_version(conn: sqlite3.Connection) -> int:
    return conn.execute("PRAGMA user_version").fetchone()[0]


def migrate(conn: sqlite3.Connection) -> int:
    """Apply any migrations not yet run, each in its own transaction. Returns the new version."""
    current = schema_version(conn)
    if current > len(MIGRATIONS):
        raise RuntimeError(
            f"Database is at schema version {current}, newer than this app ({len(MIGRATIONS)})."
        )
    for version, sql in enumerate(MIGRATIONS[current:], start=current + 1):
        with conn:
            conn.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;")
    return schema_version(conn)
