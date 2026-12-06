# Phase 0 (0.0 risk reduction) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Produce reproducible evidence and ADRs for each Phase 0 risk (P0-01…P0-08) so that Phase 1 can be scheduled on validated foundations.

**Architecture:** Modular monolith: one FastAPI API (`apps/api`), one React/TS/Vite browser app (`apps/web`), PostgreSQL as the only authority, and later a worker process sharing the same domain code. Docker Compose (`infra/`) for local/self-hosted runs. Probes are reusable vertical slices where cheap, throwaway prototypes otherwise. Each one is recorded in `docs/progress` and `docs/adr`.

**Tech Stack:** Python 3.14, FastAPI, SQLAlchemy 2 + psycopg 3, Alembic, pydantic-settings, pytest, ruff, mypy; Node 22, React, TypeScript, Vite, Vitest + Testing Library; PostgreSQL 18; Docker Compose. Exact versions are pinned in lockfiles and listed in ADR-0001.

**Spec:** [README.md](../../README.md), [docs/01–10](../), especially [08-roadmap.md](../08-roadmap.md) (P0 backlog) and [10-acceptance.md](../10-acceptance.md).

## Global Constraints

- Desktop web only; no native/mobile/offline/service-worker write queue (AGENTS.md).
- PostgreSQL is authoritative. All mutations, role checks and rule validation run on the server. No DB/AI credentials in client bundles.
- Default deny. Use 401 when authentication is missing, 403 when an action is denied on a resource the caller may know exists, and an indistinguishable 404 when revealing existence is risky. Errors are structured, with error codes and request IDs (02-architecture).
- Versioned API under `/api/v1`. Identity comes from the server session, never from a client-supplied actor ID.
- No secrets, passwords, tokens, DSNs or private notes in logs, errors or committed files. Development and production configuration stay separate. No default credentials.
- PostgreSQL, worker endpoints and dev servers are never exposed publicly. Compose binds host ports to `127.0.0.1` only.
- Mutations: operation IDs, expected revisions, atomic transactions, append-only audit (from P0-04 on).
- Do not scaffold future packages before they are needed. Do not implement Phase 1+ features.
- Synthetic data only in fixtures.

## Review Focus

1. **Database down or slow at request time.** `/ready` must return 503 quickly (bounded connect timeout) and must not echo the driver error or DSN. Pinned by `test_ready_reports_unavailable_database_without_leaking_dsn`.
2. **Schema behind code (migration not yet applied).** `/ready` must report `migrations: pending`, not `ready`. Pinned by `test_ready_reports_pending_migrations_on_empty_database`.
3. **Unhandled exception containing sensitive text.** The response body must carry only `internal_error` plus the request ID, never the exception message. Pinned by `test_unhandled_error_is_generic_and_has_request_id`.
4. **Missing/empty configuration (no DB URL).** The app must refuse to start with a clear error that does not invent a default credential. Pinned by `test_settings_require_database_url`.
5. **Browser cannot reach the API.** The UI must say the server is unreachable, not show a stale "online" state. Pinned by the web test `shows unreachable when fetch rejects`.

---

## Phase 0 backlog overview (dependency order)

| ID | Objective | Depends on | Key evidence (from 08-roadmap) | ADR(s) |
|---|---|---|---|---|
| P0-01 | Compose + web/API/PostgreSQL skeleton, migration, env template, health/readiness, HTTPS plan | — | Clean startup, migration from empty DB, browser reaches API, no secrets committed | 0001 toolchain/layout, 0002 deployment & HTTPS plan (proposed) |
| P0-02 | Invite/account/session + authorization spike | P0-01 | GM + 2 players + 2 campaigns; invite single-use/expiry; cross-campaign/object denial; revocation on next request; cookie/CSRF; no leakage; OpenAPI→TS generation introduced | 0003 auth & sessions, 0004 authorization policy |
| P0-03 | Publication + concurrent clients | P0-02 | Private entity vs published snapshot; 2 player browsers see only authorized view; field/asset/search/relationship/error tests; scoped polling; SSE only if justified | 0005 publication strategy, 0006 live refresh |
| P0-04 | Operation/revision/history spike | P0-02 | Idempotent replay, changed-payload rejection, stale-writer conflict, atomic rollback, prior-revision reconstruction, compensation with audit | 0007 operation & history contract |
| P0-05 | Python mechanics probe | P0-04 | Dice/HP/initiative fixtures, replay never rerolls, player mutation denied, generated TS contract matches server | 0008 mechanics subset & licensing |
| P0-06 | AI structured extraction/retrieval probe | P0-04 | PL/EN synthetic fixtures, schema validation, evidence/uncertainty, prompt injection ineffective, provider outage doesn't block play; mock + optional budgeted smoke test | 0009 AI adapter |
| P0-07 | Deployment/reconnect/job recovery | P0-01, P0-03, P0-04 | HTTPS from two browser profiles, proxy settings, restart reload, worker lease recovery, logs redacted | 0002 finalized, 0010 worker/jobs, 0011 browser support |
| P0-08 | Backup/restore | P0-03 (assets) | DB + private assets + config restored into a clean environment; authorized views compared; timing recorded | 0012 backups |

