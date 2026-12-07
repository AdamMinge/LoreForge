# ADR-0010: Durable job worker, request hygiene and browser reconnect

- **Date:** 2026-12-07
- **Status:** Accepted for Phase 0 (P0-07).
- **Requirements / decisions:**
  - 02-architecture "Jobs" and "Reconnect"
  - 10-acceptance REL-05, REL-06 and SEC-10
  - ADR-0007 (operations)
  - ADR-0009 (AI boundary); its "Execution" steps are replaced by this ADR
  - roadmap P0-07

## Decision

### Jobs run in a separate worker process

- **The API only queues.**
  - `POST …/ai/extractions` records a `queued` job inside the operation's transaction (ADR-0007) and returns it.
  - The GM polls the job for its outcome.
  - The API never calls a provider, so a slow or hung provider cannot pin request threads.
- **The worker.**
  - It runs as `python -m loreforge_api.ai.worker`: a compose service with no ports, using the same domain code and PostgreSQL rows as the API. There is no message broker.
  - It loops `run_one`; when idle, it sleeps 2 s. After an error (for example while the database restarts) it backs off exponentially: 2, 4, 8 and 16 s, then every 30 s.
  - SIGTERM or SIGINT stops it after the current job.
- **Claim.**
  - `SELECT … FOR UPDATE SKIP LOCKED` over:
    - `queued` jobs whose `available_at` has passed;
    - `running` jobs whose `lease_expires_at` has passed (the worker crashed).
  - Two workers never take the same job, and neither waits for the other.
  - The claim then:
    1. re-authorizes the creator for `ai.use` in the job's campaign (otherwise the job fails with `ai_not_authorized`);
    2. sets `running`, `lease_owner`, `lease_expires_at = now + 5 min` and `run_count + 1`, and **commits**: the run counts before any step that could fail;
    3. retrieves the scoped context and builds the prompt, then records the context references under the lease.
  - If step 3 fails (for example a statement timeout), only that job fails, with `internal_error`. The queue never stalls behind a job that cannot be prepared.
- **Call.**
  - The provider is called with no transaction open.
  - Before the correction attempt, the worker renews its lease. If another worker took the job over, it stops without calling again. If the GM asked to cancel, it stops too and records the job as cancelled.
  - Provider metadata (model name, usage keys) is cleaned before it is stored: no NUL, no lone surrogates, bounded length.
  - If recording an outcome fails, the fallback record keeps only the fixed `internal_error` code and drops the provider metadata, so the job never stays `running`.
- **Fenced recording.** The outcome is written only by `SELECT … FOR UPDATE WHERE status='running' AND lease_owner = me`. A worker that lost its lease writes nothing. Its provider call may have been wasted, which is bounded by `MAX_RUNS`.
- **Outcomes.**
  - Succeeded.
  - Failed with a fixed code.
  - Back to `queued` with backoff (30 s, then 2 min), when the provider was unavailable and runs remain.
  - Cancelled, if the GM asked meanwhile; the result is discarded.
  - Any unexpected error after the claim is recorded as `internal_error`.
- **Bounded runs.**
  - At most `MAX_RUNS = 3` runs per job, counting runs abandoned by crashes; then the job fails with `ai_job_abandoned`.
  - Within a run, at most 2 provider calls (the answer and one correction).
  - Invalid output and provider errors are not transient and are never re-run.
- **Cancellation.** `POST …/ai/extractions/{id}/cancel` takes an Operation-Id and is GM-only.
  - A queued job is cancelled at once; an earlier retryable error code is cleared.
  - For a running job, `cancel_requested` is set; the worker honours it when recording, and so does any later claim.
  - A finished job answers `409 job_finished`.
- **Clock.** Lease and backoff times come from the worker's own clock and are compared with stored times. All processes run on one host (ADR-0002), so their clocks agree. A multi-host deployment would switch to the database's `now()`.
- **Timeouts.** A real provider adapter must time out well inside the lease: 2 calls × timeout + margin < 5 min (ADR-0009 release gate). A hung call past the lease is safe: another worker recovers the job, and fencing discards the late result.

