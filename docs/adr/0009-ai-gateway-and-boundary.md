# ADR-0009: AI gateway, untrusted-output boundary and extraction jobs

- **Date:** 2026-12-07
- **Status:** Accepted for Phase 0 (P0-06), with a mock provider only. Choosing a real provider is open decision #2. Adding one means one adapter behind the same protocol, plus the opt-in, budgeted smoke test described below.
- **Requirements / decisions:**
  - 04-ai
  - 10-acceptance AI-01, AI-03 and SEC-09 (AI-02 and AI-04, regeneration and committing a change set, are Phase 2)
  - 09-decisions WEB-009
  - ADR-0007 (operations)
  - roadmap P0-06

## Decision

### Boundary

- **Who and what.** AI is a GM-only aid (`ai.use`): players get 403, outsiders 404, and nothing reaches the provider for either. The only workflow in Phase 0 is debrief extraction: from session notes to candidate events.
- **No effects.** Results are GM-private candidates stored on the job. No code path from an AI result writes lore, publications, canon or anything player-visible. Accepting a candidate (AI-04) will be an explicit GM change set in Phase 2, under ADR-0007.
- **No tools.** The model has no tools, no database access, no URL fetching and no execution. The server alone performs retrieval, scoped by the caller's `Access`, so the campaign never comes from notes or model output.
- **Model output is untrusted data.** It is parsed with the strict, versioned schema `extraction/1` (Pydantic, `extra=forbid`, strict types). The schema has no action, visibility or publication field, so "publish", "visibility" or "action" in an answer makes the whole output invalid. Then, outside the model:
  - every evidence quote must equal `notes[start:end]`, using Python string indices (code points) into notes stored in NFC. The quote is compared in NFC. Because the model sees the notes JSON-escaped, its offsets are hints: a quote found exactly once in the notes is re-anchored by the server, and an ambiguous one is never guessed;
  - a quote must carry meaning of its own: at least 12 characters and 2 words. A single letter or a bare name proves nothing. No server check can judge whether a real quote *supports* a claim; GM review (Phase 2) is the control for that, and the evaluation reports it (below);
  - text PostgreSQL cannot store (NUL) makes the output `schema_invalid`;
  - every `entity_id` must be in the set the server retrieved, otherwise the candidate is rejected with `unsupported_reference`;
  - a candidate with no valid evidence is rejected with `no_valid_evidence`;
  - an abstention together with candidates is invalid.

  A per-item rejection is reported by index and code; a whole-output failure by code only. The output is never echoed.
- **Prompt.**
  - The fixed system instruction says that `<untrusted>` content is data, and carries the JSON schema.
  - The notes and each lore entry are JSON-encoded, and these characters are escaped as `\uXXXX`:
    - `<` and `>`, so content cannot close its block or open a fake one;
    - their look-alikes (fullwidth and angle quotes);
    - every character a reader cannot see: controls, format characters such as bidi overrides, zero-width and tag characters, line and paragraph separators, private use and unassigned characters.

    The data is unchanged, only inert. Each lore block is labelled with the entry ID and revision.
  - `gm_secret` is included only when the GM opts in for that job (`include_gm_secrets`, default false), following 04-ai's guidance against sending secrets unless needed.
- **Bounded correction.** If validation fails, the model gets one retry whose prompt names the error codes only, never the rejected text. If the retry also fails, the job is `failed` with `ai_output_invalid`, and nothing is partially applied.

### Gateway and configuration

- **Protocol.** `AiProvider.complete(prompt) -> ProviderResult(text, model, usage)`. The adapters are:
  - `NoProvider`, the default (`LOREFORGE_AI_PROVIDER=none`). Extraction answers `503 ai_unavailable` before any job is created, and the rest of the app is unaffected (AI-03).
  - `AbstainingProvider` (`mock`), for local demos only: it always returns a valid abstention and is refused in production.
  - `MockProvider`, the scripted test double.
- **Provider faults.** A fault becomes a failed job with a fixed code: `ai_unavailable` or `ai_provider_error`. The provider's exception message is never returned or logged; only the exception type is logged, because messages can contain keys, hosts or prompt text.
- **Provider metadata is untrusted too.** The model name is cut to 64 characters, and usage keeps at most 10 non-negative integer counters.
- **A future real adapter** must:
  - take its key as a `SecretStr`;
  - set connect and read timeouts and an output-size cap (a release gate: a hung upstream must not pin request threads);
  - run under a per-campaign concurrency limit (the P0-07 worker);
  - pin model and configuration per job;
  - record usage;
  - send nothing beyond the prompt.

  The real-provider smoke test is opt-in: an environment flag, a budget cap and sanitized fixtures only. It is not run in Phase 0.

