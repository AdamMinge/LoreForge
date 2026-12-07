# P0-07: Deployment, reconnect and job recovery (implementation plan)

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal (08-roadmap exit criterion):**
- Two desktop browser profiles reach the app over HTTPS.
- The proxy settings are verified.
- After a disconnect or restart, the browser reloads committed state.
- A worker lease left behind by a crash is recovered.
- The logs reveal no secrets.

**Spec:**
- 02-architecture "Deployment", the worker and jobs paragraph, and the reconnect paragraph
- ADR-0002 (proposed; validated here)
- 10-acceptance REL-05, REL-06 (the Phase 0 part) and SEC-10
- P0-03 and P0-04 deferrals: poll rate limits, remote latency re-measurement, the browser half of REL-05
- P0-06 deferrals: worker, lease, timeouts, concurrency

## Decisions (reversible defaults, recorded in ADR-0002 and a new ADR-0010)

| Topic | Default |
|---|---|
| Remote access (open decision #1) | **Not decided by the GM.** The default is **option A**: Caddy's internal CA with a configurable site address (`LOREFORGE_SITE_ADDRESS`, for example `loreforge.lan`), and the proxy bound to `127.0.0.1` unless `LOREFORGE_BIND_ADDRESS` says otherwise. Option B (public DNS with ACME) means removing `tls internal` and setting a public name, which is documented and not run. |
| Production stack | `infra/compose.prod.yaml`: `db` (no ports), `migrate`, `api` (no host ports), `worker` and `proxy` (Caddy, the only published ports). The web app is a static production build served by Caddy from the same origin as `/api`. |
| Proxy trust | uvicorn runs with `--proxy-headers --forwarded-allow-ips=<the proxy's fixed IP on an internal network>`. Caddy replaces any client-sent `X-Forwarded-*` headers (no `trusted_proxies`). |
| Proxy hardening | HTTP redirects to HTTPS; HSTS; `nosniff`, `Referrer-Policy: no-referrer`, `frame-ancestors 'none'`; request body limit aligned with the upload limit; read, write and dial timeouts; `/api/v1/ready` is not routed publicly; docs are off in production; no static route to assets; access log without query strings or credentials. |
| API logs (SEC-10) | One structured line per request: method, **route template**, status, duration and request ID. Never the query string, headers, cookies or body. |
| Poll rate limit | A per-account sliding window on authenticated reads, giving `429 rate_limited` with `Retry-After`. It lives in the process, like the login limits (single API process, ADR-0003). |
| AI jobs (REL-06) | Execution moves out of the request: `POST` returns the job `queued`, and a separate `worker` process claims jobs with `FOR UPDATE SKIP LOCKED`. The worker: <ul><li>holds a **lease** (`lease_owner`, `lease_expires_at`) and extends it between attempts;</li><li>calls the provider outside any transaction;</li><li>records the outcome **fenced** by its lease, so a worker that lost its lease writes nothing;</li><li>retries transient provider failures with backoff up to `MAX_RUNS`, then fails visibly;</li><li>recovers an expired lease (a crash) by re-claiming the job, bounded by `MAX_RUNS`.</li></ul>The GM can cancel a job; cancellation is honoured before any result is recorded. |
| Browser reconnect (REL-05) | No offline queue (02-architecture): <ul><li>the client refetches committed state on `online`, focus and the next poll;</li><li>an editor with unsent changes shows "Not saved" and warns before the page unloads;</li><li>a save that may or may not have arrived is retried with the **same** Operation-Id, so it cannot have a duplicate effect.</li></ul>|
| Browser trust in tests | A Chrome profile with its own NSS database trusts the Caddy root, the same step a player performs, with no `ignoreHTTPSErrors`. `curl --cacert` verifies the chain separately. |

## Tasks

- [x] **T1 Durable AI job worker (REL-06):**
  - Migration 0010 adds `lease_owner`, `lease_expires_at`, `run_count`, `available_at`, `cancel_requested` and the `cancelled` status.
  - `ai/worker.py` provides `claim`, `run_one` and the loop; `python -m loreforge_api.ai.worker`.
  - The routes: POST returns the job `queued`; `POST …/{id}/cancel` takes an Operation-Id.
  - Tests:
    - the API never calls the provider;
    - the worker runs a queued job;
    - an expired lease is recovered and a live lease is not stolen;
    - a stale worker's result is discarded (fencing);
    - transient failures are retried with backoff up to `MAX_RUNS`, then `failed`;
    - invalid output is not retried beyond its correction;
    - a cancel before and during a run;
    - two workers never run one job;
    - provider failures are logged by type only.
- [ ] **T2 Request logging and rate limits (SEC-10):**
  - The access-log middleware: route template, never the query string or cookie.
  - The per-account read rate limit with `Retry-After`.
  - Tests: log lines for a request carrying a token in the query, a cookie and a password body; 429 after the limit; the limit is keyed by account, not by a forged `X-Forwarded-For`.
- [ ] **T3 Production stack and HTTPS (ADR-0002):**
  - The static web build stage, `infra/Caddyfile`, `infra/compose.prod.yaml` and `infra/.env.prod.example`.
  - `scripts/prod-smoke.sh`, on a disposable project, checks:
    - the certificate chain verifies against the Caddy root;
    - HTTP redirects to HTTPS;
    - HSTS and the security headers;
    - `ready` and `docs` are not public;
    - login cookie flags: `Secure`, `HttpOnly`, `SameSite`;
    - only the proxy publishes ports;
    - a forged `X-Forwarded-For` cannot evade the login limit;
    - the worker is running;
    - no secrets in any service log.
- [ ] **T4 Two browser profiles over HTTPS, reconnect and restart (REL-05):**
  - The web client: refetch on `online`; a "Not saved" state and a `beforeunload` warning for dirty editors.
  - Vitest tests for those.
  - `scripts/e2e.sh --https` runs the journeys against the production stack with a CA-trusting Chrome profile.
  - A new journey:
    - GM and player in two profiles;
    - the API container restarts mid-session and the player's page recovers committed state;
    - a save whose response is lost after commit (`route.fetch` then abort) is retried with the same key: one effect;
    - a save that never reached the server stays visible as not saved.
  - Remote latency re-measured through the proxy.
- [ ] **T5 Review and evidence:** an independent review; ADR-0002 validated (accepted, with decision #1 still open); ADR-0010 (jobs worker and reconnect); `evidence/P0-07.md`; progress.

## Review focus

- A worker that resumes after its lease expired and another worker finished the job.
- A provider call that hangs past the lease.
- A forged `X-Forwarded-For` or `Forwarded` header reaching the API.
- A token in a query string reaching any log (Caddy or API).
- A reload during an uncertain save.
