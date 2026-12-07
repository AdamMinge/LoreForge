"""P0-07 T2: structured access logs without secrets (SEC-10) and request rate limits."""

import logging

import pytest
from fastapi import FastAPI

from loreforge_api.identity.throttle import SlidingWindowLimiter
from tests.helpers import PASSWORD, browser, csrf, signed_in
from tests.world import World

API = "/api/v1"


def _access_lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == "loreforge_api.access"]


def test_each_request_is_logged_by_route_template_without_secrets(
    app: FastAPI, world: World, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="loreforge_api.access"):
        client, token = signed_in(app, "alice")  # a login with a password body
        cookie = "; ".join(f"{k}={v}" for k, v in client.cookies.items())
        r = client.get(
            f"{API}/campaigns/{world.campaign_a}/feed",
            params={"token": "SECRET-QUERY-TOKEN"},
            headers={"Authorization": "Bearer SECRET-BEARER"},
        )
        assert r.status_code == 200
    lines = _access_lines(caplog)
    feed = [line for line in lines if "route=/campaigns/{campaign_id}/feed" in line]
    assert len(feed) == 1
    assert "method=GET" in feed[0] and "status=200" in feed[0]
    assert f"request_id={r.headers['X-Request-Id']}" in feed[0]
    assert "duration_ms=" in feed[0]
    assert any("route=/auth/login" in line and "status=200" in line for line in lines)
    everything = "\n".join(r.getMessage() for r in caplog.records)
    for secret in ("SECRET-QUERY-TOKEN", "SECRET-BEARER", PASSWORD, token, str(world.campaign_a)):
        assert secret not in everything
    for value in client.cookies.values():
        assert value not in everything
    assert cookie  # the request did carry a session cookie


def test_an_unmatched_path_is_not_logged_verbatim(
    app: FastAPI, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="loreforge_api.access"):
        assert browser(app).get(f"{API}/invitations/SECRET-PATH-TOKEN/x").status_code == 404
    (line,) = _access_lines(caplog)
    assert "route=<unmatched>" in line and "status=404" in line
    assert "SECRET-PATH-TOKEN" not in line


def test_requests_are_rate_limited_per_account_with_retry_after(app: FastAPI, world: World) -> None:
    app.state.limiters["requests_account"] = SlidingWindowLimiter(3, 60)
    alice, _ = signed_in(app, "alice")  # login itself is not an authenticated request
    feed = f"{API}/campaigns/{world.campaign_a}/feed"
    assert [alice.get(feed).status_code for _ in range(3)] == [200, 200, 200]
    limited = alice.get(feed, headers={"X-Forwarded-For": "203.0.113.9"})  # no way around it
    assert (limited.status_code, limited.json()["error"]["code"]) == (429, "rate_limited")
    assert 1 <= int(limited.headers["Retry-After"]) <= 60
    bob, _ = signed_in(app, "bob")
    assert bob.get(feed).status_code == 200  # other accounts are unaffected


def test_a_forged_forwarded_header_does_not_change_the_login_client(app: FastAPI) -> None:
    app.state.limiters["login_ip"] = SlidingWindowLimiter(2, 60)
    statuses = []
    for n in range(3):
        client = browser(app)
        r = client.post(
            f"{API}/auth/login",
            json={"email": f"nobody{n}@example.test", "password": "wrong-password-123"},
            headers={"X-Forwarded-For": f"198.51.100.{n}", "Forwarded": f"for=198.51.100.{n}"},
        )
        statuses.append(r.status_code)
    assert statuses == [401, 401, 429]


def test_the_default_request_limit_allows_normal_polling(app: FastAPI, world: World) -> None:
    limiter = app.state.limiters["requests_account"]
    assert limiter.limit >= 120 and limiter.window_seconds == 60  # 3 s polls in several tabs
    alice, token = signed_in(app, "alice")
    assert alice.get(f"{API}/campaigns/{world.campaign_a}/feed", headers=csrf(token)).status_code