### Jobs

- **The job record.** `ai_job` (migration 0008) records:
  - kind, status and `schema_version`/`prompt_version`
  - provider and model
  - attempts and usage
  - `notes_sha256`, plus the notes themselves (GM-private, needed to re-check evidence)
  - the `context_refs` (entry ID and revision) used, `include_gm_secrets` and the operation
  - the **validated** result only; raw model text is never stored
  - `error_code` and timestamps
- **Execution.**
  1. The request's operation transaction queues the job and retrieves its context (ADR-0007; a replay never creates a second job).
  2. After that commit, the job is marked `running` with `started_at`, and the provider is called **outside any database transaction**.
  3. The outcome is written in a second, short transaction under a row lock.
  4. A replay renders the stored job and never calls the provider again.

  Any failure after step 1 (a database error while recording, a bug) is recorded as a `failed` job with `internal_error`. Otherwise the job would stay `queued` behind an operation already recorded as successful, and a retry would replay it forever. Only a process crash can leave a job `queued` or `running`; recovering those, a worker lease and timeouts all belong to P0-07.
- **Staleness.** A job is reported `stale` when any retrieved entry's revision has changed since (04-ai). This over-flags (for example an edit to a secret that was never sent), and newly created relevant entries are not detected. Both are accepted for the probe.

### Retrieval

- **Scope.** Lore entries of the caller's campaign only, at most 8 entries. Every field sent is charged against one 8 000-character budget: title, summary, body, and `gm_secret` only when opted in. A secret that is not sent costs nothing.
- **Matching.** PostgreSQL full text search with the `simple` configuration:
  - Terms are letters and digits only (nothing tsquery could interpret), at most 200 of them, with a small English and Polish stopword list.
  - Polish diacritics are folded on both sides with the built-in `translate()`. The entry side is a stored generated column, `lore_entry.retrieval_vector`, built from title, summary and body only (never `gm_secret`) and GIN-indexed (migration 0009), so a request does not re-parse every entry.
  - Terms match by prefix (the first `max(4, length − 2)` characters), a cheap stand-in for stemming. The `pl_plain` fixture found the need: "przy Wilczej Skale" in the notes did not match the entry "Wilcza Skała".
  - This trades precision for recall. The 8-entry cap and the reference check bound the effect: a wrongly retrieved entry can only appear as a cited reference the GM reviews.
- **Locale.** Python and PostgreSQL may lower-case non-Polish letters differently under a C or ICU collation. This affects recall only; the deployed image uses en_US.utf8.
- **Later.** Semantic and hybrid retrieval (pgvector) and real Polish stemming (a dictionary) are later options, to be measured against the fixtures.

### Evaluation baseline (Phase 0)

- **Fixtures.** Twelve synthetic Polish and English fixtures, in `tests/fixtures/ai/`, each with human labels (`expect.supported`), cover:
  - plain extraction
  - ambiguity, contradiction (abstention) and an unsupported claim
  - a fabricated quote, a misattributed real quote and forged references
  - malformed output (corrected, and failing twice)
  - instruction injection in the notes and in lore
- **Baseline.** These numbers measure the server's guarantees against scripted outputs, not a real model. On the mock model:
  - outcome match 12/12
  - schema-valid outputs 10/15 (5 invalid outputs were scripted on purpose)
  - evidence linkage 7/7
  - unsupported candidates accepted: 1, the misattributed quote, which no server check can detect. It stays a GM-private draft.
  - abstentions preserved 1/1
  - lore or publication writes 0
- **Phase 2 thresholds.** Zero unreviewed canonical writes and 100% evidence linkage for accepted candidates are hard requirements whatever the model. Schema-valid rate and abstention correctness will be measured on the real provider and fixed after its smoke test, per 10-acceptance "AI evaluation thresholds fixed after Phase 0".

## Options considered

- **Function calling or tools for retrieval:** rejected. Scope must be enforced by the server, not requested by the model (04-ai, SEC-09).
- **Storing raw model output for debugging:** rejected. It could contain secrets echoed from an opted-in context and is not needed: the validated result and error codes are enough.
- **Running the provider inside the request transaction:** rejected. It would hold locks and a pooled connection open for the call's duration, against `idle_in_transaction_session_timeout`.
- **The `unaccent` extension:** not used. It needs `CREATE EXTENSION` privileges in every environment, and built-in `translate()` covers the Polish alphabet.
