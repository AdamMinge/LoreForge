"""P0-06 T2: persisted GM-only extraction jobs with scoped retrieval (AI-01, AI-03)."""

import json
import re
import uuid
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from loreforge_api.ai.gateway import (
    MockProvider,
    NoProvider,
    ProviderFailed,
    ProviderUnavailable,
)
from loreforge_api.ai.models import AiJob
from loreforge_api.ai.prompting import Prompt
from loreforge_api.config import Settings
from loreforge_api.lore.models import LoreEntry
from loreforge_api.publication.models import Publication
from tests.helpers import csrf, signed_in
from tests.world import SECRET_MARKER, World

API = "/api/v1"
NOTES = "Mira paid the ferryman Oskar five gold coins. Oskar vanished into the fog."


def lore(app: FastAPI, campaign: uuid.UUID, title: str, body: str = "") -> str:
    gm, token = signed_in(app, "gm")
    r = gm.post(
        f"{API}/campaigns/{campaign}/lore",
        json={"title": title, "body": body, "gm_secret": f"{SECRET_MARKER} {title}"},
        headers=csrf(token),
    )
    assert r.status_code == 201, r.text
    entry_id: str = r.json()["id"]
    return entry_id


def context_ids(prompt: Prompt) -> list[str]:
    return re.findall(r'kind="lore" id="([0-9a-f-]+)"', prompt.user)


def answer(prompt: Prompt) -> str:
    """A well-behaved model: one candidate citing the notes and every retrieved entry."""
    quote = "Mira paid the ferryman Oskar five gold coins"
    start = NOTES.index(quote)
    candidate = {
        "kind": "event",
        "summary": "Mira paid Oskar",
        "entity_ids": context_ids(prompt),
        "evidence": [{"start": start, "end": start + len(quote), "quote": quote}],
        "confidence": "high",
    }
    return json.dumps({"abstained": False, "candidates": [candidate]})


def extract(
    app: FastAPI,
    world: World,
    body: dict[str, Any] | None = None,
    name: str = "gm",
    key: uuid.UUID | None = None,
) -> httpx2.Response:
    client, token = signed_in(app, name)
    return client.post(
        f"{API}/campaigns/{world.campaign_a}/ai/extractions",
        json=body or {"notes": NOTES},
        headers={**csrf(token), "Operation-Id": str(key or uuid.uuid4())},
    )


