"""P0-07 T1: durable AI job worker with leases, fencing, bounded retries and cancellation
(REL-06, 02-architecture "jobs"). The API only queues; the worker calls the provider."""

import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from loreforge_api.ai import worker
from loreforge_api.ai.gateway import MockProvider, ProviderUnavailable
from loreforge_api.ai.models import AiJob
from loreforge_api.ai.prompting import Prompt
from loreforge_api.campaigns.models import Campaign
from loreforge_api.identity.models import Workspace
from tests.helpers import csrf, signed_in
from tests.test_ai_jobs import NOTES, answer, extract, lore
from tests.world import World

API = "/api/v1"
# Relative to the real clock: jobs become available at the database's now(), so a fixed
# date would make every claim fail once the wall clock passes it (P0-07 review).
T0 = datetime.now(UTC) + timedelta(minutes=5)
ABSTAIN = '{"abstained": true, "candidates": []}'


def _queue(app: FastAPI, world: World) -> str:
    app.state.ai = MockProvider([])  # the API only checks that a provider is configured
    lore(app, world.campaign_a, "Mira", "A smuggler")
    lore(app, world.campaign_a, "Oskar", "The ferryman")
    r = extract(app, world)
    assert r.status_code == 201, r.text
    job_id: str = r.json()["id"]
    return job_id


def _job(db: Session, job_id: str) -> AiJob:
    db.expire_all()
    return db.get_one(AiJob, uuid.UUID(job_id))


def _run(app: FastAPI, provider: MockProvider, now: datetime, owner: str = "w1") -> bool:
    return worker.run_one(app.state.engine, provider, owner=owner, now=now)


def test_the_api_only_queues_and_never_calls_the_provider(app: FastAPI, world: World) -> None:
    provider = MockProvider([])
    app.state.ai = provider
    lore(app, world.campaign_a, "Mira")
    r = extract(app, world)
    assert r.status_code == 201
    assert (r.json()["status"], r.json()["attempts"], r.json()["started_at"]) == ("queued", 0, None)
    assert provider.prompts == []


def test_the_worker_runs_a_queued_job_and_releases_its_lease(
    app: FastAPI, world: World, db: Session
) -> None:
    job_id = _queue(app, world)
    provider = MockProvider([answer])
    assert _run(app, provider, T0) is True
    assert _run(app, provider, T0) is False  # nothing left
    job = _job(db, job_id)
    assert (job.status, job.attempts, job.run_count) == ("succeeded", 1, 1)
    assert (job.lease_owner, job.lease_expires_at) == (None, None)
    assert {r["entry_id"] for r in job.context_refs}  # retrieval happens in the worker
    gm, _ = signed_in(app, "gm")
    view = gm.get(f"{API}/campaigns/{world.campaign_a}/ai/extractions/{job_id}").json()
    assert view["status"] == "succeeded" and len(view["candidates"]) == 1


def test_a_live_lease_is_never_stolen_and_an_expired_one_is_recovered(
    app: FastAPI, world: World, db: Session
) -> None:
    job_id = _queue(app, world)
    with Session(app.state.engine) as crashed:  # a worker that claims, then dies
        assert worker.claim(crashed, owner="dead", now=T0, lease=worker.DEFAULT_LEASE) is not None
    provider = MockProvider([answer])
    almost = T0 + worker.DEFAULT_LEASE - timedelta(seconds=1)
    assert _run(app, provider, almost) is False
    assert provider.prompts == []
    assert _run(app, provider, T0 + worker.DEFAULT_LEASE + timedelta(seconds=1)) is True
    job = _job(db, job_id)
    assert (job.status, job.run_count) == ("succeeded", 2)


def test_a_worker_that_lost_its_lease_records_nothing(
    app: FastAPI, world: World, db: Session
) -> None:
    job_id = _queue(app, world)
    late = T0 + worker.DEFAULT_LEASE + timedelta(seconds=1)
    rescuer = MockProvider([answer])

    def slow(_: Prompt) -> str:
        # While this worker is "hung", its lease expires and another worker finishes.
        assert _run(app, rescuer, late, owner="w2") is True
        return ABSTAIN

    assert _run(app, MockProvider([slow]), T0, owner="w1") is True
    job = _job(db, job_id)
    assert job.status == "succeeded"
    assert job.result is not None and job.result["abstained"] is False  # w2's result stands
    assert job.run_count == 2