### Request hygiene (SEC-10)

- **Access log.** One structured line per request:

  ```
  request method=… route=<template> status=… duration_ms=… request_id=…
  ```

  - The route is the **template**, for example `/campaigns/{campaign_id}/feed`, never the concrete path. An unmatched path logs as `<unmatched>`.
  - The query string, headers, cookies and body are never logged. Uvicorn's own access log stays off.
  - Caddy keeps no access log. A global `log default` filter deletes `request>uri` and `request>headers` from every Caddy log line. Without it, an error line (for example while the API is unreachable) would carry the query string and headers such as `X-Csrf-Token`. `scripts/prod-smoke.sh` checks this by sending canaries while the API is stopped.
  - Invitation tokens live in the URL fragment (`#/invite/…`), which browsers never send.
- **Rate limit.**
  - Every authenticated request counts against a per-**account** sliding window: 300 per minute by default (`LOREFORGE_REQUESTS_PER_MINUTE`).
  - A request over the limit gets `429 rate_limited` with `Retry-After`.
  - The key is the account, never a client address a client could forge.
  - The limit leaves room for several tabs polling every 3 s.
  - Like the login limits, it lives in the API process; one API process is the Phase 0 deployment.

### Browser reconnect (REL-05)

- **There is no offline queue** (02-architecture). Unsent text lives only in memory.
- **Unknown outcomes.** Both of these mean "outcome unknown":
  - a dropped connection;
  - a bare `502/503/504` from the proxy (the API is down or restarting; no JSON envelope).

  A change with an Operation-Id is retried automatically twice with the **same key**. After that it surfaces as "may or may not have been saved".
- **Exempt routes.** Login, logout, invitation redemption and preview are never retried automatically (ADR-0007 exemptions).
- **The lore editor** shows one of:
  - "Unsaved changes."
  - "Saving…"
  - "Saved."
  - "Not saved yet: … may or may not have reached the server", with the text kept and a **Retry sending** button.
- **Retry.**
  - Retry resends the **same** payload, including the `expected_revision` fixed when the editor opened, with the **same** Operation-Id. The server applies a key at most once, so the retry cannot duplicate an effect that already happened. A reload that shows a newer revision does not change what is retried.
  - **Until an attempt's outcome is definite, every save reuses its key, even with changed text.** The server then applies at most one of them. If the earlier attempt had arrived, a changed body answers `409 operation_id_reused`, and the editor says "Your earlier save reached the server…", keeping the text.
  - Definite outcomes:
    - success;
    - a 4xx other than 408 and 429, such as validation or a revision conflict.

    A 408, 429 or 5xx keeps the key: nothing was applied, and the next attempt is still the same action.
  - The save buttons are disabled, and submits ignored, while a save is in flight.
- **Unload warning.** While anything is unsent, the page warns before unload (`beforeunload`).
- **Refetching.** The GM view and the player feed refetch committed state on `online` and on window focus, as well as on their normal polls.

## Options considered

- **Running jobs inside the request (the P0-06 probe):** replaced. It ties a provider's latency to request threads and cannot recover after a crash.
- **A message broker (Redis, RabbitMQ):** not needed. PostgreSQL rows with `SKIP LOCKED` and leases meet the Phase 0 scale, and 02-architecture prefers no mandatory broker.
- **Heartbeats on a timer thread:** not needed while a run makes at most 2 calls, each bounded by the adapter's timeout. The lease is renewed between calls instead.
- **An offline write queue or IndexedDB drafts:** out of scope by specification. In-memory unsent text plus explicit states and an unload warning is the specified behaviour.
- **Rate limiting by client IP:** rejected for authenticated traffic. Players behind one NAT would share a limit, and an address is the forgeable part of a request.
