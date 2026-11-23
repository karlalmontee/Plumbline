"""Tests for FastAPI/Flask route extraction, ROUTES_TO edges, and coverage (step 18)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from plumbline.api import create_app
from plumbline.db.connection import apply_migrations, connect
from plumbline.db.models import (
    EdgeOrigin,
    EdgeType,
    FileIn,
    RepositoryIn,
    RevisionIn,
    RevisionStatus,
)
from plumbline.db.store import Store
from plumbline.ingest import collect_revision_edges, persist_parsed_revision
from plumbline.ingest.scanner import ScanLimits, scan_snapshot
from plumbline.parser import ParserRegistry, PythonTreeSitterParser, parse_snapshot

PY_ROUTES_ROOT = Path(__file__).resolve().parents[3] / "fixtures" / "py_routes"


def test_extracts_fastapi_and_flask_routes_and_flags_unsupported_frameworks() -> None:
    report = scan_snapshot(PY_ROUTES_ROOT, ScanLimits())
    registry = ParserRegistry([PythonTreeSitterParser()])
    results, coverage = parse_snapshot(PY_ROUTES_ROOT, report.allowed, registry)
    by_path = {r.path: r for r in results}

    # FastAPI routes
    fa_routes = by_path["web/fastapi_app.py"].routes
    assert [(r.framework, r.http_methods, r.route_path, r.handler_symbol) for r in fa_routes] == [
        ("fastapi", ("GET",), "/users/{user_id}", "web.fastapi_app.read_user"),
        ("fastapi", ("POST",), "/orders", "web.fastapi_app.submit_order"),
        ("fastapi", ("GET", "POST"), "/items", "web.fastapi_app.handle_items"),
    ]
    assert by_path["web/fastapi_app.py"].unsupported_frameworks == ()

    # Flask routes
    fl_routes = by_path["web/flask_app.py"].routes
    assert [(r.framework, r.http_methods, r.route_path, r.handler_symbol) for r in fl_routes] == [
        ("flask", ("GET",), "/health", "web.flask_app.health_check"),
        ("flask", ("POST",), "/orders", "web.flask_app.flask_create_order"),
        ("flask", ("GET",), "/users/<int:user_id>", "web.flask_app.flask_get_user"),
    ]
    assert by_path["web/flask_app.py"].unsupported_frameworks == ()

    # Unsupported framework (Django) emits no guessed routes and is listed in coverage
    dj = by_path["web/django_views.py"]
    assert dj.routes == ()
    assert dj.unsupported_frameworks == ("django",)
    assert coverage.unsupported_frameworks == ["django"]


def test_routes_to_edges_and_overview_entry_points_end_to_end() -> None:
    conn = connect(":memory:")
    apply_migrations(conn)
    store = Store(conn)

    repo = store.add_repository(
        RepositoryIn(canonical_url="https://github.com/owner/routes", display_name="owner/routes")
    )
    rev = store.add_revision(
        RevisionIn(
            repository_id=repo.id,
            commit_sha="e" * 40,
            parser_version="0.3.0",
            config_hash="cfg-routes",
        )
    )

    report = scan_snapshot(PY_ROUTES_ROOT, ScanLimits())
    store.save_files_atomic(
        rev.id,
        [
            FileIn(
                revision_id=rev.id,
                path=af.path,
                language=af.language,
                size_bytes=af.size_bytes,
                content_hash=af.content_hash,
            )
            for af in report.allowed
        ],
    )

    registry = ParserRegistry([PythonTreeSitterParser()])
    results, coverage = parse_snapshot(PY_ROUTES_ROOT, report.allowed, registry)
    edges = collect_revision_edges(results)
    store.update_file_parse_statuses(rev.id, {r.path: r.parse_status for r in results})
    store.set_revision_parser_coverage(rev.id, coverage)
    persist_parsed_revision(store, rev.id, PY_ROUTES_ROOT, report.allowed, results, edges)
    store.set_revision_status(rev.id, RevisionStatus.READY)

    # Check persisted ROUTES_TO edges in SQLite
    syms_by_id = {s.id: s.qualified_name for s in store.list_symbols(rev.id)}
    route_edges = store.list_edges(rev.id, EdgeType.ROUTES_TO)
    route_pairs = {
        (syms_by_id[e.source_id], syms_by_id[e.target_id], e.origin) for e in route_edges
    }

    # Module -> handler ROUTES_TO edges (origin=parser)
    assert ("web.fastapi_app", "web.fastapi_app.read_user", EdgeOrigin.PARSER) in route_pairs
    assert ("web.fastapi_app", "web.fastapi_app.submit_order", EdgeOrigin.PARSER) in route_pairs
    assert ("web.fastapi_app", "web.fastapi_app.handle_items", EdgeOrigin.PARSER) in route_pairs
    assert ("web.flask_app", "web.flask_app.health_check", EdgeOrigin.PARSER) in route_pairs
    assert ("web.flask_app", "web.flask_app.flask_create_order", EdgeOrigin.PARSER) in route_pairs
    assert ("web.flask_app", "web.flask_app.flask_get_user", EdgeOrigin.PARSER) in route_pairs

    # Handler -> service call ROUTES_TO edges when resolvable (origin=resolver)
    assert (
        "web.fastapi_app.read_user",
        "web.service.get_user",
        EdgeOrigin.RESOLVER,
    ) in route_pairs
    assert (
        "web.fastapi_app.submit_order",
        "web.service.create_order",
        EdgeOrigin.RESOLVER,
    ) in route_pairs
    assert (
        "web.flask_app.flask_create_order",
        "web.service.create_order",
        EdgeOrigin.RESOLVER,
    ) in route_pairs
    assert (
        "web.flask_app.flask_get_user",
        "web.service.get_user",
        EdgeOrigin.RESOLVER,
    ) in route_pairs

    # Django module has no guessed ROUTES_TO edges
    assert not any(src.startswith("web.django_views") for src, _dst, _orig in route_pairs)

    # Overview endpoint lists all FastAPI and Flask routes as entry points and reports Django
    client = TestClient(create_app(store=store))
    ov_resp = client.get(f"/api/revisions/{rev.id}/overview")
    assert ov_resp.status_code == 200
    ov = ov_resp.json()

    assert ov["parser_coverage"]["unsupported_frameworks"] == ["django"]
    assert ov["edge_counts_by_type"]["ROUTES_TO"] == len(route_edges)

    route_entry_qnames = {
        ep["qualified_name"] for ep in ov["entry_points"] if ep["kind"] == "route"
    }
    assert route_entry_qnames == {
        "web.fastapi_app.read_user",
        "web.fastapi_app.submit_order",
        "web.fastapi_app.handle_items",
        "web.flask_app.health_check",
        "web.flask_app.flask_create_order",
        "web.flask_app.flask_get_user",
    }
