"""Production ASGI entrypoint configured from environment variables (step 50)."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI

from plumbline.api.app import create_app
from plumbline.db.connection import apply_migrations, connect
from plumbline.db.store import Store


def _load_local_dotenv() -> None:
    """Load key=value pairs from a local ``.env`` file if present (never overrides existing env)."""
    env_file = Path(".env")
    if not env_file.is_file():
        return
    for raw_line in env_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, value)


def create_app_from_env() -> FastAPI:
    """Create a FastAPI app backed by ``PLUMBLINE_DB`` (default: ``.plumbline/plumbline.db``)."""
    _load_local_dotenv()
    raw_db = os.environ.get("PLUMBLINE_DB", ".plumbline/plumbline.db").strip()
    if raw_db and raw_db != ":memory:":
        db_path = Path(raw_db)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = connect(db_path)
    else:
        conn = connect(":memory:")
    apply_migrations(conn)
    store = Store(conn)
    return create_app(store=store)


app = create_app_from_env()
