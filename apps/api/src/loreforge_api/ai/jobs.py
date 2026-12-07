"""Extraction jobs: queue (with scoped retrieval) inside the operation's transaction,
then call the provider *outside* any transaction, validate, and record the outcome.

Nothing here writes lore, publications or canon: results are GM-private candidates.
Restart recovery of a job left ``queued`` by a crash belongs to the P0-07 worker.
"""

import hashlib
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from loreforge_api.ai.gateway import AiProvider, ProviderUnavailable
from loreforge_api.ai.models import AiJob
from loreforge_api.ai.prompting import (
    PROMPT_VERSION,
    ContextEntry,
    Prompt,
    build_correction,
    build_prompt,
)
from loreforge_api.ai.retrieval import MAX_CONTEXT_CHARS, retrieve
from loreforge_api.ai.schema import SCHEMA_VERSION
from loreforge_api.ai.validation import OutputInvalid, ValidatedExtraction, validate_extraction
from loreforge_api.campaigns.policy import NOT_FOUND, CampaignAccess, CampaignAction, authorize
from loreforge_api.errors import ApiError
from loreforge_api.lore.models import LoreEntry

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 2  # the first answer plus one bounded correction
LIST_LIMIT = 50


def ai_unavailable() -> ApiError:
    return ApiError(
        503, "ai_unavailable", "AI assistance is not available. Everything else keeps working."
    )


@dataclass(frozen=True)
class Queued:
    job: AiJob
    prompt: Prompt
    context_ids: frozenset[uuid.UUID]


def _context(entries: list[LoreEntry]) -> list[ContextEntry]:
    budget = MAX_CONTEXT_CHARS
    context = []
    for entry in entries:
        body = entry.body[: max(0, budget - len(entry.title) - len(entry.summary))]
        budget -= len(entry.title) + len(entry.summary) + len(body)
        context.append(
            ContextEntry(
                entry.id, entry.revision, entry.title, entry.summary, body, entry.gm_secret
            )
        )
        if budget <= 0:
            break
    return context


def queue_extraction(
    db: Session,
    access: CampaignAccess,
    actor: uuid.UUID,
    *,
    notes: str,
    include_gm_secrets: bool,
    provider: AiProvider,
    operation_id: uuid.UUID,
) -> Queued:
    authorize(access, CampaignAction.USE_AI)
    if provider.name == "none":
        raise ai_unavailable()
    context = _context(retrieve(db, access.campaign.id, notes))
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
        context_refs=[{"entry_id": str(c.id), "revision": c.revision} for c in context],
    )
    db.add(job)
    db.flush()
    prompt = build_prompt(notes, context, include_gm_secrets=include_gm_secrets)
    return Queued(job, prompt, frozenset(c.id for c in context))


def _result(outcome: ValidatedExtraction, corrections: list[str]) -> dict[str, Any]:
    return {
        "abstained": outcome.abstained,
        "abstain_reason": outcome.abstain_reason,
        "candidates": [c.model_dump(mode="json") for c in outcome.accepted],
        "rejected": [{"index": r.index, "code": r.code} for r in outcome.rejected],
        "corrections": corrections,
    }


def execute(db: Session, queued: Queued, provider: AiProvider) -> None:
    """Runs the provider with no database transaction open, then records the outcome."""
    job_id, notes = queued.job.id, queued.job.notes
    db.commit()  # make sure no transaction (or lock) is held during the provider call
    prompt = queued.prompt
    attempts, corrections = 0, []
    outcome: ValidatedExtraction | None = None
    error_code: str | None = None
    model: str | None = None
    usage: dict[str, int] = {}
    while attempts < MAX_ATTEMPTS:
        attempts += 1
        try:
            answer = provider.complete(prompt)
        except ProviderUnavailable:
            error_code = "ai_unavailable"
            break
        except Exception as error:
            # Type only: provider messages may contain keys, hosts or prompt text.
            logger.warning("ai_provider_failed job=%s error_type=%s", job_id, type(error).__name__)
            error_code = "ai_provider_error"
            break
        model = answer.model
        for key, value in answer.usage.items():
            usage[key] = usage.get(key, 0) + value
        try:
            outcome = validate_extraction(answer.text, notes, queued.context_ids)
            break
        except OutputInvalid as invalid:
            corrections.append(invalid.code)
            prompt = build_correction(queued.prompt, [invalid.code])
    if outcome is None and error_code is None:
        error_code = "ai_output_invalid"

    job = db.get_one(AiJob, job_id, with_for_update=True)
    job.attempts = attempts
    job.model = model
    job.usage = usage or None
    job.finished_at = datetime.now(UTC)
    if outcome is not None:
        job.status, job.result = "succeeded", _result(outcome, corrections)
    else:
        job.status, job.error_code = "failed", error_code
        job.result = {"corrections": corrections} if corrections else None
    db.commit()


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
