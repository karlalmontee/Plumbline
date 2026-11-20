"""Request-ID middleware.

Every request gets an ID, either a well-formed one supplied by the client in ``X-Request-ID`` or a
freshly generated one. The ID is stored on ``request.state.request_id`` and echoed in the response
header so logs, errors and clients can be correlated.
"""

from __future__ import annotations

import re
import uuid

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

REQUEST_ID_HEADER = "X-Request-ID"

# Accept only short, boring IDs from clients so the header cannot be used to inject into logs.
_VALID_CLIENT_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")


def new_request_id() -> str:
    return uuid.uuid4().hex


def get_request_id(request: Request) -> str:
    """Return the request ID for ``request``, generating one if the middleware did not run."""
    rid = getattr(request.state, "request_id", None)
    if isinstance(rid, str):
        return rid
    rid = new_request_id()
    request.state.request_id = rid
    return rid


class RequestIDMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        supplied = request.headers.get(REQUEST_ID_HEADER, "")
        rid = supplied if _VALID_CLIENT_ID.fullmatch(supplied) else new_request_id()
        request.state.request_id = rid
        response = await call_next(request)
        response.headers[REQUEST_ID_HEADER] = rid
        return response
