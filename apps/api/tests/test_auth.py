"""P0-02: accounts, server-side sessions, CSRF/origin defences, throttling (SEC-01, SEC-07)."""

import hashlib
import io
import threading
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from loreforge_api.audit import AuditEvent
from loreforge_api.config import Settings
from loreforge_api.identity import cli
from loreforge_api.identity.models import Account, AuthSession, Workspace
from loreforge_api.identity.passwords import PasswordService
from loreforge_api.identity.service import (
    OwnerAlreadyExistsError,
    bootstrap_owner,
    create_account,
    issue_session,
    resolve_session,
)
from loreforge_api.main import create_app
from tests.helpers import PASSWORD, TEST_ORIGIN, browser, csrf, login

ALICE = "alice@example.test"


@pytest.fixture
def alice(db: Session, passwords: PasswordService) -> Account:
    account = create_account(
        db, passwords, email="Alice@Example.test ", password=PASSWORD, display_name="Alice"
    )
    db.commit()
    return account


def _session_cookie(set_cookie: str) -> str:
    return set_cookie.split(";", 1)[0].split("=", 1)[1]


# --- login and cookies ----------------------------------------------------------------


def test_login_sets_hardened_session_cookie(app: FastAPI, alice: Account) -> None:
    client = browser(app)
    response = client.post("/api/v1/auth/login", json={"email": ALICE, "password": PASSWORD})
    assert response.status_code == 200
    body = response.json()
    assert body["account"] == {"id": str(alice.id), "display_name": "Alice"}
    assert len(body["csrf_token"]) >= 40
    cookie = response.headers["set-cookie"]
    assert cookie.startswith("lf_session=")
    for attribute in ("HttpOnly", "Path=/", "SameSite=lax", "Max-Age=604800"):
        assert attribute in cookie
    assert "Secure" not in cookie  # test settings: plain HTTP
    assert response.headers["cache-control"] == "no-store"


def test_login_cookie_is_secure_when_configured(db_settings: Settings, alice: Account) -> None:
    app = create_app(db_settings.model_copy(update={"cookie_secure": True}))
    response = browser(app).post("/api/v1/auth/login", json={"email": ALICE, "password": PASSWORD})
    cookie = response.headers["set-cookie"]
    assert cookie.startswith("__Host-lf_session=")  # host-only, Secure, Path=/
    assert "Secure" in cookie
    assert "Domain" not in cookie
    app.state.engine.dispose()


def test_login_email_is_case_and_whitespace_insensitive(app: FastAPI, alice: Account) -> None:
    login(browser(app), " ALICE@example.TEST")


def test_wrong_password_and_unknown_email_are_indistinguishable(
    app: FastAPI, alice: Account
) -> None:
    client = browser(app)
    wrong = client.post("/api/v1/auth/login", json={"email": ALICE, "password": "nope-nope-nope"})
    unknown = client.post(
        "/api/v1/auth/login", json={"email": "nobody@example.test", "password": PASSWORD}
    )
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["error"]["code"] == unknown.json()["error"]["code"] == "invalid_credentials"
    assert wrong.json()["error"]["message"] == unknown.json()["error"]["message"]
    assert "set-cookie" not in wrong.headers


def test_login_rejects_extra_fields(app: FastAPI, alice: Account) -> None:
    response = browser(app).post(
        "/api/v1/auth/login", json={"email": ALICE, "password": PASSWORD, "role": "gm"}
    )
    assert response.status_code == 422


def test_session_token_is_stored_only_as_hash(app: FastAPI, alice: Account, db: Session) -> None:
    client = browser(app)
    response = client.post("/api/v1/auth/login", json={"email": ALICE, "password": PASSWORD})
    token = _session_cookie(response.headers["set-cookie"])
    stored = db.scalars(select(AuthSession.token_hash)).one()
    assert stored == hashlib.sha256(token.encode()).digest()
    assert token.encode() not in stored


# --- /me and authentication -------------------------------------------------------------


def test_me_requires_authentication(app: FastAPI) -> None:
    response = browser(app).get("/api/v1/me")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthenticated"


def test_me_returns_identity_and_csrf_token(app: FastAPI, alice: Account) -> None:
    client = browser(app)
    token = login(client, ALICE)
    response = client.get("/api/v1/me")
    assert response.status_code == 200
    assert response.json() == {
        "account": {"id": str(alice.id), "display_name": "Alice"},
        "is_workspace_owner": False,
        "csrf_token": token,
    }


def test_garbage_session_cookie_is_unauthenticated(app: FastAPI) -> None:
    client = browser(app)
    client.cookies.set("lf_session", "forged-token")
    assert client.get("/api/v1/me").status_code == 401