def test_transient_provider_failures_retry_with_backoff_then_fail_visibly(
    app: FastAPI, world: World, db: Session
) -> None:
    job_id = _queue(app, world)

    def down(_: Prompt) -> str:
        raise ProviderUnavailable

    provider = MockProvider([down] * worker.MAX_RUNS)
    now = T0
    for run in range(1, worker.MAX_RUNS + 1):
        assert _run(app, provider, now) is True
        job = _job(db, job_id)
        assert job.run_count == run
        if run < worker.MAX_RUNS:
            assert (job.status, job.error_code) == ("queued", "ai_unavailable")
            assert job.available_at is not None and job.available_at > now
            assert _run(app, provider, job.available_at - timedelta(seconds=1)) is False
            now = job.available_at
    job = _job(db, job_id)
    assert (job.status, job.error_code, job.attempts) == ("failed", "ai_unavailable", 3)
    assert len(provider.prompts) == worker.MAX_RUNS


def test_invalid_output_is_final_after_its_one_correction(
    app: FastAPI, world: World, db: Session
) -> None:
    job_id = _queue(app, world)
    provider = MockProvider(["nope", "still nope"])
    assert _run(app, provider, T0) is True
    assert _run(app, provider, T0 + timedelta(days=1)) is False
    job = _job(db, job_id)
    assert (job.status, job.error_code, job.run_count) == ("failed", "ai_output_invalid", 1)


def test_an_abandoned_job_fails_after_the_run_limit(
    app: FastAPI, world: World, db: Session
) -> None:
    job_id = _queue(app, world)
    now = T0
    for _ in range(worker.MAX_RUNS):
        with Session(app.state.engine) as crashed:
            assert worker.claim(crashed, owner="dead", now=now, lease=worker.DEFAULT_LEASE)
        now += worker.DEFAULT_LEASE + timedelta(seconds=1)
    provider = MockProvider([])
    assert _run(app, provider, now) is True
    job = _job(db, job_id)
    assert (job.status, job.error_code) == ("failed", "ai_job_abandoned")
    assert provider.prompts == []


def test_a_locked_job_is_skipped_not_waited_for(app: FastAPI, world: World, db: Session) -> None:
    job_id = _queue(app, world)
    with Session(app.state.engine) as other:
        other.scalars(select(AiJob).where(AiJob.id == uuid.UUID(job_id)).with_for_update()).one()
        started = time.monotonic()
        assert _run(app, MockProvider([]), T0) is False
        assert time.monotonic() - started < 2
    assert _job(db, job_id).status == "queued"


def test_the_creator_must_still_be_gm_when_the_job_runs(
    app: FastAPI, world: World, db: Session
) -> None:
    job_id = _queue(app, world)
    workspace = db.scalar(select(Campaign.workspace_id).where(Campaign.id == world.campaign_a))
    db.execute(
        update(Workspace).where(Workspace.id == workspace).values(owner_account_id=world.gm2)
    )
    db.commit()
    provider = MockProvider([])
    assert _run(app, provider, T0) is True
    job = _job(db, job_id)
    assert (job.status, job.error_code) == ("failed", "ai_not_authorized")
    assert provider.prompts == []


def _cancel(app: FastAPI, world: World, job_id: str, name: str = "gm") -> int:
    client, token = signed_in(app, name)
    r = client.post(
        f"{API}/campaigns/{world.campaign_a}/ai/extractions/{job_id}/cancel", headers=csrf(token)
    )
    return r.status_code


