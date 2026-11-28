from __future__ import annotations

from fastapi.testclient import TestClient

from plumbline import __version__
from plumbline.api import create_app


def test_health_returns_ok_and_version() -> None:
    client = TestClient(create_app())
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "version": __version__}


def test_ready_default_checks_db_and_index() -> None:
    client = TestClient(create_app())
    resp = client.get("/ready")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ready", "checks": {"db": True, "index": True}}


def test_ready_returns_503_when_db_connection_is_closed() -> None:
    from plumbline.db.connection import apply_migrations, connect
    from plumbline.db.store import Store

    conn = connect(":memory:")
    apply_migrations(conn)
    store = Store(conn)
    client = TestClient(create_app(store=store))
    conn.close()
    resp = client.get("/ready")
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "not_ready"


def test_ready_reports_passing_checks() -> None:
    client = TestClient(create_app({"db": lambda: True, "index": lambda: True}))
    resp = client.get("/ready")
    assert resp.status_code == 200
    assert resp.json()["checks"] == {"db": True, "index": True}


def test_ready_returns_503_structured_error_when_a_check_fails() -> None:
    client = TestClient(create_app({"db": lambda: True, "index": lambda: False}))
    resp = client.get("/ready")
    assert resp.status_code == 503
    error = resp.json()["error"]
    assert error["code"] == "not_ready"
    assert "index" in error["message"]
    assert "db" not in error["message"]
    assert error["request_id"] == resp.headers["X-Request-ID"]


def test_ready_treats_crashing_check_as_not_ready() -> None:
    def boom() -> bool:
        raise RuntimeError("db exploded")

    client = TestClient(create_app({"db": boom}))
    resp = client.get("/ready")
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "not_ready"
    assert "exploded" not in resp.text
