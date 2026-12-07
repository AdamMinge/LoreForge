"""Extraction jobs, API side: queue (inside the operation's transaction), read, cancel.

The API never calls the provider. A separate worker process (``ai/worker.py``) claims
queued jobs under a lease, retrieves scoped context, calls the provider outside any
transaction and records the validated outcome (ADR-0009, ADR-0010).

Nothing here writes lore, publications or canon: results are GM-private candidates.
"""

import hashlib
import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from loreforge_api.ai.gateway import AiProvider
from loreforge_api.ai.models import AiJob
from loreforge_api.ai.prompting import PROMPT_VERSION
from loreforge_api.ai.schema import SCHEMA_VERSION
from loreforge_api.campaigns.policy import NOT_FOUND, CampaignAccess, CampaignAction, authorize
from loreforge_api.errors import ApiError
from loreforge_api.lore.models import LoreEntry

LIST_LIMIT = 50


def ai_unavailable() -> ApiError:
    return ApiError(
        503, "ai_unavailable", "AI assistance is not available. Everything else keeps working."
    )


def queue_extraction(
    db: Session,
    access: CampaignAccess,
    actor: uuid.UUID,
    *,
    notes: str,
    include_gm_secrets: bool,
    provider: AiProvider,
    operation_id: uuid.UUID,
) -> AiJob:
    authorize(access, CampaignAction.USE_AI)
    if provider.name == "none":
        raise ai_unavailable()
    job = AiJob(
        campaign_id=access.campaign.id,
        created_by=actor,
        operation_id=operation_id,
        kind="debrief_extraction",
        status="queued",
        schema_version=SCHEMA_VERSION,
        prompt_version=PROMPT_VERSION,
        provider=provider.name,
        notes=notes,
        notes_sha256=hashlib.sha256(notes.encode()).hexdigest(),
        include_gm_secrets=include_gm_secrets,
        context_refs=[],  # filled by the worker when it retrieves context
    )
    db.add(job)
    db.flush()
    return job


def _locked_job(db: Session, access: CampaignAccess, job_id: uuid.UUID) -> AiJob:
    job = db.scalars(
        select(AiJob)
        .where(AiJob.campaign_id == access.campaign.id, AiJob.id == job_id)
        .with_for_update()
    ).first()
    if job is None:
        raise NOT_FOUND
    return job


def cancel_job(db: Session, access: CampaignAccess, job_id: uuid.UUID) -> AiJob:
    """A queued job is cancelled at once; a running one when its worker next records."""
    authorize(access, CampaignAction.USE_AI)
    job = _locked_job(db, access, job_id)
    if job.status == "queued":
        job.status, job.finished_at = "cancelled", datetime.now(UTC)
        job.error_code = None  # an earlier retryable error no longer describes the job
    elif job.status == "running":
        job.cancel_requested = True
    else:
        raise ApiError(409, "job_finished", "This job has already finished.")
    db.flush()
    return job


def get_job(db: Session, access: CampaignAccess, job_id: uuid.UUID) -> AiJob:
    authorize(access, CampaignAction.USE_AI)
    job = db.scalar(
        select(AiJob).where(AiJob.campaign_id == access.campaign.id, AiJob.id == job_id)
    )
    if job is None:
        raise NOT_FOUND
    return job


def list_jobs(db: Session, access: CampaignAccess) -> list[AiJob]:
    authorize(access, CampaignAction.USE_AI)
    return list(
        db.scalars(
            select(AiJob)
            .where(AiJob.campaign_id == access.campaign.id)
            .order_by(AiJob.created_at.desc(), AiJob.id.desc())
            .limit(LIST_LIMIT)
        )
    )


def stale_jobs(db: Session, jobs: list[AiJob]) -> set[uuid.UUID]:
    """Jobs whose retrieved context has changed since (04-ai: flag stale results)."""
    ids = {uuid.UUID(ref["entry_id"]) for job in jobs for ref in job.context_refs}
    current = {
        row.id: row.revision
        for row in db.execute(select(LoreEntry.id, LoreEntry.revision).where(LoreEntry.id.in_(ids)))
    }
    return {
        job.id
        for job in jobs
        if any(current.get(uuid.UUID(r["entry_id"])) != r["revision"] for r in job.context_refs)
    }
