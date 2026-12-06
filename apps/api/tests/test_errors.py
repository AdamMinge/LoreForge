import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict

from loreforge_api.config import Settings
from loreforge_api.main import create_app


def test_unknown_route_returns_structured_404(client: TestClient) -> None:
    response = client.get("/api/v1/does-not-exist")
    assert response.status_code == 404
    body = response.json()
    assert body["error"]["code"] == "not_found"
    assert body["error"]["request_id"] == response.headers["x-request-id"]
    assert response.headers["cache-control"] == "no-store"


def test_method_not_allowed_is_structured(client: TestClient) -> None:
    response = client.delete("/api/v1/health")
    assert response.status_code == 405
    assert response.json()["error"]["code"] == "method_not_allowed"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str


def _app_with_test_routes(settings: Settings) -> FastAPI:
    app = create_app(settings)

    @app.post("/api/v1/_test/echo")
    def echo(payload: _Strict) -> dict[str, str]:
        return {"name": payload.name}

    @app.get("/api/v1/_test/boom")
    def boom() -> None:
        raise RuntimeError("secret-token-xyz")

    return app


def test_validation_error_is_structured_422(settings: Settings) -> None:
    client = TestClient(_app_with_test_routes(settings))
    response = client.post("/api/v1/_test/echo", json={"name": "a", "role": "gm"})
    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "validation_error"
    assert body["error"]["request_id"] == response.headers["x-request-id"]
    assert {"loc": ["body", "role"], "type": "extra_forbidden"} in [
        {"loc": f["loc"], "type": f["type"]} for f in body["error"]["fields"]
    ]
    # Submitted values are never echoed back in error payloads.
    assert "gm" not in response.text


def test_unhandled_error_is_generic_and_has_request_id(
    settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    client = TestClient(_app_with_test_routes(settings), raise_server_exceptions=False)
    with caplog.at_level(logging.DEBUG):
        response = client.get("/api/v1/_test/boom")
    assert response.status_code == 500
    body = response.json()
    assert body == {
        "error": {
            "code": "internal_error",
            "message": "An unexpected error occurred.",
            "request_id": response.headers["x-request-id"],
        }
    }
    assert response.headers["cache-control"] == "no-store"
    assert "secret-token-xyz" not in response.text
    assert "secret-token-xyz" not in caplog.text
    assert response.headers["x-request-id"] in caplog.text
