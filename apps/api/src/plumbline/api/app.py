"""FastAPI application factory."""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel
from starlette.requests import Request
from starlette.responses import JSONResponse

from plumbline import __version__
from plumbline.api.errors import ErrorCode, ErrorResponse, error_response, install_error_handlers
from plumbline.api.request_id import RequestIDMiddleware
from plumbline.security.secrets import install_secret_log_filter

ReadinessCheck = Callable[[], bool]


class HealthResponse(BaseModel):
    status: Literal["ok"]
    version: str


class ReadyResponse(BaseModel):
    status: Literal["ready"]
    checks: dict[str, bool]


def create_app(readiness_checks: dict[str, ReadinessCheck] | None = None) -> FastAPI:
    """Build the API.

    ``readiness_checks`` maps a check name to a zero-argument callable. ``/ready`` returns 200 only
    when every check passes. The DB and index checks are registered once those components exist
    (spec section 13); until then the app is ready as soon as it starts.
    """
    checks: dict[str, ReadinessCheck] = dict(readiness_checks or {})
    install_secret_log_filter()

    app = FastAPI(
        title="Plumbline API",
        version=__version__,
        responses={500: {"model": ErrorResponse}},
    )
    app.add_middleware(RequestIDMiddleware)
    install_error_handlers(app)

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
