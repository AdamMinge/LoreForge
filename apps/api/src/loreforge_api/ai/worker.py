"""The AI job worker (P0-07, ADR-0010): a separate process using PostgreSQL job rows.

* **Claim.** ``FOR UPDATE SKIP LOCKED`` over runnable queued jobs and running jobs whose
  lease expired (a crashed worker), so two workers never run one job and none waits.
* **Re-authorize.** The job's creator must still be allowed ``ai.use`` in its campaign.
* **Count, then prepare.** The run and its lease are committed first; scoped context is
  then retrieved and the prompt built. A failure while preparing fails that job alone
  (``internal_error``) and never blocks the queue. No transaction or lock is held while
  the provider is called.
* **Fence.** The outcome is recorded only while this worker still holds the lease; a
  worker that lost it (it hung past the lease and another worker took over) writes
  nothing. A cancel requested meanwhile discards the result.
* **Bound.** Transient provider unavailability is retried with backoff; every job runs at
  most ``MAX_RUNS`` times, counting runs abandoned by crashes; then it fails visibly.

Run with ``python -m loreforge_api.ai.worker``.
"""

import logging
import os
import signal
import socket
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Engine, and_, or_, select
from sqlalchemy.orm import Session

from loreforge_api.ai.gateway import AiProvider, ProviderResult, ProviderUnavailable, provider_for
from loreforge_api.ai.models import AiJob
from loreforge_api.ai.prompting import ContextEntry, Prompt, build_correction, build_prompt
from loreforge_api.ai.retrieval import MAX_CONTEXT_CHARS, retrieve
from loreforge_api.ai.validation import OutputInvalid, ValidatedExtraction, validate_extraction
from loreforge_api.campaigns.policy import CampaignAction, authorize, resolve_campaign_access
from loreforge_api.config import Settings
from loreforge_api.db import make_engine
from loreforge_api.errors import ApiError
from loreforge_api.lore.models import LoreEntry

logger = logging.getLogger("loreforge_api.ai.worker")  # not __main__ under -m

MAX_ATTEMPTS = 2  # per run: the first answer plus one bounded correction
MAX_RUNS = 3  # per job, counting runs abandoned by a crash
DEFAULT_LEASE = timedelta(minutes=5)  # must exceed MAX_ATTEMPTS x the provider timeout
BACKOFF = (timedelta(seconds=30), timedelta(minutes=2))  # before runs 2 and 3
MAX_MODEL_CHARS = 64  # the ai_job.model column
MAX_USAGE_KEYS = 10
MAX_USAGE_VALUE = 10**12
MAX_IDLE_BACKOFF_SECONDS = 30.0
TRANSIENT = frozenset({"ai_unavailable"})


@dataclass(frozen=True)
class Claimed:
    job_id: uuid.UUID
    owner: str
    notes: str
    prompt: Prompt
    context_ids: frozenset[uuid.UUID]


@dataclass(frozen=True)
class Settled:
    """The claim itself finished the job (abandoned too often, or no longer authorized)."""

    job_id: uuid.UUID


@dataclass
class _Run:
    attempts: int = 0
    corrections: list[str] = field(default_factory=list)
    outcome: ValidatedExtraction | None = None
    error_code: str | None = None
    model: str | None = None
    usage: dict[str, int] = field(default_factory=dict)
    lease_lost: bool = False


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


def _settle(job: AiJob, status: str, now: datetime, error_code: str | None = None) -> None:
    job.status, job.error_code, job.finished_at = status, error_code, now
    job.lease_owner = job.lease_expires_at = None


