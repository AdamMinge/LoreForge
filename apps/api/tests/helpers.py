"""Shared test helpers: browser-like clients and login."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

TEST_ORIGIN = "http://testserver"
PASSWORD = "synthetic-test-password-1"  # synthetic; used for every fixture account


def browser(app: FastAPI, origin: str | None = TEST_ORIGIN) -> TestClient:
    """A client with its own cookie jar, sending an Origin header like a browser would."""
    headers = {"Origin": origin} if origin else {}
    return TestClient(app, headers=headers)


def login(client: TestClient, email: str, password: str = PASSWORD) -> str:
    """Logs in and returns the CSRF token; the session cookie stays in the client's jar."""
    response = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    token = response.json()["csrf_token"]
    assert isinstance(token, str)
    return token


def csrf(token: str) -> dict[str, str]:
    return {"X-CSRF-Token": token}


def signed_in(app: FastAPI, name: str) -> tuple[TestClient, str]:
    """A fresh browser signed in as a synthetic ``World`` account; returns (client, csrf)."""
    from tests.world import World  # local import: world.py imports app services

    client = browser(app)
    return client, login(client, World.email(name))
