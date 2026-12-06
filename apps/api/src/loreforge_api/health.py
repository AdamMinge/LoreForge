"""Operator health endpoints.

Responses contain no error text, DSNs or driver detail. ``/ready`` does disclose
coarse migration state; ADR-0002 keeps it off the public proxy route.
"""

import logging
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import Engine
from sqlalchemy.exc import OperationalError, SQLAlchemyError

from loreforge_api.migrations_runtime import migration_status

logger = logging.getLogger("loreforge_api.health")

router = APIRouter(tags=["operations"])


class HealthResponse(BaseModel):
    status: Literal["ok"]


class ReadinessChecks(BaseModel):
    database: Literal["ok", "unavailable", "error"]
    migrations: Literal["current", "pending", "unknown_revision", "unknown"]


class ReadinessResponse(BaseModel):
    status: Literal["ready", "not_ready"]
    checks: ReadinessChecks


@router.get("/health")
def health() -> HealthResponse:
    """Liveness: the process is serving requests. Does not touch the database."""
    return HealthResponse(status="ok")


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    responses={503: {"model": ReadinessResponse, "description": "Not ready"}},
)
def ready(request: Request) -> JSONResponse:
    """Readiness: database reachable and schema at the code's migration head."""
    engine: Engine = request.app.state.engine
    try:
        status = migration_status(engine)
        checks = ReadinessChecks(database="ok", migrations=status)
    except OperationalError as exc:
        logger.warning("readiness_database_unavailable error_type=%s", type(exc).__name__)
        checks = ReadinessChecks(database="unavailable", migrations="unknown")
    except SQLAlchemyError as exc:
        # Reachable, but the check query failed (e.g. permissions, damaged version table).
        logger.error("readiness_database_error error_type=%s", type(exc).__name__)
        checks = ReadinessChecks(database="error", migrations="unknown")
    is_ready = checks.migrations == "current"
    body = ReadinessResponse(status="ready" if is_ready else "not_ready", checks=checks)
    return JSONResponse(body.model_dump(), status_code=200 if is_ready else 503)