def test_a_queued_job_can_be_cancelled_before_it_runs(
    app: FastAPI, world: World, db: Session
) -> None:
    job_id = _queue(app, world)
    assert _cancel(app, world, job_id, "alice") == 403
    assert _cancel(app, world, job_id, "oscar") == 404
    assert _cancel(app, world, job_id) == 200
    provider = MockProvider([])
    assert _run(app, provider, T0) is False
    assert _job(db, job_id).status == "cancelled"
    assert provider.prompts == []
    assert _cancel(app, world, job_id) == 409  # already finished


def test_a_cancel_during_the_run_discards_the_result(
    app: FastAPI, world: World, db: Session
) -> None:
    job_id = _queue(app, world)

    def cancelled_meanwhile(prompt: Prompt) -> str:
        assert _cancel(app, world, job_id) == 200
        return answer(prompt)

    assert _run(app, MockProvider([cancelled_meanwhile]), T0) is True
    job = _job(db, job_id)
    assert (job.status, job.result) == ("cancelled", None)


def test_the_worker_loop_runs_jobs_until_stopped(app: FastAPI, world: World, db: Session) -> None:
    job_id = _queue(app, world)
    stop = threading.Event()
    loop = threading.Thread(
        target=worker.serve,
        args=(app.state.engine, MockProvider([answer])),
        kwargs={"stop": stop, "poll_seconds": 0.01, "owner": "loop"},
    )
    loop.start()
    try:
        deadline = time.monotonic() + 10
        while _job(db, job_id).status != "succeeded" and time.monotonic() < deadline:
            time.sleep(0.02)
    finally:
        stop.set()
        loop.join(timeout=5)
    assert not loop.is_alive()
    assert _job(db, job_id).status == "succeeded"
    assert NOTES  # the queued notes were the job's input


def test_a_worker_whose_lease_was_taken_over_cannot_overwrite_the_new_owner(
    app: FastAPI, world: World, db: Session
) -> None:
    job_id = _queue(app, world)
    late = T0 + worker.DEFAULT_LEASE + timedelta(seconds=1)

    def hung(_: Prompt) -> str:
        with Session(app.state.engine) as other:  # w2 takes over and is still running
            assert isinstance(
                worker.claim(other, owner="w2", now=late, lease=worker.DEFAULT_LEASE),
                worker.Claimed,
            )
        return ABSTAIN

    assert _run(app, MockProvider([hung]), T0, owner="w1") is True
    job = _job(db, job_id)
    assert (job.status, job.lease_owner, job.result) == ("running", "w2", None)


def test_a_creator_demoted_to_player_cannot_have_the_job_run(
    app: FastAPI, world: World, db: Session
) -> None:
    from loreforge_api.campaigns.models import Membership

    job_id = _queue(app, world)
    workspace = db.scalar(select(Campaign.workspace_id).where(Campaign.id == world.campaign_a))
    db.execute(
        update(Workspace).where(Workspace.id == workspace).values(owner_account_id=world.gm2)
    )
    db.add(Membership(campaign_id=world.campaign_a, account_id=world.gm, status="active"))
    db.commit()
    provider = MockProvider([])
    assert _run(app, provider, T0) is True
    assert (_job(db, job_id).status, _job(db, job_id).error_code) == ("failed", "ai_not_authorized")
    assert provider.prompts == []


def test_a_worker_stops_calling_the_provider_once_its_lease_is_gone(
    app: FastAPI, world: World, db: Session
) -> None:
    job_id = _queue(app, world)
    late = T0 + worker.DEFAULT_LEASE + timedelta(seconds=1)

    def invalid_then_taken_over(_: Prompt) -> str:
        with Session(app.state.engine) as other:
            assert worker.claim(other, owner="w2", now=late, lease=worker.DEFAULT_LEASE)
        return "not json"  # would normally earn one correction call

    provider = MockProvider([invalid_then_taken_over, ABSTAIN])
    assert _run(app, provider, T0, owner="w1") is True
    assert len(provider.prompts) == 1  # no correction call after the lease was lost
    assert _job(db, job_id).lease_owner == "w2"


# --- P0-07 review ------------------------------------------------------------------------------