def test_logout_invalidates_session_server_side(app: FastAPI, alice: Account) -> None:
    client = browser(app)
    response = client.post("/api/v1/auth/login", json={"email": ALICE, "password": PASSWORD})
    token = _session_cookie(response.headers["set-cookie"])
    csrf_token = response.json()["csrf_token"]
    assert client.post("/api/v1/auth/logout", headers=csrf(csrf_token)).status_code == 204
    replay = browser(app)
    replay.cookies.set("lf_session", token)
    assert replay.get("/api/v1/me").status_code == 401


def test_expired_session_is_rejected(app: FastAPI, alice: Account, db: Session) -> None:
    client = browser(app)
    login(client, ALICE)
    db.execute(update(AuthSession).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
    db.commit()
    assert client.get("/api/v1/me").status_code == 401


def test_idle_session_is_rejected(app: FastAPI, alice: Account, db: Session) -> None:
    client = browser(app)
    login(client, ALICE)
    db.execute(update(AuthSession).values(last_seen_at=datetime.now(UTC) - timedelta(hours=25)))
    db.commit()
    assert client.get("/api/v1/me").status_code == 401


def test_disabled_account_session_is_rejected(app: FastAPI, alice: Account, db: Session) -> None:
    client = browser(app)
    login(client, ALICE)
    db.execute(update(Account).values(status="disabled"))
    db.commit()
    assert client.get("/api/v1/me").status_code == 401


def test_relogin_rotates_session(app: FastAPI, alice: Account) -> None:
    client = browser(app)
    first = client.post("/api/v1/auth/login", json={"email": ALICE, "password": PASSWORD})
    first_token = _session_cookie(first.headers["set-cookie"])
    login(client, ALICE)
    old = browser(app)
    old.cookies.set("lf_session", first_token)
    assert old.get("/api/v1/me").status_code == 401
    assert client.get("/api/v1/me").status_code == 200


# --- CSRF and origin ---------------------------------------------------------------------


def test_authenticated_unsafe_request_requires_csrf_token(app: FastAPI, alice: Account) -> None:
    client = browser(app)
    login(client, ALICE)
    missing = client.post("/api/v1/auth/logout")
    wrong = client.post("/api/v1/auth/logout", headers=csrf("not-the-token"))
    assert missing.status_code == wrong.status_code == 403
    assert missing.json()["error"]["code"] == "csrf_token_invalid"
    assert client.get("/api/v1/me").status_code == 200  # still logged in


def test_csrf_token_of_another_session_is_rejected(app: FastAPI, alice: Account) -> None:
    first, second = browser(app), browser(app)
    first_token = login(first, ALICE)
    login(second, ALICE)
    assert second.post("/api/v1/auth/logout", headers=csrf(first_token)).status_code == 403


@pytest.mark.parametrize("origin", [None, "http://evil.example", "null"])
def test_unsafe_request_from_untrusted_origin_is_rejected(
    app: FastAPI, alice: Account, origin: str | None
) -> None:
    client = browser(app, origin=origin)
    response = client.post("/api/v1/auth/login", json={"email": ALICE, "password": PASSWORD})
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "origin_rejected"
    assert "set-cookie" not in response.headers


def test_safe_requests_do_not_need_origin(app: FastAPI) -> None:
    assert browser(app, origin=None).get("/api/v1/health").status_code == 200


# --- throttling --------------------------------------------------------------------------


def test_login_is_throttled_after_repeated_failures(app: FastAPI, alice: Account) -> None:
    client = browser(app)
    for _ in range(5):
        r = client.post("/api/v1/auth/login", json={"email": ALICE, "password": "wrong-password"})
        assert r.status_code == 401
    blocked = client.post("/api/v1/auth/login", json={"email": ALICE, "password": PASSWORD})
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "rate_limited"
    assert "set-cookie" not in blocked.headers


def test_throttle_for_unknown_email_looks_the_same(app: FastAPI) -> None:
    client = browser(app)
    codes = [
        client.post(
            "/api/v1/auth/login", json={"email": "ghost@example.test", "password": "wrong-pw-123"}
        ).status_code
        for _ in range(6)
    ]
    assert codes == [401] * 5 + [429]


# --- bootstrap ---------------------------------------------------------------------------


def test_bootstrap_owner_creates_workspace_once(db: Session, passwords: PasswordService) -> None:
    workspace = bootstrap_owner(
        db,
        passwords,
        email="gm@example.test",
        password=PASSWORD,
        display_name="GM",
        workspace_name="Main",
    )
    db.commit()
    assert workspace.name == "Main"
    with pytest.raises(OwnerAlreadyExistsError):
        bootstrap_owner(
            db,
            passwords,
            email="gm2@example.test",
            password=PASSWORD,
            display_name="GM2",
            workspace_name="Second",
        )


def test_bootstrap_cli_reads_password_from_stdin(
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    db: Session,
) -> None:
    monkeypatch.setenv("LOREFORGE_DATABASE_URL", database_url)
    monkeypatch.setenv("LOREFORGE_PASSWORD_HASH_PROFILE", "test_fast")
    argv = ["bootstrap-owner", "--email", "gm@example.test", "--display-name", "GM"]
    argv += ["--workspace-name", "Main", "--password-stdin"]
    monkeypatch.setattr("sys.stdin", io.StringIO(PASSWORD + "\n"))
    assert cli.main(argv) == 0
    monkeypatch.setattr("sys.stdin", io.StringIO(PASSWORD + "\n"))
    assert cli.main(argv) == 1
    err = capsys.readouterr().err
    assert "already" in err
    assert PASSWORD not in err
    assert db.scalars(select(Workspace)).one().name == "Main"


def test_bootstrap_cli_rejects_short_password(
    database_url: str, monkeypatch: pytest.MonkeyPatch, db: Session
) -> None:
    monkeypatch.setenv("LOREFORGE_DATABASE_URL", database_url)
    monkeypatch.setattr("sys.stdin", io.StringIO("short\n"))
    argv = ["bootstrap-owner", "--email", "gm@example.test", "--display-name", "GM"]
    assert cli.main([*argv, "--workspace-name", "Main", "--password-stdin"]) == 2
    assert db.scalars(select(Workspace)).first() is None


# --- audit ---------------------------------------------------------------------------------


def test_auth_audit_events_contain_no_secrets(app: FastAPI, alice: Account, db: Session) -> None:
    client = browser(app)
    client.post("/api/v1/auth/login", json={"email": ALICE, "password": "wrong-password"})
    response = client.post("/api/v1/auth/login", json={"email": ALICE, "password": PASSWORD})
    token = _session_cookie(response.headers["set-cookie"])
    client.post("/api/v1/auth/logout", headers=csrf(response.json()["csrf_token"]))
    events = db.scalars(select(AuditEvent).order_by(AuditEvent.id)).all()
    assert [e.action for e in events] == ["auth.login_failed", "auth.login", "auth.logout"]
    assert events[1].actor_account_id == alice.id
    dump = repr([(e.details, e.target_type, e.request_id) for e in events]).lower()
    for secret in (PASSWORD, token, "alice@example.test", response.json()["csrf_token"]):
        assert secret.lower() not in dump


def test_origin_constant_matches_settings(db_settings: Settings) -> None:
    assert db_settings.allowed_origins == [TEST_ORIGIN]


def test_concurrent_login_attempts_cannot_exceed_the_limit(app: FastAPI, alice: Account) -> None:
    barrier = threading.Barrier(20)
    codes: list[int] = []
    lock = threading.Lock()

    def attempt() -> None:
        client = browser(app)
        barrier.wait()
        r = client.post("/api/v1/auth/login", json={"email": ALICE, "password": "wrong-password"})
        with lock:
            codes.append(r.status_code)

    threads = [threading.Thread(target=attempt) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert codes.count(401) == 5
    assert codes.count(429) == 15


def test_failures_from_another_client_do_not_lock_out_the_owner(
    app: FastAPI, alice: Account
) -> None:
    attacker = TestClient(app, headers={"Origin": TEST_ORIGIN}, client=("198.51.100.7", 4000))
    for _ in range(6):
        attacker.post("/api/v1/auth/login", json={"email": ALICE, "password": "wrong-password"})
    blocked = attacker.post("/api/v1/auth/login", json={"email": ALICE, "password": PASSWORD})
    assert blocked.status_code == 429
    owner = TestClient(app, headers={"Origin": TEST_ORIGIN}, client=("203.0.113.9", 4000))
    assert (
        owner.post("/api/v1/auth/login", json={"email": ALICE, "password": PASSWORD}).status_code
        == 200
    )


def test_successful_login_does_not_use_up_the_failure_budget(app: FastAPI, alice: Account) -> None:
    client = browser(app)
    for _ in range(10):
        login(client, ALICE)


def test_failed_login_audit_identifies_targeted_account(
    app: FastAPI, alice: Account, db: Session
) -> None:
    browser(app).post("/api/v1/auth/login", json={"email": ALICE, "password": "wrong-password"})
    event = db.scalars(select(AuditEvent)).one()
    assert (event.action, event.target_type, event.target_id) == (
        "auth.login_failed",
        "account",
        alice.id,
    )


def test_session_lookup_never_commits_the_callers_pending_work(
    db: Session, db_settings: Settings, alice: Account
) -> None:
    issued = issue_session(db, db_settings, alice.id)
    db.execute(update(AuthSession).values(last_seen_at=datetime.now(UTC) - timedelta(hours=1)))
    db.commit()
    db.add(Workspace(name="uncommitted", owner_account_id=alice.id))
    assert resolve_session(db, db_settings, issued.token) is not None
    db.rollback()
    assert db.scalars(select(Workspace)).first() is None