def claim(db: Session, *, owner: str, now: datetime, lease: timedelta) -> Claimed | Settled | None:
    """Takes one runnable job under a lease and commits; None when there is nothing to do."""
    job = db.scalars(
        select(AiJob)
        .where(
            or_(
                and_(AiJob.status == "queued", AiJob.available_at <= now),
                and_(AiJob.status == "running", AiJob.lease_expires_at < now),
            )
        )
        .order_by(AiJob.available_at, AiJob.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    ).first()
    if job is None:
        db.rollback()
        return None
    if job.cancel_requested:  # its worker died before honouring the cancel
        _settle(job, "cancelled", now)
        db.commit()
        return Settled(job.id)
    if job.run_count >= MAX_RUNS:
        logger.warning("ai_job_abandoned job=%s runs=%s", job.id, job.run_count)
        _settle(job, "failed", now, "ai_job_abandoned")
        db.commit()
        return Settled(job.id)
    try:
        access = resolve_campaign_access(db, job.created_by, job.campaign_id)
        authorize(access, CampaignAction.USE_AI)
    except ApiError:
        _settle(job, "failed", now, "ai_not_authorized")
        db.commit()
        return Settled(job.id)
    job.status, job.lease_owner, job.lease_expires_at = "running", owner, now + lease
    job.run_count += 1
    job.started_at = job.started_at or now
    job.error_code = None
    job_id, notes = job.id, job.notes
    campaign_id, secrets = job.campaign_id, job.include_gm_secrets
    db.commit()  # the run counts before any step that could fail
    try:
        context = _context(retrieve(db, campaign_id, notes), include_gm_secrets=secrets)
        prompt = build_prompt(notes, context, include_gm_secrets=secrets)
        claimed = Claimed(job_id, owner, notes, prompt, frozenset(c.id for c in context))
        fenced = _fenced(db, job_id, owner)
        if fenced is None:  # pragma: no cover - lost within the first seconds of a lease
            db.rollback()
            return Settled(job_id)
        fenced.context_refs = [{"entry_id": str(c.id), "revision": c.revision} for c in context]
        db.commit()
        return claimed
    except Exception as error:
        db.rollback()
        logger.error("ai_job_prepare_failed job=%s error_type=%s", job_id, type(error).__name__)
        fenced = _fenced(db, job_id, owner)
        if fenced is not None:
            _settle(fenced, "failed", now, "internal_error")
        db.commit()
        return Settled(job_id)


def _fenced(db: Session, job_id: uuid.UUID, owner: str) -> AiJob | None:
    """The job, locked, only while this worker still holds its lease."""
    return db.scalars(
        select(AiJob)
        .where(
            AiJob.id == job_id,
            AiJob.status == "running",
            AiJob.lease_owner == owner,
        )
        .with_for_update()
    ).first()


def _heartbeat(db: Session, claimed: Claimed, until: datetime) -> str:
    """Renews the lease: "ok", "lost" (another worker owns the job) or "cancelled"."""
    job = _fenced(db, claimed.job_id, claimed.owner)
    if job is None:
        db.rollback()
        return "lost"
    if job.cancel_requested:
        db.rollback()
        return "cancelled"
    job.lease_expires_at = until
    db.commit()
    return "ok"


def _clean(value: object, limit: int) -> str:
    """Provider text the database can store: no NUL, no lone surrogates, bounded."""
    text = str(value).encode("utf-8", "replace").decode("utf-8").replace("\x00", "")
    return text[:limit]


def _add_usage(run: _Run, usage: object) -> None:
    """Provider metadata is untrusted too: only bounded non-negative integer counters."""
    if not isinstance(usage, dict):
        return
    for key, value in list(usage.items())[:MAX_USAGE_KEYS]:
        if type(value) is int and 0 <= value <= MAX_USAGE_VALUE:
            name = _clean(key, 40)
            run.usage[name] = min(run.usage.get(name, 0) + value, MAX_USAGE_VALUE)


def _call(claimed: Claimed, provider: AiProvider, run: _Run, heartbeat: Callable[[], str]) -> None:
    """The provider loop with one bounded correction. No transaction is open here."""
    prompt = claimed.prompt
    while run.attempts < MAX_ATTEMPTS:
        if run.attempts:
            state = heartbeat()
            if state != "ok":  # a cancel is recorded by _record; a lost lease is not ours
                run.lease_lost = state == "lost"
                return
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
                "ai_provider_failed job=%s error_type=%s", claimed.job_id, type(error).__name__
            )
            run.error_code = "ai_provider_error"
            return
        run.model = _clean(answer.model, MAX_MODEL_CHARS) or None
        _add_usage(run, answer.usage)
        try:
            run.outcome = validate_extraction(answer.text, claimed.notes, claimed.context_ids)
            return
        except OutputInvalid as invalid:
            run.corrections.append(invalid.code)
            prompt = build_correction(claimed.prompt, [invalid.code])
    run.error_code = "ai_output_invalid"