def test_a_failure_while_preparing_a_job_fails_it_and_does_not_block_the_queue(
    app: FastAPI, world: World, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    bad = _queue(app, world)
    good = extract(app, world).json()["id"]
    from loreforge_api.ai.retrieval import retrieve as real

    def broken_once(session: Session, campaign: uuid.UUID, notes: str) -> Any:
        if not getattr(broken_once, "done", False):
            broken_once.done = True  # type: ignore[attr-defined]
            raise RuntimeError("statement timeout while retrieving")
        return real(session, campaign, notes)

    monkeypatch.setattr(worker, "retrieve", broken_once)
    provider = MockProvider([answer])
    assert _run(app, provider, T0) is True
    assert (_job(db, bad).status, _job(db, bad).error_code) == ("failed", "internal_error")
    assert _job(db, bad).run_count == 1
    assert _run(app, provider, T0) is True
    assert _job(db, good).status == "succeeded"


def test_a_cancel_during_the_run_prevents_the_correction_call(
    app: FastAPI, world: World, db: Session
) -> None:
    job_id = _queue(app, world)

    def invalid_and_cancelled(_: Prompt) -> str:
        assert _cancel(app, world, job_id) == 200
        return "not json"

    provider = MockProvider([invalid_and_cancelled, ABSTAIN])
    assert _run(app, provider, T0) is True
    assert len(provider.prompts) == 1
    assert _job(db, job_id).status == "cancelled"


def test_cancelling_a_retrying_job_clears_its_old_error(
    app: FastAPI, world: World, db: Session
) -> None:
    job_id = _queue(app, world)

    def down(_: Prompt) -> str:
        raise ProviderUnavailable

    assert _run(app, MockProvider([down]), T0) is True
    assert _job(db, job_id).error_code == "ai_unavailable"
    assert _cancel(app, world, job_id) == 200
    assert (_job(db, job_id).status, _job(db, job_id).error_code) == ("cancelled", None)


def test_provider_metadata_the_database_cannot_store_never_strands_the_job(
    app: FastAPI, world: World, db: Session
) -> None:
    from loreforge_api.ai.gateway import ProviderResult

    job_id = _queue(app, world)

    class Nul:
        name = "mock"

        def complete(self, prompt: Prompt) -> ProviderResult:
            return ProviderResult(answer(prompt), "model\x00x", {"in\x00put": 5})

    assert worker.run_one(app.state.engine, Nul(), owner="w1", now=T0) is True
    job = _job(db, job_id)
    assert job.status == "succeeded"
    assert job.model is not None and "\x00" not in job.model
    assert job.lease_owner is None


def test_the_worker_logs_under_its_module_name() -> None:
    assert worker.logger.name == "loreforge_api.ai.worker"


def test_the_worker_backs_off_while_the_database_is_unreachable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def down(*_: Any, **__: Any) -> bool:
        raise OSError("connection refused")

    class Stop:
        def __init__(self) -> None:
            self.waits: list[float] = []

        def is_set(self) -> bool:
            return len(self.waits) >= 6

        def wait(self, seconds: float) -> None:
            self.waits.append(seconds)

    monkeypatch.setattr(worker, "run_one", down)
    stop = Stop()
    worker.serve(None, MockProvider([]), stop=stop, poll_seconds=2.0, owner="w")  # type: ignore[arg-type]
    assert stop.waits == [2.0, 4.0, 8.0, 16.0, 30.0, 30.0]


def test_when_recording_fails_the_fallback_keeps_only_the_fixed_code(
    app: FastAPI, world: World, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from loreforge_api.ai.gateway import ProviderResult

    job_id = _queue(app, world)
    monkeypatch.setattr(worker, "_clean", lambda value, limit: str(value))  # cleaning bypassed

    class Nul:
        name = "mock"

        def complete(self, prompt: Prompt) -> ProviderResult:
            return ProviderResult(answer(prompt), "model\x00x", {})

    assert worker.run_one(app.state.engine, Nul(), owner="w1", now=T0) is True
    job = _job(db, job_id)
    assert (job.status, job.error_code, job.model) == ("failed", "internal_error", None)
