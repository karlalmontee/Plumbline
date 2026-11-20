from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from plumbline.api import create_app

HEX32 = re.compile(r"^[0-9a-f]{32}$")


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def test_generates_request_id_when_absent(client: TestClient) -> None:
    resp = client.get("/health")
    assert HEX32.fullmatch(resp.headers["X-Request-ID"])


def test_each_request_gets_a_distinct_id(client: TestClient) -> None:
    a = client.get("/health").headers["X-Request-ID"]
    b = client.get("/health").headers["X-Request-ID"]
    assert a != b


def test_echoes_well_formed_client_request_id(client: TestClient) -> None:
    resp = client.get("/health", headers={"X-Request-ID": "client-abc-12345"})
    assert resp.headers["X-Request-ID"] == "client-abc-12345"


@pytest.mark.parametrize(
    "hostile",
    [
        "short",  # too short
        "x" * 65,  # too long
        "abc def ghi jkl",  # whitespace
        "abcdefgh\\r\\nSet-Cookie: x=1",  # header / log injection attempt
        "../../etc/passwd",  # slashes
    ],
)
def test_replaces_malformed_client_request_id(client: TestClient, hostile: str) -> None:
    resp = client.get("/health", headers={"X-Request-ID": hostile})
    assert HEX32.fullmatch(resp.headers["X-Request-ID"])
