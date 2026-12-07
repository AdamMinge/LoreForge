"""Request authentication, CSRF and origin checks.

* ``require_trusted_origin`` runs for every route (app-level dependency): unsafe
  methods must carry an allowed ``Origin``.
* ``get_actor`` / ``get_optional_actor`` resolve the server-side session from the
  HttpOnly cookie and, for unsafe methods, require a matching ``X-CSRF-Token``.
Identity always comes from the session, never from request data.
"""

import hmac
import uuid
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from loreforge_api.config import Settings
from loreforge_api.db import get_db
from loreforge_api.errors import ApiError
from loreforge_api.identity.service import resolve_session, touch_session
from loreforge_api.identity.tokens import hash_token

SESSION_COOKIE = "lf_session"
# With HTTPS the "__Host-" prefix makes the cookie host-only, Secure and Path=/,
# so a sibling subdomain cannot inject or overwrite it.
SECURE_SESSION_COOKIE = "__Host-lf_session"
CSRF_HEADER = "X-CSRF-Token"
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


@dataclass(frozen=True)
class Actor:
    account_id: uuid.UUID
    display_name: str
    session_id: uuid.UUID


def settings_of(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def session_cookie_name(settings: Settings) -> str:
    return SECURE_SESSION_COOKIE if settings.cookie_secure else SESSION_COOKIE


def require_trusted_origin(request: Request) -> None:
    if request.method not in UNSAFE_METHODS:
        return
    origin = request.headers.get("origin")
    if origin is None or origin not in settings_of(request).allowed_origins:
        raise ApiError(403, "origin_rejected", "The request origin is not allowed.")


def get_optional_actor(request: Request, db: Annotated[Session, Depends(get_db)]) -> Actor | None:
    settings = settings_of(request)
    token = request.cookies.get(session_cookie_name(settings))
    if not token:
        return None
    resolved = resolve_session(db, settings, token)
    if resolved is None:
        return None
    limiter = request.app.state.limiters["requests_account"]
    key = str(resolved.account_id)  # never the client address, which a client could forge
    if not limiter.acquire(key):
        raise ApiError(
            429,
            "rate_limited",
            "Too many requests. Wait a moment and try again.",
            headers={"Retry-After": str(limiter.retry_after(key))},
        )
    if request.method in UNSAFE_METHODS:
        supplied = request.headers.get(CSRF_HEADER, "")
        if not hmac.compare_digest(hash_token(supplied), resolved.csrf_token_hash):
            raise ApiError(403, "csrf_token_invalid", "Missing or invalid CSRF token.")
    if resolved.needs_touch:
        touch_session(request.app.state.engine, resolved.session_id)
    return Actor(resolved.account_id, resolved.display_name, resolved.session_id)


def get_actor(actor: Annotated[Actor | None, Depends(get_optional_actor)]) -> Actor:
    if actor is None:
        raise ApiError(401, "unauthenticated", "Authentication is required.")
    return actor


CurrentActor = Annotated[Actor, Depends(get_actor)]
OptionalActor = Annotated[Actor | None, Depends(get_optional_actor)]
DbSession = Annotated[Session, Depends(get_db)]


def request_id(request: Request) -> str:
    return str(request.state.request_id)


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"
