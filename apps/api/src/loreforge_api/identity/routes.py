"""Authentication endpoints: login, logout, current account."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from loreforge_api import audit
from loreforge_api.errors import ApiError
from loreforge_api.identity.passwords import MAX_PASSWORD_LENGTH, PasswordService
from loreforge_api.identity.service import (
    account_id_for_email,
    authenticate,
    is_workspace_owner,
    issue_session,
    normalize_email,
    revoke_session,
    revoke_session_by_token,
)
from loreforge_api.identity.throttle import SlidingWindowLimiter
from loreforge_api.identity.tokens import derive_csrf_token
from loreforge_api.schemas import StrictRequest
from loreforge_api.security import (
    CurrentActor,
    DbSession,
    client_ip,
    request_id,
    session_cookie_name,
    settings_of,
)

router = APIRouter(tags=["auth"])


class LoginRequest(StrictRequest):
    email: str = Field(max_length=320)
    password: str = Field(max_length=MAX_PASSWORD_LENGTH + 1)


class AccountView(BaseModel):
    id: uuid.UUID
    display_name: str


class LoginResponse(BaseModel):
    account: AccountView
    csrf_token: str


class MeResponse(BaseModel):
    account: AccountView
    is_workspace_owner: bool
    csrf_token: str


def passwords_of(request: Request) -> PasswordService:
    service: PasswordService = request.app.state.passwords
    return service


def limiters_of(request: Request) -> dict[str, SlidingWindowLimiter]:
    limiters: dict[str, SlidingWindowLimiter] = request.app.state.limiters
    return limiters


def set_session_cookie(request: Request, response: Response, token: str) -> None:
    settings = settings_of(request)
    response.set_cookie(
        session_cookie_name(settings),
        token,
        max_age=settings.session_absolute_hours * 3600,
        path="/",
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
    )


def clear_session_cookie(request: Request, response: Response) -> None:
    settings = settings_of(request)
    response.delete_cookie(
        session_cookie_name(settings),
        path="/",
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
    )


_TOO_MANY = ApiError(429, "rate_limited", "Too many attempts. Try again later.")


@router.post("/auth/login")
def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    db: DbSession,
    passwords: Annotated[PasswordService, Depends(passwords_of)],
) -> LoginResponse:
    limiters = limiters_of(request)
    email = normalize_email(body.email)
    ip = client_ip(request)
    # Failure budgets: strict per (e-mail, client) so a stranger cannot cheaply lock an
    # owner out; looser per e-mail and per client caps bound distributed guessing.
    slots = [
        (limiters["login_email_client"], f"{email}|{ip}"),
        (limiters["login_email"], email),
        (limiters["login_ip"], ip),
    ]
    taken: list[tuple[SlidingWindowLimiter, str]] = []
    for limiter, key in slots:  # take slots *before* verifying: atomic under concurrency
        if not limiter.acquire(key):
            for held, held_key in taken:
                held.refund(held_key)
            raise _TOO_MANY
        taken.append((limiter, key))

    account = authenticate(db, passwords, body.email, body.password)
    if account is None:  # the taken slots stay consumed: this was a failure
        audit.record(
            db,
            "auth.login_failed",
            actor_account_id=None,
            request_id=request_id(request),
            target_type="account",
            target_id=account_id_for_email(db, body.email),
        )
        db.commit()
        raise ApiError(401, "invalid_credentials", "The e-mail or password is incorrect.")
    for held, held_key in taken:  # successes do not count against the budgets
        held.refund(held_key)

    previous = request.cookies.get(session_cookie_name(settings_of(request)))
    if previous:  # rotate: a browser holds at most one live session from this flow
        revoke_session_by_token(db, previous)
    issued = issue_session(db, settings_of(request), account.id)
    audit.record(
        db,
        "auth.login",
        actor_account_id=account.id,
        request_id=request_id(request),
        target_type="auth_session",
        target_id=issued.session_id,
    )
    db.commit()
    set_session_cookie(request, response, issued.token)
    return LoginResponse(
        account=AccountView(id=account.id, display_name=account.display_name),
        csrf_token=issued.csrf_token,
    )


@router.post("/auth/logout", status_code=204)
def logout(request: Request, actor: CurrentActor, db: DbSession) -> Response:
    revoke_session(db, actor.session_id)
    audit.record(
        db,
        "auth.logout",
        actor_account_id=actor.account_id,
        request_id=request_id(request),
        target_type="auth_session",
        target_id=actor.session_id,
    )
    db.commit()
    response = Response(status_code=204)
    clear_session_cookie(request, response)
    return response


@router.get("/me")
def me(request: Request, actor: CurrentActor, db: DbSession) -> MeResponse:
    token = request.cookies[session_cookie_name(settings_of(request))]  # get_actor found it
    return MeResponse(
        account=AccountView(id=actor.account_id, display_name=actor.display_name),
        is_workspace_owner=is_workspace_owner(db, actor.account_id),
        csrf_token=derive_csrf_token(token),
    )
