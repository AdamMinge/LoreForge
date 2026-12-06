# 02 — Architecture

## Deployment and technology baseline

One logical authoritative server, multiple browser clients. Initial deployment is Docker Compose on the GM's server/personal computer, accessible to invited users via a configured network and HTTPS. Do not expose PostgreSQL, worker endpoints or unprotected development servers publicly. Remote access is a deployment decision (trusted private network or correctly configured HTTPS reverse proxy); Phase 0 verifies it before inviting remote players.

- Browser: React, TypeScript, Vite; desktop-first web UI, same frontend application with role-appropriate routes and components.
- API: Python, FastAPI, modular monolith; REST and OpenAPI. Generate TypeScript request/response types from the API contract.
- Storage: PostgreSQL with typed relational core, JSONB for validated extensible properties, full-text search; pgvector for authorized semantic retrieval when needed. Do not require embeddings for basic search.
- Worker: separate process using the same domain services and PostgreSQL durable job records; use polling/leases initially, no mandatory message broker.
- Assets: access-controlled local filesystem adapter first; object-storage adapter later. Store metadata/ownership in PostgreSQL. Do not expose a static assets directory containing private content.
- Development and production configuration separated; pin compatible dependencies after Phase 0. Exact libraries, versions and authentication implementation are ADR choices after testing, not instructions to install arbitrary latest packages.

```mermaid
flowchart LR
  GM[GM browser] --> Proxy[HTTPS reverse proxy]
  P1[Player browser] --> Proxy
  P2[Player browser] --> Proxy
  Proxy --> Web[Web frontend]
  Proxy --> API[FastAPI application]
  API --> DB[(PostgreSQL)]
  API --> Assets[(Private asset storage)]
  Worker[Background worker] --> DB
  Worker --> Assets
  Worker --> Provider[Configured AI provider]
  API -. authorized live invalidation .-> Proxy
```

All reads/writes pass through API policy and domain services. Browser caches are disposable; successful server persistence is the durability boundary. A network failure is explicitly shown as such, not as a saved operation.

## Suggested repository structure

```text
apps/
  web/                 # browser UI
  api/                 # HTTP endpoints, identity, authorization
  worker/              # jobs and workflows using domain services
packages/
  python/              # shared domain, mechanics, persistence adapters
  typescript/          # generated API types and shared UI utilities
contracts/             # OpenAPI, structured AI schemas, test fixtures
rpg-systems/           # versioned rules definitions and fixtures
docs/
  adr/                 # validated architecture decisions
  progress/            # phase evidence and status
infra/                 # Compose, deployment and backup configuration
```

Adapt to existing repository conventions; do not create empty packages or services until needed. Suggested logical modules: identity/membership, knowledge, history/publication, sessions, mechanics, assets, search, AI gateway/jobs, debrief and simulation foundations. Keep external adapters behind explicit interfaces. Separate domain and authorization logic from FastAPI routing and persistence.

## API conventions

- Version the API (e.g. /api/v1). Scope campaign routes explicitly, e.g. /campaigns/{campaign_id}/sessions/{session_id}. Derive identity from authenticated session, never from an actor ID supplied by the browser.
- Use separate GM and player read DTOs/projections, including role-qualified search, assets, history, live updates and errors. A player endpoint cannot return generic GM entity JSON. Scope every referenced ID and field. Validate payload with allowlisted schemas; reject unexpected fields.
- Mutations that change shared state accept a stable operation ID (idempotency key) and expected aggregate revision for updates/deletes. Store a unique key scoped to authenticated actor and appropriate resource scope plus request digest and outcome, in the same transaction as the mutation. Same key + same request replays if still authorized; same key + changed request fails. Reauthorize before replay and reproject any response using current permissions; never return a stored raw response that reveals information no longer permitted.
- Use database constraints and an atomic revision check/row lock as appropriate. For multi-object changes validate all revisions and dependencies then commit atomically; conflict returns 409 and a safe resolution path (no secret payload in errors). No silent overwrite.
- Use 401 when authentication is required, 403 for denied actions where existence is already permitted, and indistinguishable 404 for inaccessible/nonexistent resources where disclosure is risky. Return structured error codes, validation field errors and request IDs.
- Date/time stored in UTC; distinguish world-fiction time from actual timestamps. Pagination and deterministic ordering for lists. Server validates upload MIME, size, ownership and usage; use protected serving routes and safe rendering.
- Schema migrations versioned and tested; backup before production migration and document recovery.

## Concurrent clients

Start with authenticated, campaign-scoped polling of minimal authorized projections during live sessions (interval configurable; initial target 3–5 seconds). Add server-sent events (SSE) for invalidation if Phase 0 justifies it; a live notification is a cue to re-fetch authorized data, not a broadcast of internal domain events. Filter subscriptions, invalidations, cursors and payloads by authorized view; do not leak hidden update counts or IDs. If using SSE, recheck permissions or close streams promptly on revocation.

The client fetches the latest authorized revision on reconnect, tab focus or conflict. Use clear pending/saved/error states and require retry/reconciliation after failure. Only transient unsent text may remain in memory; no offline write support, IndexedDB campaign packages or service-worker mutation queue. A refresh/restart can discard unsent text; warn before navigating away from dirty editors. Never claim lossless offline recovery.

## Identity and authorization
Use invite-only individual accounts, server-side session management and secure HttpOnly cookies under HTTPS, CSRF protection for state-changing requests, appropriate SameSite policy, expiry, logout and rotation. Use proven password hashing/auth libraries; bootstrap owner without default credentials, rate-limit authentication and invitation redemption, expire single-use hashed invite tokens, avoid account enumeration. Document recovery and optional MFA/passkeys as later work.

Use scope-aware role/entity/action policy. Require current membership and character assignment on each request; deny by default, protect all nested references. For mutations, validate authority within the same transaction or otherwise synchronize with membership/assignment revocation to prevent a check-then-write race. Never grant world/timeline access merely through campaign membership. Revocation applies on the next request, including asset downloads and writes. Authorization covers job polling/results and all downloads. See [03-domain.md](03-domain.md) for visibility and [10-acceptance.md](10-acceptance.md) for adversarial checks.

## Jobs, operations and reliability

Jobs record owner/scope/type/status, idempotency key, attempts, lease expiry/heartbeat, scheduling/retry limit, cancellation flag, dependencies, safe error, progress and result references. State transitions: queued → running → succeeded/failed/cancelled; retry is bounded with backoff and only for transient failures. Recover abandoned leases after restart. Persist generated results and provenance; approval revalidates current authorization, scope and revisions. Never hold a database transaction while calling an AI provider. External calls can be repeated after crash; bound or reconcile side effects/costs when possible.

Structured logs with correlation/request/job IDs, safe error diagnostics, health/readiness endpoints for operators, AI usage/latency metrics, failed jobs and GM-facing status. No secrets, full prompts, passwords, tokens or private notes in default logs. Set limits/timeouts on uploads, requests, jobs and AI spend.

Schedule PostgreSQL-consistent backups, including private assets, configuration needed for recovery and rules versions; encrypt independent copies, restrict access, test restoration into a clean environment. Provider credentials and encryption keys use a server-side secret mechanism and recovery process, never version control. Phase 0 records deployment, failure and restoration evidence.
