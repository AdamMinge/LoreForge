"""GM-only AI extraction endpoints (04-ai, ADR-0009). Results are private candidates."""

import unicodedata
import uuid
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field, StrictBool, field_validator

from loreforge_api.ai import jobs
from loreforge_api.ai.gateway import AiProvider
from loreforge_api.ai.models import AiJob
from loreforge_api.campaigns.routes import Access
from loreforge_api.errors import ApiError
from loreforge_api.operations.http import OperationKey, campaign_scope, run_operation
from loreforge_api.schemas import StrictRequest
from loreforge_api.security import CurrentActor, DbSession

router = APIRouter(tags=["ai"])

MAX_NOTES = 20_000


class ExtractionRequest(StrictRequest):
    notes: str = Field(min_length=1, max_length=MAX_NOTES)
    # gm_secret goes to the provider only when the GM explicitly opts in for this job.
    include_gm_secrets: StrictBool = False

    @field_validator("notes")
    @classmethod
    def _nfc(cls, notes: str) -> str:
        # One normal form, so quotes compare exactly (evidence offsets are code points).
        return unicodedata.normalize("NFC", notes)


class EvidenceView(BaseModel):
    start: int = Field(description="Offset of the quote in `notes`, in Unicode code points.")
    end: int = Field(description="End offset (exclusive), in Unicode code points.")
    quote: str = Field(description="Exactly `notes[start:end]`, checked by the server.")


class CandidateView(BaseModel):
    kind: Literal["event", "state_change"]
    summary: str
    entity_ids: list[uuid.UUID]
    evidence: list[EvidenceView]
    confidence: Literal["high", "medium", "low"]
    uncertainty: str | None = None


class RejectionView(BaseModel):
    index: int
    code: str


class ContextRefView(BaseModel):
    entry_id: uuid.UUID
    revision: int


class AiJobView(BaseModel):
    id: uuid.UUID
    kind: str
    status: Literal["queued", "running", "succeeded", "failed", "cancelled"]
    schema_version: str
    prompt_version: str
    provider: str
    model: str | None
    attempts: int = Field(description="Provider calls across all runs.")
    runs: int = Field(description="Worker runs, including runs abandoned by a crash.")
    cancel_requested: bool
    notes: str
    include_gm_secrets: bool
    context: list[ContextRefView]
    stale: bool  # some retrieved entry has changed since the job ran
    abstained: bool | None
    abstain_reason: str | None
    candidates: list[CandidateView]
    rejected: list[RejectionView]
    corrections: list[str]
    error_code: str | None
    usage: dict[str, Any] | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


_STATUS: dict[str, Literal["queued", "running", "succeeded", "failed", "cancelled"]] = {
    "queued": "queued",
    "running": "running",
    "succeeded": "succeeded",
    "failed": "failed",
    "cancelled": "cancelled",
}


def _views(db: DbSession, records: list[AiJob]) -> list[AiJobView]:
    stale = jobs.stale_jobs(db, records)
    views = []
    for job in records:
        result = job.result or {}
        views.append(
            AiJobView(
                id=job.id,
                kind=job.kind,
                status=_STATUS[job.status],
                schema_version=job.schema_version,
                prompt_version=job.prompt_version,
                provider=job.provider,
                model=job.model,
                attempts=job.attempts,
                runs=job.run_count,
                cancel_requested=job.cancel_requested,
                notes=job.notes,
                include_gm_secrets=job.include_gm_secrets,
                context=[ContextRefView.model_validate(r) for r in job.context_refs],
                stale=job.id in stale,
                abstained=result.get("abstained"),
                abstain_reason=result.get("abstain_reason"),
                candidates=[CandidateView.model_validate(c) for c in result.get("candidates", [])],
                rejected=[RejectionView.model_validate(r) for r in result.get("rejected", [])],
                corrections=list(result.get("corrections", [])),
                error_code=job.error_code,
                usage=job.usage,
                created_at=job.created_at,
                started_at=job.started_at,
                finished_at=job.finished_at,
            )
        )
    return views


def _provider(request: Request) -> AiProvider:
    provider: AiProvider = request.app.state.ai
    return provider


@router.post("/campaigns/{campaign_id}/ai/extractions", status_code=201)
def create_extraction(
    body: ExtractionRequest,
    request: Request,
    response: Response,
    access: Access,
    actor: CurrentActor,
    db: DbSession,
    key: OperationKey,
) -> AiJobView:
    """Queue an extraction of candidate events from session notes. The worker runs it;
    poll the job for its outcome. Nothing becomes canon."""
    provider = _provider(request)

    def apply(operation: uuid.UUID) -> uuid.UUID:
        job = jobs.queue_extraction(
            db,
            access,
            actor.account_id,
            notes=body.notes,
            include_gm_secrets=body.include_gm_secrets,
            provider=provider,
            operation_id=operation,
        )
        return job.id

    def render(job_id: uuid.UUID | None, new: bool) -> AiJobView:
        if job_id is None:  # pragma: no cover - always recorded
            raise ApiError(500, "internal_error", "The operation has no recorded result.")
        return _views(db, [jobs.get_job(db, access, job_id)])[0]

    return run_operation(
        db,
        request,
        response,
        actor=actor.account_id,
        scope=campaign_scope(access),
        key=key,
        body=body,
        result_type="ai_job",
        status=201,
        apply=apply,
        render=render,
    )


@router.get("/campaigns/{campaign_id}/ai/extractions")
def list_extractions(access: Access, db: DbSession) -> list[AiJobView]:
    return _views(db, jobs.list_jobs(db, access))


@router.get("/campaigns/{campaign_id}/ai/extractions/{job_id}")
def get_extraction(job_id: uuid.UUID, access: Access, db: DbSession) -> AiJobView:
    return _views(db, [jobs.get_job(db, access, job_id)])[0]


@router.post("/campaigns/{campaign_id}/ai/extractions/{job_id}/cancel")
def cancel_extraction(
    job_id: uuid.UUID,
    request: Request,
    response: Response,
    access: Access,
    actor: CurrentActor,
    db: DbSession,
    key: OperationKey,
) -> AiJobView:
    """Cancel a queued job at once, or a running one before its result is recorded."""

    def apply(operation: uuid.UUID) -> uuid.UUID:
        return jobs.cancel_job(db, access, job_id).id

    def render(recorded: uuid.UUID | None, new: bool) -> AiJobView:
        if recorded is None:  # pragma: no cover - always recorded
            raise ApiError(500, "internal_error", "The operation has no recorded result.")
        return _views(db, [jobs.get_job(db, access, recorded)])[0]

    return run_operation(
        db,
        request,
        response,
        actor=actor.account_id,
        scope=campaign_scope(access),
        key=key,
        body=None,
        result_type="ai_job",
        status=200,
        apply=apply,
        render=render,
    )