Plans for P0-02…P0-08 are written in detail when each starts, using what the earlier probes found (08-roadmap: "If a probe fails, diagnose and test a simpler safe alternative"). Decisions that need GM input are listed in `docs/progress/phase-0.md` under *Open decisions*: remote-access model, AI provider, backup target, supported browser versions.

---

## P0-01 detailed tasks

**Status: verified 2026-12-06.** Evidence: [evidence/P0-01.md](evidence/P0-01.md). Commits were skipped: the directory is not a git repository (see Open decisions in [phase-0.md](phase-0.md)).

### File structure

```text
.gitignore                         # ignores .env, venvs, node_modules, build output
apps/api/
  pyproject.toml, uv.lock, alembic.ini, Dockerfile, .dockerignore
  src/loreforge_api/
    config.py        # Settings (env-driven, no defaults for secrets)
    db.py            # engine factory
    migrations_runtime.py  # alembic Config builder + migration status check
    errors.py        # request-ID middleware, structured error handlers
    health.py        # /api/v1/health, /api/v1/ready router
    main.py          # create_app(settings) factory + module-level app for uvicorn
    migrations/      # alembic env.py, script.py.mako, versions/0001_baseline.py
  tests/
    conftest.py      # disposable per-test database fixture (real PostgreSQL)
    test_config.py, test_health.py, test_errors.py, test_migrations.py
apps/web/
  package.json, package-lock.json, tsconfig*.json, vite.config.ts, index.html, Dockerfile
  src/main.tsx, src/App.tsx, src/api/health.ts, src/components/ServerStatus.tsx
  src/components/ServerStatus.test.tsx
infra/
  .env.example       # env template; copy to infra/.env (git-ignored); empty password is refused
  compose.yaml       # db, migrate (one-shot), api, web — host ports bound to 127.0.0.1
  compose.test.yaml  # disposable tmpfs PostgreSQL for integration tests
scripts/test-api.sh  # start test DB, run pytest + ruff + mypy
docs/adr/0001-*.md, docs/adr/0002-*.md, docs/progress/phase-0.md, docs/progress/evidence/P0-01.md
```

### Task 1: API configuration, error envelope and liveness

**Interfaces — Produces:**
- `Settings` (pydantic-settings, prefix `LOREFORGE_`): `database_url: SecretStr` (required), `environment: Literal["development","test","production"] = "development"`, `db_connect_timeout_seconds: int = 3` (range 1–30).
- `create_app(settings: Settings | None = None) -> FastAPI`
- Error body: `{"error": {"code": str, "message": str, "request_id": str}}`. Every `/api` response has the headers `X-Request-ID` and `Cache-Control: no-store`.
- `GET /api/v1/health` → 200 `{"status": "ok"}` (no DB access).

- [x] Step 1: Tests: `test_settings_require_database_url` (constructing without env raises `ValidationError`), `test_settings_repr_hides_database_url`, `test_health_ok`, `test_health_has_request_id_and_no_store`, `test_unknown_route_returns_structured_404`, `test_validation_error_is_structured_422`, `test_unhandled_error_is_generic_and_has_request_id` (route raises `RuntimeError("secret-token-xyz")`; body must not contain it; logs must not contain it).
- [x] Step 2: Run `uv run pytest tests/test_config.py tests/test_health.py tests/test_errors.py`. Expect an import failure.
- [x] Step 3: Implement `config.py`, `errors.py` (pure ASGI request-ID middleware plus handlers for `StarletteHTTPException`, `RequestValidationError` and `Exception`; the 500 handler logs only the error type and request ID), `health.py` and `main.py`. OpenAPI and docs are served at `/api/v1/openapi.json` and `/api/v1/docs` except in production.
- [x] Step 4: Re-run the tests. Expect PASS.

