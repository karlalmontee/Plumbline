from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from plumbline.api import create_app
from plumbline.api.errors import APIError, ErrorBody, ErrorCode, ErrorResponse


def _app_with_test_routes() -> FastAPI:
    app = create_app()

    @app.get("/_test/api-error")
    def raise_api_error() -> None:
        raise APIError(400, ErrorCode.BAD_REQUEST, "Bad thing.")

    @app.get("/_test/crash")
    def crash() -> None:
        raise RuntimeError("secret internal detail")

    @app.get("/_test/typed/{n}")
    def typed(n: int) -> dict[str, int]:
        return {"n": n}

    return app


@pytest.fixture
def client() -> TestClient:
    # raise_server_exceptions=False so the 500 handler's response is what the client sees.
    return TestClient(_app_with_test_routes(), raise_server_exceptions=False)


def _assert_error_shape(body: object, code: str, request_id: str) -> None:
    parsed = ErrorResponse.model_validate(body)
    assert parsed.error.code == code
    assert parsed.error.request_id == request_id
    assert parsed.error.message


def test_error_model_requires_all_fields() -> None:
    with pytest.raises(ValidationError):
        ErrorBody.model_validate({"code": "not_found", "message": "x"})


def test_error_model_rejects_unknown_code() -> None:
    with pytest.raises(ValidationError):
        ErrorBody.model_validate({"code": "made_up", "message": "x", "request_id": "r"})


def test_error_model_rejects_extra_fields() -> None:
    with pytest.raises(ValidationError):
        ErrorBody.model_validate(
            {"code": "not_found", "message": "x", "request_id": "r", "trace": "..."}
        )


def test_error_model_serialises_to_contract() -> None:
    body = ErrorResponse(error=ErrorBody(code=ErrorCode.NOT_FOUND, message="m", request_id="r"))
    assert body.model_dump(mode="json") == {
        "error": {"code": "not_found", "message": "m", "request_id": "r"}
    }


def test_unknown_route_returns_structured_404(client: TestClient) -> None:
    resp = client.get("/does-not-exist")
    assert resp.status_code == 404
    _assert_error_shape(resp.json(), "not_found", resp.headers["X-Request-ID"])


def test_wrong_method_returns_structured_405(client: TestClient) -> None:
    resp = client.post("/health")
    assert resp.status_code == 405
    _assert_error_shape(resp.json(), "method_not_allowed", resp.headers["X-Request-ID"])


def test_validation_failure_returns_structured_422(client: TestClient) -> None:
    resp = client.get("/_test/typed/not-a-number")
    assert resp.status_code == 422
    _assert_error_shape(resp.json(), "validation_error", resp.headers["X-Request-ID"])


def test_api_error_returns_its_code_and_message(client: TestClient) -> None:
    resp = client.get("/_test/api-error")
    assert resp.status_code == 400
    _assert_error_shape(resp.json(), "bad_request", resp.headers["X-Request-ID"])
    assert resp.json()["error"]["message"] == "Bad thing."


def test_unhandled_exception_returns_500_without_leaking_details(client: TestClient) -> None:
    resp = client.get("/_test/crash", headers={"X-Request-ID": "trace-me-12345"})
    assert resp.status_code == 500
    _assert_error_shape(resp.json(), "internal_error", "trace-me-12345")
    assert "secret internal detail" not in resp.text
    assert "RuntimeError" not in resp.text
