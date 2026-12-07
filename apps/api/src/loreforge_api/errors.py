"""Request IDs, response hardening headers and the structured error envelope.

Every API response carries a server-generated ``X-Request-ID`` and
``Cache-Control: no-store`` (responses may contain role-specific data and must
not be stored by shared caches). Errors use one envelope::

    {"error": {"code": str, "message": str, "request_id": str, "fields"?: [...]}}

Error bodies never echo submitted values, exception messages or internal detail.
Field errors carry the location (``loc``, which may name a client-supplied key),
the validation ``type`` and a fixed server-authored message.
"""

import logging
import time
import traceback
import uuid
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger("loreforge_api.errors")
access_logger = logging.getLogger("loreforge_api.access")

REQUEST_ID_HEADER = "x-request-id"

_HTTP_ERRORS: dict[int, tuple[str, str]] = {
    400: ("bad_request", "The request could not be processed."),
    401: ("unauthenticated", "Authentication is required."),
    403: ("forbidden", "You are not allowed to perform this action."),
    404: ("not_found", "The requested resource was not found."),
    405: ("method_not_allowed", "This method is not allowed for the resource."),
    409: ("conflict", "The request conflicts with the current state."),
    429: ("rate_limited", "Too many attempts. Try again later."),
}


# Fixed, server-authored field messages. Library messages (``msg``) are never
# forwarded because they can quote parts of the submitted value.
_FIELD_MESSAGES: dict[str, str] = {
    "missing": "This field is required.",
    "extra_forbidden": "This field is not allowed.",
    "string_too_short": "The value is too short.",
    "string_too_long": "The value is too long.",
    "json_invalid": "The request body is not valid JSON.",
}


class ApiError(Exception):
    """A deliberate, client-safe error. ``message`` must not contain private data."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        headers: dict[str, str] | None = None,
        fields: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(code)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.headers = headers or {}
        self.fields = fields


def _security_headers(request_id: str) -> dict[str, str]:
    return {
        REQUEST_ID_HEADER: request_id,
        "cache-control": "no-store",
        "x-content-type-options": "nosniff",
    }


def error_response(
    status_code: int,
    code: str,
    message: str,
    request_id: str,
    fields: list[dict[str, Any]] | None = None,
) -> JSONResponse:
    error: dict[str, Any] = {"code": code, "message": message, "request_id": request_id}
    if fields is not None:
        error["fields"] = fields
    return JSONResponse(
        {"error": error}, status_code=status_code, headers=_security_headers(request_id)
    )


def _request_id(request: Request) -> str:
    return str(request.state.request_id)


class RequestContextMiddleware:
    """Assigns request IDs, adds hardening headers and contains unhandled errors.

    Unhandled exceptions are converted here (rather than re-raised to the ASGI
    server) so that exception messages, which may contain sensitive values,
    never reach default logs or clients.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = uuid.uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id
        response_started = False
        status = 500
        started = time.perf_counter()

        async def send_with_headers(message: Message) -> None:
            nonlocal response_started, status
            if message["type"] == "http.response.start":
                response_started = True
                status = message["status"]
                headers = [
                    (k, v)
                    for k, v in message.get("headers", [])
                    if k.lower()
                    not in (b"x-request-id", b"cache-control", b"x-content-type-options")
                ]
                headers += [
                    (k.encode(), v.encode()) for k, v in _security_headers(request_id).items()
                ]
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_with_headers)
        except Exception as exc:
            frame = traceback.extract_tb(exc.__traceback__)[-1] if exc.__traceback__ else None
            logger.error(
                "unhandled_error request_id=%s error_type=%s location=%s",
                request_id,
                type(exc).__name__,
                f"{frame.filename}:{frame.lineno}:{frame.name}" if frame else "unknown",
            )
            if response_started:
                return
            response = error_response(
                500, "internal_error", "An unexpected error occurred.", request_id
            )
            await response(scope, receive, send)
        finally:
            _log_access(scope, status, started, request_id)


def _log_access(scope: Scope, status: int, started: float, request_id: str) -> None:
    """One line per request (SEC-10): the route *template*, never the concrete path, query
    string, headers, cookies or body, any of which can carry tokens or private names."""
    route = scope.get("route")
    template = getattr(route, "path", None)
    access_logger.info(
        "request method=%s route=%s status=%s duration_ms=%d request_id=%s",
        scope.get("method", "-"),
        template or "<unmatched>",  # relative to the /api/v1 router prefix
        status,
        (time.perf_counter() - started) * 1000,
        request_id,
    )


async def _http_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, StarletteHTTPException):  # pragma: no cover - registration guard
        raise exc
    code, message = _HTTP_ERRORS.get(exc.status_code, ("http_error", "The request failed."))
    response = error_response(exc.status_code, code, message, _request_id(request))
    if exc.headers:
        response.headers.update(exc.headers)
    return response


async def _validation_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, RequestValidationError):  # pragma: no cover - registration guard
        raise exc
    fields = [
        {
            "loc": list(err.get("loc", ())),
            "type": err.get("type"),
            "message": _FIELD_MESSAGES.get(str(err.get("type")), "Invalid value."),
        }
        for err in exc.errors()
    ]
    return error_response(
        422, "validation_error", "The request is invalid.", _request_id(request), fields
    )


async def _api_error_handler(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, ApiError):  # pragma: no cover - registration guard
        raise exc
    response = error_response(
        exc.status_code, exc.code, exc.message, _request_id(request), exc.fields
    )
    response.headers.update(exc.headers)
    return response


def install_error_handling(app: FastAPI) -> None:
    app.add_middleware(RequestContextMiddleware)
    app.add_exception_handler(StarletteHTTPException, _http_exception_handler)
    app.add_exception_handler(RequestValidationError, _validation_exception_handler)
    app.add_exception_handler(ApiError, _api_error_handler)
