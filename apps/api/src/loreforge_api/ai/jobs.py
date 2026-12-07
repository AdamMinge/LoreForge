"""Extraction jobs: queue (with scoped retrieval) inside the operation's transaction,
then call the provider *outside* any transaction, validate, and record the outcome.

Nothing here writes lore, publications or canon: results are GM-private candidates.
A job is ``running`` (with ``started_at``) while the provider is called. Any failure after
that is recorded as a failed job, so only a process crash can leave one ``queued`` or
``running``; recovering those belongs to the P0-07 worker.
"""

import hashlib
import logging
import uuid
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from loreforge_api.ai.gateway import AiProvider, ProviderResult, ProviderUnavailable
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
MAX_MODEL_CHARS = 64  # the ai_job.model column
MAX_USAGE_KEYS = 10
MAX_USAGE_VALUE = 10**12


def ai_unavailable() -> ApiError:
    return ApiError(
        503, "ai_unavailable", "AI assistance is not available. Everything else keeps working."
    )


@dataclass(frozen=True)
class Queued:
    job: AiJob
    prompt: Prompt
    context_ids: frozenset[uuid.UUID]


def _context(entries: list[LoreEntry], *, include_gm_secrets: bool) -> list[ContextEntry]:
    """Every field sent, opted-in secrets included, is charged against one budget."""
    budget = MAX_CONTEXT_CHARS
    context = []
    for entry in entries:
        if budget <= 0:
            break
        fields = []
        secret = entry.gm_secret if include_gm_secrets else ""
        for value in (entry.title, entry.summary, entry.body, secret):
            kept = value[:budget]
            budget -= len(kept)
            fields.append(kept)
        title, summary, body, kept_secret = fields
        context.append(
            ContextEntry(entry.id, entry.revision, title, summary, body, kept_secret or None)
        )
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
    context = _context(
        retrieve(db, access.campaign.id, notes), include_gm_secrets=include_gm_secrets
    )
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


@dataclass
class _Run:
    attempts: int = 0
    corrections: list[str] = field(default_factory=list)
    outcome: ValidatedExtraction | None = None
    error_code: str | None = None
    model: str | None = None
    usage: dict[str, int] = field(default_factory=dict)


def _add_usage(run: _Run, usage: object) -> None:
    """Provider metadata is untrusted too: only bounded non-negative integer counters."""
    if not isinstance(usage, dict):
        return
    for key, value in list(usage.items())[:MAX_USAGE_KEYS]:
        if type(value) is int and 0 <= value <= MAX_USAGE_VALUE:
            name = str(key)[:40]
            run.usage[name] = min(run.usage.get(name, 0) + value, MAX_USAGE_VALUE)


def _call(queued: Queued, provider: AiProvider, run: _Run) -> None:
    """The provider loop with one bounded correction. No database access here."""
    prompt = queued.prompt
    while run.attempts < MAX_ATTEMPTS:
        run.attempts += 1
        try:
            answer = provider.complete(prompt)
            if not isinstance(answer, ProviderResult) or not isinstance(answer.text, str):
                raise TypeError("provider returned no text")
        except ProviderUnavailable:
            run.error_code = "ai_unavailable"
            return
        except Exception as error:
            # Type only: provider messages may contain keys, hosts or prompt text.
            logger.warning(
                "ai_provider_failed job=%s error_type=%s", queued.job.id, type(error).__name__
            )
            run.error_code = "ai_provider_error"
            return
        run.model = str(answer.model)[:MAX_MODEL_CHARS] or None
        _add_usage(run, answer.usage)
        try:
            run.outcome = validate_extraction(answer.text, queued.job.notes, queued.context_ids)
            return
        except OutputInvalid as invalid:
            run.corrections.append(invalid.code)
            prompt = build_correction(queued.prompt, [invalid.code])
    run.error_code = "ai_output_invalid"


def _locked(db: Session, job_id: uuid.UUID) -> AiJob:
    return db.scalars(select(AiJob).where(AiJob.id == job_id).with_for_update()).one()


def _record(db: Session, job_id: uuid.UUID, run: _Run) -> None:
    job = _locked(db, job_id)
    job.attempts = run.attempts
    job.model = run.model
    job.usage = run.usage or None
    job.finished_at = datetime.now(UTC)
    if run.outcome is not None:
        job.status, job.result = "succeeded", _result(run.outcome, run.corrections)
    else:
        job.status, job.error_code = "failed", run.error_code or "internal_error"
        job.result = {"corrections": run.corrections} if run.corrections else None
    db.commit()


def execute(db: Session, queued: Queued, provider: AiProvider) -> None:
    """Runs the provider with no database transaction open, then records the outcome.

    Any unexpected failure after the job was queued (a database error while recording,
    output the database cannot store, a bug) becomes a visible ``internal_error`` job
    instead of a job stranded as ``queued`` behind an already-recorded operation.
    """
    job_id = queued.job.id
    db.commit()  # make sure no transaction (or lock) is held during the provider call
    run = _Run()
    try:
        job = _locked(db, job_id)
        job.status, job.started_at = "running", datetime.now(UTC)
        db.commit()
        _call(queued, provider, run)
        _record(db, job_id, run)
    except Exception as error:
        db.rollback()
        logger.error("ai_job_failed job=%s error_type=%s", job_id, type(error).__name__)
        _record(db, job_id, replace(run, outcome=None, error_code="internal_error"))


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
