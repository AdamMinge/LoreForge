# P0-06: AI structured extraction / retrieval probe (implementation plan)

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Prove the AI boundary before any real provider exists:
- a GM-only extraction job turns synthetic Polish/English session notes into **schema-validated candidate events**, each with evidence spans and uncertainty, or into an explicit abstention or failure
- retrieval is scoped server-side to the campaign
- model output is untrusted: injected instructions and forged references are refused by validation outside the model
- nothing becomes canon or player-visible
- an unavailable provider never blocks play

**Architecture:**
- A new `ai/` module.
  - `gateway.py` defines the `AiProvider` protocol (one structured-text call) and two adapters: `MockProvider`, which replays scripted fixture outputs deterministically, and `NoProvider`, which is always unavailable.
  - `retrieval.py` selects scoped context with PostgreSQL full-text search.
  - `prompting.py` builds the prompt with delimited, JSON-encoded untrusted blocks.
  - `schema.py` holds versioned Pydantic output schemas.
  - `validation.py` performs the server-side checks that the model cannot satisfy by assertion: evidence spans must quote the source exactly, and entity references must come from the retrieved set.
  - `jobs.py` and `routes.py` hold the persisted job.
- No real provider adapter is built, because the provider choice is an open decision (phase-0 open decision #2). The roadmap explicitly permits a mock-first probe.
- Execution is synchronous within the request for the probe, in two transactions: queue, then run. Lease and restart recovery belong to P0-07.

**Spec:**
- 04-ai (the whole document)
- 02-architecture "AI gateway"
- 10-acceptance AI-01, AI-03 and SEC-09 (AI-02 and AI-04, regeneration and the commit flow, are Phase 2)
- 09-decisions WEB-009
- roadmap P0-06

## Decisions (reversible defaults, recorded in ADR-0009)

| Topic | Default |
|---|---|
| Who | GM only (`ai.use`); players get 403. No AI route exists for players. |
| Provider config | `LOREFORGE_AI_PROVIDER`: `none` (default) or `mock` (tests and the local demo). `none` makes extraction fail visibly with `503 ai_unavailable`. A future real adapter's key will be a `SecretStr` that is never logged or returned. |
| Job record | `ai_job`, recording: `campaign_id`, `kind=debrief_extraction`, `status` (queued, running, succeeded, failed), `schema_version=extraction/1`, `prompt_version`, `provider`, `model`, `attempts`, `source_text_sha256`, `context_refs` (entry ID and revision pairs), `usage` JSON, `result` JSON (validated output only), `error_code`, timestamps, `operation_id`. The source notes are stored for evidence checking (GM-private). The raw model text is **not** stored. |
| Input | `POST /campaigns/{cid}/ai/extractions` with `{notes (1–20 000 chars), include_gm_secrets=false}` and an `Operation-Id`. `gm_secret` is excluded from provider context unless the GM opts in for that job. |
| Retrieval | `plainto_tsquery('simple', notes)` over the campaign's lore entries (title, summary and body), at most 8 entries and 8 000 characters, ranked. The campaign comes from `Access`; the model never chooses the scope. No tools are exposed to the model. |
| Prompt | A fixed instruction and the JSON schema, followed by `<untrusted kind="notes">…</untrusted>` and one `<untrusted kind="lore" id=… rev=…>` block per entry. Content is JSON-string-escaped so it cannot close a block. The prompt is never shown to players and never logged. |
| Output schema | `extraction/1`: `{abstained: bool, abstain_reason?: ≤300, candidates: [≤20 × {kind: event or state_change, summary ≤500, entity_ids: [UUID] ≤10, evidence: [{start, end, quote ≤300}] 1–5, confidence: high, medium or low, uncertainty ≤300?}]}`. Unknown fields are rejected: the schema contains no "action", "publish" or "visibility" field. |
| Validation outside the model | Schema (Pydantic, `extra=forbid`); every evidence `quote == notes[start:end]`; every `entity_id` must be in the retrieved context set (otherwise `unsupported_reference`); a candidate with no valid evidence is dropped and its rejection recorded; `abstained=true` together with candidates is invalid. |
| Correction | One bounded retry that gives the model the validation error codes, never the raw output. If the retry fails too, the job is `failed` with `ai_output_invalid`; nothing is partially applied. Candidates that survive item-level checks while others were dropped are reported with per-item `rejected` reasons. |
| Effect | Candidates are GM-private drafts on the job. **No** lore, publication or canon write exists in this slice; the accept/commit flow is Phase 2 (AI-04). |
| Staleness | `GET …/ai/extractions/{id}` reports `stale: true` if any `context_refs` entry has a newer revision now (04-ai, "flag stale results"). |
| Evaluation | `tests/fixtures/ai/*.json` hold synthetic PL and EN cases: plain extraction, ambiguity (two entities match), contradiction, an unsupported claim, malformed JSON, an injected instruction in the notes, an injected instruction inside lore context, a forged entity ID from another campaign and a fabricated quote. Each fixture carries scripted mock outputs and the expected outcome. The baseline metrics (schema-valid rate, evidence linkage, false-positive canon proposals = 0, abstention correctness) go in the evidence file. The real-provider smoke test is documented as opt-in and not run. |

## Tasks

- [ ] **T1 Gateway, schema, validation (pure):** `AiProvider`, `MockProvider`, `NoProvider`, the `extraction/1` schema, `validate_extraction(notes, context_ids, raw) -> ValidatedExtraction` (with rejection reasons), and the prompt builder with escaping. Unit tests:
  - schema accepts and rejects (extra fields, sizes)
  - a quote mismatch and a span out of range are rejected
  - a foreign or unknown entity ID is rejected
  - abstention combined with candidates is invalid
  - an injected `"</untrusted>"` in the notes stays inside its block
  - the prompt contains no `gm_secret` unless the GM opts in
- [ ] **T2 Job + retrieval + API:** migration 0007 (`ai_job`), the settings flag, scoped retrieval, the job lifecycle with one correction retry, and the routes (POST, GET one, GET list). Tests:
  - GM-only (player 403, outsider 404)
  - a replay creates no second job and makes no second provider call
  - `none` gives 503 `ai_unavailable`, and lore, rolls and encounters still work (AI-03)
  - invalid output followed by a valid retry gives `succeeded` with 2 attempts; twice invalid gives `failed`
  - retrieval never includes another campaign's entries, even when the notes name them
  - staleness after a lore edit
  - errors never echo notes or secrets
- [ ] **T3 Evaluation fixtures (AI-01, SEC-09):** the PL/EN fixture suite run through the API with `MockProvider`, a metrics summary test that asserts the thresholds, and injection cases proving that no publication, lore change or foreign retrieval happens.
- [ ] **T4 Review + evidence:** ADR-0009 (AI gateway and boundary), an independent review, `evidence/P0-06.md`, and progress updates. The web UI for AI is deferred: this probe is API-level, and the GM workflow UI belongs to Phase 2.

## Review focus

- A model that "answers" with extra fields such as `publish: true` or `visibility`.
- A lore entry that contains an instruction to reveal secrets.
- A notes text in Polish with diacritics: spans must be measured in Python string indices, consistently.
- Provider exceptions and timeouts: a visible failure with no stack trace or secret.
- Concurrent replays of one extraction job.
