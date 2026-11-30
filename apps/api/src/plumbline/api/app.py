"""FastAPI application factory."""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from starlette.requests import Request
from starlette.responses import JSONResponse

from plumbline import __version__
from plumbline.api.errors import ErrorCode, ErrorResponse, error_response, install_error_handlers
from plumbline.api.rate_limit import InMemoryRateLimiter
from plumbline.api.request_id import RequestIDMiddleware
from plumbline.api.routes_ask import build_ask_router
from plumbline.api.routes_diff import build_diff_router
from plumbline.api.routes_graph import build_graph_router
from plumbline.api.routes_impact import build_impact_router
from plumbline.api.routes_ingest import build_ingest_router
from plumbline.db.connection import apply_migrations, connect
from plumbline.db.store import Store
from plumbline.ingest.pipeline import IndexingService
from plumbline.llm.provider import LLMProvider
from plumbline.security.secrets import install_secret_log_filter

ReadinessCheck = Callable[[], bool]


class HealthResponse(BaseModel):
    status: Literal["ok"]
    version: str


class ReadyResponse(BaseModel):
    status: Literal["ready"]
    checks: dict[str, bool]


def default_readiness_checks(store: Store) -> dict[str, ReadinessCheck]:
    """Return built-in readiness checks for SQLite DB schema and lexical index availability."""
    required_tables = {"repositories", "revisions", "files", "symbols", "edges", "chunks"}

    def _check_db() -> bool:
        row = store.conn.execute("SELECT 1").fetchone()
        if row is None or int(row[0]) != 1:
            return False
        tables = {
            str(r[0])
            for r in store.conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        return required_tables.issubset(tables)

    def _check_index() -> bool:
        # Verify chunks/symbols tables are queryable and SQLite FTS5 is compiled in.
        store.conn.execute("SELECT COUNT(*) FROM chunks").fetchone()
        store.conn.execute("SELECT COUNT(*) FROM symbols").fetchone()
        fts_row = store.conn.execute(
            "SELECT 1 FROM pragma_compile_options WHERE compile_options LIKE 'ENABLE_FTS5%'"
        ).fetchone()
        return fts_row is not None

    return {"db": _check_db, "index": _check_index}


def create_app(
    readiness_checks: dict[str, ReadinessCheck] | None = None,
    *,
    store: Store | None = None,
    indexing_service: IndexingService | None = None,
    llm_provider: LLMProvider | None = None,
    ask_rate_limiter: InMemoryRateLimiter | None = None,
    snapshot_root_resolver: Callable[[int], Path | None] | None = None,
) -> FastAPI:
    """Build the API.

    ``readiness_checks`` maps a check name to a zero-argument callable. ``/ready`` returns 200 only
    when every check passes. When omitted, default ``db`` and ``index`` checks are registered.
    """
    install_secret_log_filter()

    if store is None:
        conn = connect(":memory:")
        apply_migrations(conn)
        store = Store(conn)
    checks: dict[str, ReadinessCheck] = (
        dict(readiness_checks) if readiness_checks is not None else default_readiness_checks(store)
    )
    indexer = indexing_service or IndexingService(store)

    app = FastAPI(
        title="Plumbline API",
        version=__version__,
        responses={500: {"model": ErrorResponse}},
    )
    raw_origins = os.environ.get(
        "PLUMBLINE_CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000"
    )
    cors_origins = [o.strip().rstrip("/") for o in raw_origins.split(",") if o.strip()]
    cors_origin_regex = os.environ.get("PLUMBLINE_CORS_ORIGIN_REGEX", "").strip() or None
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_origin_regex=cors_origin_regex,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
    )
    app.add_middleware(RequestIDMiddleware)
    install_error_handlers(app)
    app.include_router(build_ingest_router(store, indexer))
    app.include_router(build_graph_router(store))
    app.include_router(build_diff_router(store))
    app.include_router(build_impact_router(store))
    app.include_router(
        build_ask_router(
            store,
            llm_provider=llm_provider,
            rate_limiter=ask_rate_limiter,
            snapshot_root_resolver=snapshot_root_resolver,
        )
    )

    @app.get("/health", response_model=HealthResponse, tags=["ops"])
    def health() -> HealthResponse:
        """Liveness: the process is up and serving requests."""
        return HealthResponse(status="ok", version=__version__)

    @app.get(
        "/ready",
        response_model=ReadyResponse,
        responses={503: {"model": ErrorResponse}},
        tags=["ops"],
    )
    def ready(request: Request) -> ReadyResponse | JSONResponse:
        """Readiness: every registered dependency check passes."""
        results: dict[str, bool] = {}
        for name, check in checks.items():
            try:
                results[name] = bool(check())
            except Exception:  # a crashing check means "not ready", never a 500
                results[name] = False
        failed = sorted(name for name, ok in results.items() if not ok)
        if failed:
            return error_response(
                request, 503, ErrorCode.NOT_READY, f"Not ready: {', '.join(failed)}."
            )
        return ReadyResponse(status="ready", checks=results)

    return app
