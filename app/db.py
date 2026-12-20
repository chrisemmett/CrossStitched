"""SQLite access and schema migrations.

Migrations are numbered by their position in MIGRATIONS and tracked with
SQLite's `user_version` pragma. Only ever append to the list.
"""

import os
import sqlite3
from collections.abc import Iterable, Iterator
from pathlib import Path

from app.core.inventory import InventoryItem

DEFAULT_DB_PATH = Path(__file__).resolve().parents[1] / "instance" / "crossstitched.db"

MIGRATIONS: list[str] = [
    # 1: settings, a key-value store for app-wide preferences.
    """
    CREATE TABLE settings (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    """,
    # 2: her thread inventory, and her corrections to reference colours.
    """
    CREATE TABLE inventory (
        dmc      TEXT PRIMARY KEY,
        quantity REAL CHECK (quantity IS NULL OR quantity >= 0)
    );
    CREATE TABLE shade_overrides (
        dmc TEXT PRIMARY KEY,
        hex TEXT NOT NULL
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
    # FastAPI may open a request's connection in a worker thread and use it in another;
    # each connection still serves only one request, so sharing across threads is safe.
    conn = sqlite3.connect(target, check_same_thread=False)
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


def get_connection() -> Iterator[sqlite3.Connection]:
    """FastAPI dependency: one connection per request, closed afterwards."""
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


# Inventory


def get_inventory(conn: sqlite3.Connection) -> list[InventoryItem]:
    rows = conn.execute("SELECT dmc, quantity FROM inventory").fetchall()
    return [InventoryItem(r["dmc"], r["quantity"]) for r in rows]


def replace_inventory(conn: sqlite3.Connection, items: Iterable[InventoryItem]) -> None:
    """Swap the whole inventory for a new one, atomically."""
    with conn:
        conn.execute("DELETE FROM inventory")
        conn.executemany(
            "INSERT INTO inventory (dmc, quantity) VALUES (?, ?)",
            [(item.dmc, item.quantity) for item in items],
        )


# Shade overrides


def get_overrides(conn: sqlite3.Connection) -> dict[str, str]:
    return {r["dmc"]: r["hex"] for r in conn.execute("SELECT dmc, hex FROM shade_overrides")}


def set_override(conn: sqlite3.Connection, dmc: str, hex_value: str) -> None:
    with conn:
        conn.execute(
            "INSERT INTO shade_overrides (dmc, hex) VALUES (?, ?) "
            "ON CONFLICT(dmc) DO UPDATE SET hex = excluded.hex",
            (dmc, hex_value),
        )


def clear_override(conn: sqlite3.Connection, dmc: str) -> bool:
    """Remove an override. Returns False if there was none."""
    with conn:
        cur = conn.execute("DELETE FROM shade_overrides WHERE dmc = ?", (dmc,))
    return cur.rowcount > 0


# Settings


def get_setting(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return None if row is None else row["value"]


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    with conn:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
