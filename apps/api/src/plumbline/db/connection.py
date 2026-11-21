"""SQLite connection and migration runner.

Foreign keys are OFF by default in SQLite, per connection. ``connect`` always turns them on, and
``apply_migrations`` refuses to run on a connection where they are off.
"""

from __future__ import annotations

import sqlite3
from importlib.resources import files
from pathlib import Path

_MIGRATIONS_PACKAGE = "plumbline.db.migrations"


def connect(path: str | Path = ":memory:") -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if str(path) != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
    return conn


def foreign_keys_enabled(conn: sqlite3.Connection) -> bool:
    row = conn.execute("PRAGMA foreign_keys").fetchone()
    return bool(row[0])


def _migration_scripts() -> list[tuple[str, str]]:
    scripts = [
        (res.name.removesuffix(".sql"), res.read_text(encoding="utf-8"))
        for res in files(_MIGRATIONS_PACKAGE).iterdir()
        if res.name.endswith(".sql")
    ]
    return sorted(scripts)


def apply_migrations(conn: sqlite3.Connection) -> list[str]:
    """Apply pending migrations in name order, each in its own transaction.

    Returns the versions applied by this call (empty when already up to date).
    """
    if not foreign_keys_enabled(conn):
        raise RuntimeError("foreign keys must be enabled before migrating; use db.connect()")

    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        " version TEXT PRIMARY KEY,"
        " applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')))"
    )
    conn.commit()
    applied = {row[0] for row in conn.execute("SELECT version FROM schema_migrations")}

    newly_applied: list[str] = []
    for version, sql in _migration_scripts():
        if version in applied:
            continue
        try:
            # executescript commits any pending transaction first; BEGIN keeps the migration and
            # its bookkeeping row atomic.
            conn.executescript(f"BEGIN;\n{sql}\n")
            conn.execute("INSERT INTO schema_migrations (version) VALUES (?)", (version,))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        newly_applied.append(version)

    violations = conn.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise RuntimeError(f"foreign key violations after migration: {len(violations)}")
    return newly_applied
