"""Accounts, authentication, server-side sessions and owner bootstrap."""

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import Engine, exists, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from loreforge_api import audit
from loreforge_api.config import Settings
from loreforge_api.identity.models import Account, AuthSession, Workspace
from loreforge_api.identity.passwords import (
    MAX_PASSWORD_LENGTH,
    MIN_PASSWORD_LENGTH,
    PasswordService,
)
from loreforge_api.identity.tokens import derive_csrf_token, hash_token, new_token

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_LAST_SEEN_RESOLUTION = timedelta(seconds=60)


class InvalidAccountDataError(ValueError):
    """Account input failed validation. ``field`` names the offending field."""

    def __init__(self, field: str) -> None:
        super().__init__(field)
        self.field = field


class EmailAlreadyRegisteredError(Exception):
    pass


class OwnerAlreadyExistsError(Exception):
    pass


def normalize_email(email: str) -> str:
    return email.strip().lower()


def validate_new_account(email: str, password: str, display_name: str) -> tuple[str, str]:
    """Returns (normalized email, cleaned display name) or raises InvalidAccountDataError."""
    normalized = normalize_email(email)
    if len(normalized) > 254 or not _EMAIL_RE.match(normalized):
        raise InvalidAccountDataError("email")
    if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        raise InvalidAccountDataError("password")
    cleaned = display_name.strip()
    if not 1 <= len(cleaned) <= 100:
        raise InvalidAccountDataError("display_name")
    return normalized, cleaned


def create_account(
    db: Session, passwords: PasswordService, *, email: str, password: str, display_name: str
) -> Account:
    normalized, cleaned = validate_new_account(email, password, display_name)
    if db.scalar(select(exists().where(Account.email_normalized == normalized))):
        raise EmailAlreadyRegisteredError
    account = Account(
        email=email.strip(),
        email_normalized=normalized,
        display_name=cleaned,
        password_hash=passwords.hash(password),
    )
    db.add(account)
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError as exc:  # concurrent registration of the same e-mail
        raise EmailAlreadyRegisteredError from exc
    return account


def authenticate(
    db: Session, passwords: PasswordService, email: str, password: str
) -> Account | None:
    account = db.scalars(
        select(Account).where(Account.email_normalized == normalize_email(email))
    ).one_or_none()
    if account is None or len(password) > MAX_PASSWORD_LENGTH:
        passwords.verify_dummy(password[:MAX_PASSWORD_LENGTH])
        return None
    if not passwords.verify(account.password_hash, password) or account.status != "active":
        return None
    if passwords.needs_rehash(account.password_hash):
        account.password_hash = passwords.hash(password)
    return account


@dataclass(frozen=True)
class IssuedSession:
    session_id: uuid.UUID
    token: str
    csrf_token: str
    expires_at: datetime


@dataclass(frozen=True)
class ResolvedSession:
    session_id: uuid.UUID
    account_id: uuid.UUID
    display_name: str
    csrf_token_hash: bytes
    needs_touch: bool  # last_seen_at is older than the refresh resolution


def issue_session(
    db: Session, settings: Settings, account_id: uuid.UUID, now: datetime | None = None
) -> IssuedSession:
    now = now or datetime.now(UTC)
    token = new_token()
    csrf_token = derive_csrf_token(token)
    expires_at = now + timedelta(hours=settings.session_absolute_hours)
    session = AuthSession(
        account_id=account_id,
        token_hash=hash_token(token),
        csrf_token_hash=hash_token(csrf_token),
        last_seen_at=now,
        expires_at=expires_at,
    )
    db.add(session)
    db.flush()
    return IssuedSession(session.id, token, csrf_token, expires_at)


def resolve_session(
    db: Session, settings: Settings, token: str, now: datetime | None = None
) -> ResolvedSession | None:
    """Current session for a cookie token, or None if unknown/expired/idle/revoked/disabled.

    Read-only: never flushes or commits the caller's session.
    """
    now = now or datetime.now(UTC)
    row = db.execute(
        select(AuthSession, Account)
        .join(Account, Account.id == AuthSession.account_id)
        .where(AuthSession.token_hash == hash_token(token))
    ).one_or_none()
    if row is None:
        return None
    session, account = row
    idle_limit = timedelta(minutes=settings.session_idle_minutes)
    if (
        session.revoked_at is not None
        or session.expires_at <= now
        or session.last_seen_at + idle_limit <= now
        or account.status != "active"
    ):
        return None
    return ResolvedSession(
        session.id,
        account.id,
        account.display_name,
        session.csrf_token_hash,
        needs_touch=now - session.last_seen_at >= _LAST_SEEN_RESOLUTION,
    )


def touch_session(engine: Engine, session_id: uuid.UUID, now: datetime | None = None) -> None:
    """Refreshes ``last_seen_at`` on its own connection, never committing request work."""
    with engine.begin() as conn:
        conn.execute(
            update(AuthSession)
            .where(AuthSession.id == session_id)
            .values(last_seen_at=now or datetime.now(UTC))
        )


def revoke_session_by_token(db: Session, token: str, now: datetime | None = None) -> None:
    db.execute(
        update(AuthSession)
        .where(AuthSession.token_hash == hash_token(token), AuthSession.revoked_at.is_(None))
        .values(revoked_at=now or datetime.now(UTC))
    )


def revoke_session(db: Session, session_id: uuid.UUID, now: datetime | None = None) -> None:
    db.execute(
        update(AuthSession)
        .where(AuthSession.id == session_id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=now or datetime.now(UTC))
    )


def account_id_for_email(db: Session, email: str) -> uuid.UUID | None:
    return db.scalar(select(Account.id).where(Account.email_normalized == normalize_email(email)))


def is_workspace_owner(db: Session, account_id: uuid.UUID) -> bool:
    return bool(db.scalar(select(exists().where(Workspace.owner_account_id == account_id))))


def bootstrap_owner(
    db: Session,
    passwords: PasswordService,
    *,
    email: str,
    password: str,
    display_name: str,
    workspace_name: str,
) -> Workspace:
    """Creates the first owner account and workspace. Refuses if any workspace exists."""
    if db.scalar(select(exists().where(Workspace.id.is_not(None)))):
        raise OwnerAlreadyExistsError
    name = workspace_name.strip()
    if not 1 <= len(name) <= 200:
        raise InvalidAccountDataError("workspace_name")
    owner = create_account(db, passwords, email=email, password=password, display_name=display_name)
    workspace = Workspace(name=name, owner_account_id=owner.id)
    db.add(workspace)
    db.flush()
    audit.record(
        db,
        "workspace.bootstrapped",
        actor_account_id=owner.id,
        workspace_id=workspace.id,
        target_type="workspace",
        target_id=workspace.id,
    )
    return workspace