def _result(outcome: ValidatedExtraction, corrections: list[str]) -> dict[str, Any]:
    return {
        "abstained": outcome.abstained,
        "abstain_reason": outcome.abstain_reason,
        "candidates": [c.model_dump(mode="json") for c in outcome.accepted],
        "rejected": [{"index": r.index, "code": r.code} for r in outcome.rejected],
        "corrections": corrections,
    }


def _record(db: Session, claimed: Claimed, run: _Run, now: datetime) -> None:
    job = _fenced(db, claimed.job_id, claimed.owner)
    if job is None:  # the lease was lost: another worker owns the job now
        db.rollback()
        logger.warning("ai_lease_lost job=%s", claimed.job_id)
        return
    job.attempts += run.attempts
    job.model = run.model or job.model
    usage = dict(job.usage or {})
    for key, value in run.usage.items():
        usage[key] = min(usage.get(key, 0) + value, MAX_USAGE_VALUE)
    job.usage = usage or None
    if job.cancel_requested:
        job.result = None
        _settle(job, "cancelled", now)
    elif run.outcome is not None:
        job.result = _result(run.outcome, run.corrections)
        _settle(job, "succeeded", now)
    elif run.error_code in TRANSIENT and job.run_count < MAX_RUNS:
        job.status, job.error_code = "queued", run.error_code  # visible while it waits
        job.available_at = now + BACKOFF[min(job.run_count, len(BACKOFF)) - 1]
        job.lease_owner = job.lease_expires_at = None
    else:
        job.result = {"corrections": run.corrections} if run.corrections else None
        _settle(job, "failed", now, run.error_code or "internal_error")
    db.commit()


def run_one(
    engine: Engine,
    provider: AiProvider,
    *,
    owner: str,
    now: datetime | None = None,
    lease: timedelta = DEFAULT_LEASE,
) -> bool:
    """Claims and runs at most one job. False when there was nothing to do."""

    def clock() -> datetime:
        return now or datetime.now(UTC)

    with Session(engine, expire_on_commit=False) as db:
        claimed = claim(db, owner=owner, now=clock(), lease=lease)
        if claimed is None:
            return False
        if isinstance(claimed, Settled):
            return True
        run = _Run()
        try:
            _call(claimed, provider, run, lambda: _heartbeat(db, claimed, clock() + lease))
            if run.lease_lost:
                logger.warning("ai_lease_lost job=%s", claimed.job_id)
                return True
            _record(db, claimed, run, clock())
        except Exception as error:
            # Never leave the job running behind a live worker: record a visible failure.
            db.rollback()
            logger.error("ai_job_failed job=%s error_type=%s", claimed.job_id, type(error).__name__)
            # Only the fixed code: whatever made the first write fail is left out.
            failure = replace(run, outcome=None, error_code="internal_error", model=None, usage={})
            _record(db, claimed, failure, clock())
    return True


def serve(
    engine: Engine,
    provider: AiProvider,
    *,
    stop: threading.Event,
    poll_seconds: float = 2.0,
    owner: str | None = None,
    lease: timedelta = DEFAULT_LEASE,
) -> None:
    """Runs jobs until ``stop`` is set. Sleeps ``poll_seconds`` when idle; after errors
    (e.g. the database is restarting) it backs off exponentially, up to 30 s."""
    owner = owner or f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
    logger.info("ai_worker_started owner=%s provider=%s", owner, provider.name)
    failures = 0
    while not stop.is_set():
        try:
            worked = run_one(engine, provider, owner=owner, lease=lease)
            failures = 0
        except Exception as error:
            failures += 1
            logger.error(
                "ai_worker_error error_type=%s failures=%s", type(error).__name__, failures
            )
            stop.wait(min(poll_seconds * 2 ** (failures - 1), MAX_IDLE_BACKOFF_SECONDS))
            continue
        if not worked:
            stop.wait(poll_seconds)
    logger.info("ai_worker_stopped owner=%s", owner)


def main() -> None:  # pragma: no cover - process entry point, exercised by the e2e stack
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    settings = Settings()  # read from the environment
    stop = threading.Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: stop.set())
    serve(make_engine(settings), provider_for(settings), stop=stop)


if __name__ == "__main__":  # pragma: no cover
    main()