### Task 2: Migrations and readiness against real PostgreSQL

**Interfaces — Consumes:** `Settings`, `create_app`. **Produces:**
- `make_engine(settings: Settings) -> Engine` (with `pool_pre_ping`, and `connect_timeout` taken from settings)
- `alembic_config(database_url: str) -> alembic.config.Config`
- `migration_status(engine: Engine) -> Literal["current", "pending", "unknown_revision"]` (`unknown_revision`: DB stamped by a revision this code does not know, e.g. a newer backup; added during implementation, pinned by `test_unknown_database_revision_is_reported`)
- `GET /api/v1/ready` → 200 `{"status":"ready","checks":{"database":"ok","migrations":"current"}}`, or 503 `{"status":"not_ready","checks":{...}}` with `database: "unavailable"` or `migrations: "pending"`. Never includes an error text or DSN.
- Migration `0001_baseline`: creates no domain tables (none are approved yet). It establishes the versioned migration chain that P0-02 extends.

- [x] Step 1: Tests (in conftest, a fixture creates and drops a uniquely named database through `LOREFORGE_TEST_ADMIN_DATABASE_URL`; if the variable is missing the run fails loudly instead of skipping): `test_upgrade_from_empty_database_reaches_head`, `test_downgrade_to_base_and_upgrade_again`, `test_ready_reports_pending_migrations_on_empty_database`, `test_ready_ok_after_upgrade`, `test_ready_reports_unavailable_database_without_leaking_dsn` (unreachable host and port with a password; neither the password, host nor driver text appears in the body).
- [x] Step 2: Run `scripts/test-api.sh`. Expect the new tests to FAIL.
- [x] Step 3: Implement `db.py`, `migrations_runtime.py`, the migrations package and alembic.ini, and the readiness endpoint (engine held in `app.state`, built lazily).
- [x] Step 4: Run `scripts/test-api.sh`. Expect all tests, ruff and mypy to PASS.

### Task 3: Web skeleton that reaches the API

**Interfaces — Consumes:** `/api/v1/health`, `/api/v1/ready`. **Produces:** `fetchServerStatus(): Promise<ServerStatus>`, where `ServerStatus = {api: "online"|"unreachable", database: "ready"|"not_ready"|"unknown"}`.

- [x] Step 1: Vitest tests: `shows checking state first`, `shows online and ready`, `shows database not ready on 503`, `shows unreachable when fetch rejects`.
- [x] Step 2: Run `npm test`. Expect FAIL.
- [x] Step 3: Implement the API client, the `ServerStatus` component and `App`. The Vite dev proxy forwards `/api` to `LOREFORGE_API_PROXY_TARGET` (default `http://localhost:8000`). The browser uses same-origin relative URLs, and the client bundle contains no configuration secrets.
- [x] Step 4: Run `npm test`, `npm run typecheck` and `npm run build`. Expect PASS.

### Task 4: Compose stack, env template, docs and evidence

- [x] Step 1: Write `infra/compose.yaml` with these services. `db` (postgres:18, named volume, healthcheck, **no host port**). `migrate` (API image, runs `alembic upgrade head`, depends on a healthy db). `api` (uvicorn, depends on `migrate` completing successfully, port `127.0.0.1:8000`). `web` (Vite dev server, port `127.0.0.1:5173`, proxies to `http://api:8000`). Write `infra/.env.example` with placeholders and no usable password (compose fails on an empty one), and `.gitignore`. Host ports are configurable via `LOREFORGE_API_HOST_PORT` / `LOREFORGE_WEB_HOST_PORT`.
- [x] Step 2: Clean-start drill: `docker compose -f infra/compose.yaml down -v && … up -d --build --wait`, then `curl` `/api/v1/health` and `/api/v1/ready` both directly and through the web proxy on `:5173`. Expect `ok` and `ready`.
- [x] Step 3: Secret scan: `grep` the working tree (excluding git-ignored paths) for the real `.env` password. Expect no hits.
- [x] Step 4: Write ADR-0001 (toolchain/layout, accepted for Phase 0), ADR-0002 (deployment and HTTPS plan, **proposed** until P0-07 validates it), the progress checklist and the P0-01 evidence, including the actual commands and outputs.

**Not in P0-01 (deliberately):** auth, domain tables, OpenAPI→TS generation (introduced in P0-02 with the first real contract), worker, HTTPS proxy deployment (P0-07), backups (P0-08), ESLint/Prettier (added when the UI grows).
