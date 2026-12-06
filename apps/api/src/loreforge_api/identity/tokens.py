"""Opaque bearer tokens. Only SHA-256 digests are persisted."""

import base64
import hashlib
import hmac
import secrets


def new_token() -> str:
    return secrets.token_urlsafe(32)  # 256 bits


def hash_token(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def derive_csrf_token(session_token: str) -> str:
    """CSRF token bound to a session; recomputable from the (HttpOnly) session cookie."""
    mac = hmac.new(session_token.encode(), b"loreforge-csrf-v1", hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac).rstrip(b"=").decode()