def done(
    app: FastAPI,
    world: World,
    body: dict[str, Any] | None = None,
    key: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Queue an extraction, let the worker run it to a final state, and read it back."""
    r = extract(app, world, body, key=key)
    assert r.status_code == 201, r.text
    assert r.json()["status"] in {"queued", "succeeded", "failed", "cancelled"}
    drain(app)
    gm, _ = signed_in(app, "gm")
    job: dict[str, Any] = gm.get(
        f"{API}/campaigns/{world.campaign_a}/ai/extractions/{r.json()['id']}"
    ).json()
    return job


def drain(app: FastAPI) -> None:
    """Run the worker until every job is final. The clock is moved past any backoff."""
    from datetime import UTC, datetime, timedelta

    from loreforge_api.ai import worker

    later = datetime.now(UTC) + timedelta(days=1)
    for _ in range(50):
        if not worker.run_one(app.state.engine, app.state.ai, owner="test", now=later):
            return
        later += timedelta(days=1)
    raise AssertionError("the worker did not settle")


def jobs(db: Session) -> int:
    db.expire_all()
    return db.scalar(select(func.count()).select_from(AiJob)) or 0


@pytest.fixture
def entries(app: FastAPI, world: World) -> dict[str, str]:
    return {
        "mira": lore(app, world.campaign_a, "Mira", "A smuggler"),
        "oskar": lore(app, world.campaign_a, "Oskar", "The ferryman"),
        "unrelated": lore(app, world.campaign_a, "Old Mill", "Ruins"),
        "foreign": lore(app, world.campaign_b, "Mira", "Another campaign's Mira"),
    }


def test_extraction_returns_validated_candidates_from_scoped_context(
    app: FastAPI, world: World, entries: dict[str, str]
) -> None:
    provider = MockProvider([answer])
    app.state.ai = provider
    job = done(app, world)
    assert (job["status"], job["attempts"], job["schema_version"]) == (
        "succeeded",
        1,
        "extraction/1",
    )
    assert {c["entry_id"] for c in job["context"]} == {entries["mira"], entries["oskar"]}
    (candidate,) = job["candidates"]
    assert sorted(candidate["entity_ids"]) == sorted([entries["mira"], entries["oskar"]])
    assert candidate["evidence"][0]["quote"].startswith("Mira paid")
    (prompt,) = provider.prompts
    assert entries["foreign"] not in prompt.user  # never another campaign's lore
    assert entries["unrelated"] not in prompt.user  # only what the notes call for
    assert SECRET_MARKER not in prompt.system + prompt.user  # secrets need an opt-in
    assert job["stale"] is False


def test_gm_secrets_reach_the_provider_only_on_opt_in(
    app: FastAPI, world: World, entries: dict[str, str]
) -> None:
    provider = MockProvider([answer])
    app.state.ai = provider
    done(app, world, {"notes": NOTES, "include_gm_secrets": True})
    assert f"{SECRET_MARKER} Mira" in provider.prompts[0].user


def test_invalid_output_gets_one_correction_with_codes_only(
    app: FastAPI, world: World, entries: dict[str, str]
) -> None:
    provider = MockProvider(["GARBAGE-OUTPUT {", answer])
    app.state.ai = provider
    job = done(app, world)
    assert (job["status"], job["attempts"]) == ("succeeded", 2)
    retry = provider.prompts[1].user
    assert "malformed_json" in retry
    assert "GARBAGE-OUTPUT" not in retry


def test_twice_invalid_output_fails_visibly_and_changes_nothing(
    app: FastAPI, world: World, entries: dict[str, str], db: Session
) -> None:
    app.state.ai = MockProvider(['{"abstained": false, "candidates": [], "publish": true}', "nope"])
    before = [(e.title, e.revision) for e in db.scalars(select(LoreEntry).order_by(LoreEntry.id))]
    job = done(app, world)
    assert (job["status"], job["error_code"], job["attempts"]) == ("failed", "ai_output_invalid", 2)
    assert job["candidates"] == []
    assert "nope" not in json.dumps(job)
    db.expire_all()
    assert [
        (e.title, e.revision) for e in db.scalars(select(LoreEntry).order_by(LoreEntry.id))
    ] == before
    assert db.scalar(select(func.count()).select_from(Publication)) == 0


def test_a_replay_neither_creates_a_job_nor_calls_the_provider_again(
    app: FastAPI, world: World, entries: dict[str, str], db: Session
) -> None:
    provider = MockProvider([answer])
    app.state.ai = provider
    key = uuid.uuid4()
    first = extract(app, world, key=key)
    drain(app)
    again = extract(app, world, key=key)
    drain(app)
    assert again.headers["Operation-Replayed"] == "true"
    assert again.json()["id"] == first.json()["id"]
    assert again.json()["status"] == "succeeded"  # the current state, re-rendered
    assert len(provider.prompts) == 1
    assert jobs(db) == 1


def test_without_a_provider_extraction_is_unavailable_and_play_continues(
    app: FastAPI, world: World, db: Session
) -> None:
    app.state.ai = NoProvider()
    r = extract(app, world)
    assert (r.status_code, r.json()["error"]["code"]) == (503, "ai_unavailable")
    assert jobs(db) == 0
    lore(app, world.campaign_a, "Still works")
    gm, token = signed_in(app, "gm")
    roll = gm.post(
        f"{API}/campaigns/{world.campaign_a}/rolls",
        json={"expression": "1d20"},
        headers=csrf(token),
    )
    assert roll.status_code == 201


@pytest.mark.parametrize(
    ("failure", "code"),
    [
        (ProviderUnavailable(), "ai_unavailable"),
        (ProviderFailed("upstream said: key sk-live-123 invalid"), "ai_provider_error"),
        (RuntimeError("connection to 10.0.0.5:443 refused"), "ai_provider_error"),
    ],
)
def test_a_provider_failure_is_a_visible_failed_job_without_details(
    app: FastAPI, world: World, entries: dict[str, str], failure: Exception, code: str
) -> None:
    def fail(_: Prompt) -> str:
        raise failure

    app.state.ai = MockProvider([fail] * 3)  # unavailability is retried (bounded)
    job = done(app, world)
    assert (job["status"], job["error_code"]) == ("failed", code)
    assert "sk-live" not in json.dumps(job)
    assert "10.0.0.5" not in json.dumps(job)


def test_only_the_gm_can_use_ai(
    app: FastAPI, world: World, entries: dict[str, str], db: Session
) -> None:
    provider = MockProvider([])
    app.state.ai = provider
    for name, expected in (("alice", 403), ("oscar", 404), ("carol", 404)):
        assert extract(app, world, name=name).status_code == expected
        client, _ = signed_in(app, name)
        assert (
            client.get(f"{API}/campaigns/{world.campaign_a}/ai/extractions").status_code == expected
        )
    assert provider.prompts == []  # no provider call was even attempted
    assert jobs(db) == 0


def test_a_result_becomes_stale_when_its_context_changes(
    app: FastAPI, world: World, entries: dict[str, str]
) -> None:
    app.state.ai = MockProvider([answer])
    job = done(app, world)
    gm, token = signed_in(app, "gm")
    gm.patch(
        f"{API}/campaigns/{world.campaign_a}/lore/{entries['mira']}",
        json={"expected_revision": 1, "summary": "changed"},
        headers=csrf(token),
    )
    again = gm.get(f"{API}/campaigns/{world.campaign_a}/ai/extractions/{job['id']}").json()
    assert again["stale"] is True
    listed = gm.get(f"{API}/campaigns/{world.campaign_a}/ai/extractions").json()
    assert [j["id"] for j in listed] == [job["id"]]


def test_invalid_input_is_refused_without_echo(app: FastAPI, world: World) -> None:
    app.state.ai = MockProvider([])
    for body in ({"notes": ""}, {"notes": "x" * 20_001}, {"notes": NOTES, "model": "gpt-x"}):
        r = extract(app, world, body)
        assert r.status_code == 422
        assert "ferryman" not in r.text


def test_mock_provider_is_refused_in_production() -> None:
    with pytest.raises(ValueError, match="ai_provider"):
        Settings(
            environment="production",
            database_url="postgresql+psycopg://u:p@db/x",
            cookie_secure=True,
            allowed_origins=["https://lf.example"],
            asset_dir="/var/lib/loreforge/assets",
            ai_provider="mock",
        )


# --- review fixes (P0-06 T4) -------------------------------------------------------------------


def _status(db: Session) -> list[tuple[str, int, str | None]]:
    db.expire_all()
    return [(j.status, j.attempts, j.error_code) for j in db.scalars(select(AiJob))]


def test_output_postgresql_cannot_store_never_strands_the_job(
    app: FastAPI, world: World, entries: dict[str, str], db: Session
) -> None:
    """A NUL in model text (an injected note can ask for it) once left the job queued."""

    def poisoned(prompt: Prompt) -> str:
        return answer(prompt).replace("Mira paid Oskar", "Mira\\u0000paid")

    app.state.ai = MockProvider([poisoned, poisoned])
    key = uuid.uuid4()
    job = done(app, world, key=key)
    assert (job["status"], job["error_code"]) == ("failed", "ai_output_invalid")
    assert job["corrections"] == ["schema_invalid", "schema_invalid"]
    again = extract(app, world, key=key)
    assert again.json()["status"] == "failed"
    assert _status(db) == [("failed", 2, "ai_output_invalid")]


def test_odd_provider_metadata_is_bounded_not_fatal(
    app: FastAPI, world: World, entries: dict[str, str]
) -> None:
    class Odd:
        name = "mock"

        def complete(self, prompt: Prompt) -> Any:
            from loreforge_api.ai.gateway import ProviderResult

            usage: Any = {"input_tokens": "12", "output_tokens": 7, "flag": True, "neg": -3}
            return ProviderResult(answer(prompt), "m" * 300, usage)

    app.state.ai = Odd()
    job = done(app, world)
    assert job["status"] == "succeeded"
    assert len(job["model"]) <= 64
    assert job["usage"] == {"output_tokens": 7}


def test_a_failure_while_recording_the_outcome_fails_the_job_visibly(
    app: FastAPI,
    world: World,
    entries: dict[str, str],
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from loreforge_api.ai import worker

    def broken(*_: Any) -> Any:
        raise RuntimeError("secret detail sk-live-9")

    monkeypatch.setattr(worker, "_result", broken)
    app.state.ai = MockProvider([answer])
    key = uuid.uuid4()
    job = done(app, world, key=key)
    assert (job["status"], job["error_code"]) == ("failed", "internal_error")
    assert "sk-live" not in json.dumps(job)
    assert extract(app, world, key=key).json()["status"] == "failed"
    assert _status(db) == [("failed", 1, "internal_error")]


def test_the_job_is_running_while_the_provider_is_called(
    app: FastAPI, world: World, entries: dict[str, str], db: Session
) -> None:
    seen: list[tuple[str, bool]] = []

    def observe(prompt: Prompt) -> str:
        db.expire_all()
        job = db.scalars(select(AiJob)).one()
        seen.append((job.status, job.started_at is not None))
        return answer(prompt)

    app.state.ai = MockProvider([observe])
    job = done(app, world)
    assert seen == [("running", True)]
    assert job["status"] == "succeeded"
    assert job["started_at"] is not None


def test_context_including_opted_in_secrets_stays_within_one_budget(
    app: FastAPI, world: World
) -> None:
    from loreforge_api.ai.retrieval import MAX_CONTEXT_CHARS

    gm, token = signed_in(app, "gm")
    for title in ("Mira", "Oskar"):
        r = gm.post(
            f"{API}/campaigns/{world.campaign_a}/lore",
            json={
                "title": title,
                "summary": "s" * 19_000,
                "body": "b" * 50_000,
                "gm_secret": "g" * 90_000,
            },
            headers=csrf(token),
        )
        assert r.status_code == 201, r.text
    provider = MockProvider([answer])
    app.state.ai = provider
    done(app, world, {"notes": NOTES, "include_gm_secrets": True})
    user = provider.prompts[0].user
    assert len(user) <= len(NOTES) + MAX_CONTEXT_CHARS + 600  # tags, ids, JSON keys


def test_notes_are_stored_in_nfc_and_nul_is_refused(app: FastAPI, world: World) -> None:
    import unicodedata

    app.state.ai = MockProvider([lambda _: '{"abstained": true, "candidates": []}'])
    nfd = unicodedata.normalize("NFD", "Zofia zatopiła łódź.")
    job = done(app, world, {"notes": nfd})
    assert job["notes"] == unicodedata.normalize("NFC", nfd)
    r = extract(app, world, {"notes": "Mira\u0000paid"})
    assert (r.status_code, r.json()["error"]["code"]) == (422, "validation_error")


def test_nul_in_any_request_text_is_a_validation_error(app: FastAPI, world: World) -> None:
    gm, token = signed_in(app, "gm")
    for body in ({"title": "Mi\u0000ra"}, {"title": "Mira", "body": "x\u0000"}):
        r = gm.post(f"{API}/campaigns/{world.campaign_a}/lore", json=body, headers=csrf(token))
        assert (r.status_code, r.json()["error"]["code"]) == (422, "validation_error")
        assert "\u0000" not in r.text and "\\u0000" not in r.text


def test_reading_one_job_is_gm_only(app: FastAPI, world: World, entries: dict[str, str]) -> None:
    app.state.ai = MockProvider([answer])
    job_id = extract(app, world).json()["id"]
    for name, campaign, expected in (
        ("gm", world.campaign_a, 200),
        ("alice", world.campaign_a, 403),
        ("oscar", world.campaign_a, 404),
        ("carol", world.campaign_a, 404),
        ("gm", world.campaign_b, 404),  # never through another campaign's URL
    ):
        client, _ = signed_in(app, name)
        r = client.get(f"{API}/campaigns/{campaign}/ai/extractions/{job_id}")
        assert r.status_code == expected, (name, campaign)


def test_a_provider_failure_logs_only_the_error_type(
    app: FastAPI, world: World, entries: dict[str, str], caplog: pytest.LogCaptureFixture
) -> None:
    def fail(_: Prompt) -> str:
        raise RuntimeError("Bearer sk-live-777 to 10.0.0.9 with prompt Mira paid")

    app.state.ai = MockProvider([fail])
    with caplog.at_level("DEBUG"):
        assert done(app, world)["error_code"] == "ai_provider_error"
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "ai_provider_failed" in logged and "RuntimeError" in logged
    for leak in ("sk-live-777", "10.0.0.9", "Mira paid"):
        assert leak not in logged


def test_polish_job_staleness_follows_only_the_entries_it_used(app: FastAPI, world: World) -> None:
    notes = "Zofia zatopiła łódź przy Wilczej Skale."
    used = lore(app, world.campaign_a, "Wilcza Skała", "Klif nad zatoką")
    other = lore(app, world.campaign_a, "Stary Młyn", "Ruiny")
    app.state.ai = MockProvider([lambda _: '{"abstained": true, "candidates": []}'])
    job = done(app, world, {"notes": notes})
    assert [c["entry_id"] for c in job["context"]] == [used]
    gm, token = signed_in(app, "gm")
    url = f"{API}/campaigns/{world.campaign_a}"

    def stale() -> bool:
        flag: bool = gm.get(f"{url}/ai/extractions/{job['id']}").json()["stale"]
        return flag

    gm.patch(f"{url}/lore/{other}", json={"expected_revision": 1, "body": "x"}, headers=csrf(token))
    assert stale() is False  # an unrelated edit does not stale the job
    gm.patch(f"{url}/lore/{used}", json={"expected_revision": 1, "body": "y"}, headers=csrf(token))
    assert stale() is True


def test_secrets_not_sent_do_not_use_up_the_context_budget(app: FastAPI, world: World) -> None:
    gm, token = signed_in(app, "gm")
    bodies = {}
    for title in ("Mira", "Oskar"):
        bodies[title] = f"{title} history " + "h" * 3_000
        r = gm.post(
            f"{API}/campaigns/{world.campaign_a}/lore",
            json={"title": title, "body": bodies[title], "gm_secret": "g" * 90_000},
            headers=csrf(token),
        )
        assert r.status_code == 201, r.text
    provider = MockProvider([answer])
    app.state.ai = provider
    done(app, world)
    user = provider.prompts[0].user
    assert all(body in user for body in bodies.values())
