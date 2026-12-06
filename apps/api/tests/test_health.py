from fastapi.testclient import TestClient

from loreforge_api.config import Settings
from loreforge_api.main import create_app


def test_health_ok(client: TestClient) -> None:
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_has_request_id_and_no_store(client: TestClient) -> None:
    response = client.get("/api/v1/health")
    assert len(response.headers["x-request-id"]) == 32
    assert response.headers["cache-control"] == "no-store"


def test_request_ids_are_unique_and_not_client_controlled(client: TestClient) -> None:
    first = client.get("/api/v1/health", headers={"X-Request-ID": "attacker-chosen"})
    second = client.get("/api/v1/health")
    assert first.headers["x-request-id"] != "attacker-chosen"
    assert first.headers["x-request-id"] != second.headers["x-request-id"]


def test_openapi_docs_hidden_in_production() -> None:
    prod = Settings(
        database_url="postgresql+psycopg://n:u@127.0.0.1:1/x",
        environment="production",
        allowed_origins=["https://lf.example"],
    )
    client = TestClient(create_app(prod))
    assert client.get("/api/v1/openapi.json").status_code == 404
    assert client.get("/api/v1/docs").status_code == 404


def test_openapi_docs_available_outside_production(client: TestClient) -> None:
    assert client.get("/api/v1/openapi.json").status_code == 200
