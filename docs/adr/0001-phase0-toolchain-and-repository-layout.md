# ADR-0001: Phase 0 toolchain and repository layout

- **Date:** 2026-12-06
- **Status:** Accepted for Phase 0 (provisional). It will be re-confirmed or amended, then frozen, at the Phase 0 exit gate.
- **Requirements / decisions:** WEB-004, WEB-010, DEC-133, DEC-140; roadmap P0-01; 02-architecture "Deployment and technology baseline"

## Context

The repository contained only specifications. P0-01 needs a minimal, reproducible skeleton: a browser app, an API, PostgreSQL, migrations, an env template and health checks. The specification fixes the stack (React/TS/Vite, Python/FastAPI modular monolith, PostgreSQL, Docker Compose). It leaves exact libraries and versions as ADR choices, to be made after testing.

## Decision

| Concern | Choice | Pinned version (lockfile) |
|---|---|---|
| Python runtime | CPython 3.14 (local and `python:3.14-slim` image) | 3.14.4 local |
| Python packaging | uv with a committed `uv.lock`; `--frozen` in Docker | uv 0.13.8 |
| API framework | FastAPI on Starlette, served by uvicorn (factory mode) | fastapi 0.165.2, starlette 1.10.0, uvicorn 0.55.0 |
| Config | pydantic-settings, `LOREFORGE_` env prefix, no default credentials | pydantic 2.14.4, pydantic-settings 2.16.4 |
| DB access | SQLAlchemy 2 Core/ORM, **synchronous** engine, psycopg 3 driver | sqlalchemy 2.1.10, psycopg 3.3.9 |
| Migrations | Alembic, packaged inside `loreforge_api/migrations`, run by a one-shot `migrate` service | alembic 1.20.1 |
| Database | PostgreSQL 18 (`postgres:18` image; pgvector image swap deferred until semantic retrieval is needed) | 18.7 |
| Python quality | pytest, ruff (lint + format), mypy `--strict` | pytest 9.2.0, ruff 0.17.6, mypy 2.4.1, httpx2 2.18.0 |
| Web | React + TypeScript + Vite; Vitest + Testing Library (jsdom) | react 19.3.1, typescript 7.0.2, vite 8.4.1, vitest 5.1.2 |
| Node | Node 22 LTS (`node:22-slim`) | 22.22.1 local |
| Orchestration | Docker Compose (`infra/compose.yaml`; test DB in `infra/compose.test.yaml`) | Compose 2.40.3 |

**Layout.** `apps/api` (the FastAPI package `loreforge_api`, with its migrations and tests), `apps/web`, `infra/`, `scripts/`, `docs/adr`, `docs/progress`. `packages/python` (shared domain) is **not** created yet. Domain code lives in `apps/api/src/loreforge_api`, grouped by module, and moves into a shared package when the worker needs it (P0-07). This follows 02-architecture: "do not create empty packages or services until needed".

**Cross-cutting conventions established in P0-01:**
- The API is versioned under `/api/v1`. OpenAPI and docs are exposed only when `environment != production`.
- Every HTTP response gets a server-generated `X-Request-ID` (client-supplied values are ignored) and `Cache-Control: no-store`.
- Every error uses the same envelope, `{"error": {"code", "message", "request_id", "fields"?}}`. It never echoes exception text. Field errors carry `loc` and `type` plus a fixed server-authored message, never the library message, which can quote input.
- Unhandled exceptions are contained in our middleware. Only the error type, request ID and code location are logged, never the exception message, so secrets in exception text don't reach default logs (SEC-10 groundwork).
- `/api/v1/health` is liveness and makes no DB call. `/api/v1/ready` checks DB reachability and migration status (`current`, `pending` or `unknown_revision`) with a bounded connect timeout, and returns no driver detail.
- The browser calls the API same-origin through relative `/api` URLs, with no secrets or server configuration in the bundle. In development Vite proxies `/api`.
- Integration tests run against a real, disposable PostgreSQL (tmpfs, random per-run password). Each test creates and drops its own database, so "migration from empty DB" is exercised on every run.

## Options considered

- **Sync vs async DB access.** Async SQLAlchemy/asyncpg suits high-concurrency I/O. Sync SQLAlchemy in FastAPI's threadpool is simpler to reason about for row locks, revision checks and transactions (P0-04), and the expected load is a few concurrent browser sessions per campaign. *Chosen: sync.* Revisit if P0-03/P0-07 measurements show threadpool saturation.
- **uv vs Poetry/pip-tools.** uv is installed locally, is fast and produces a cross-platform lockfile. Poetry adds a separate resolver/tool. *Chosen: uv.*
- **Migrations run by the API on startup vs a one-shot service.** Running them on startup couples API restarts to schema changes and races with multiple replicas. The spec requires "backup before production migration". *Chosen: an explicit `migrate` step.* The API reports `migrations: pending` until it has run.
- **PostgreSQL 17 vs 18.** 18 is the current stable major and passes all checks. Nothing in Phase 0 depends on a specific version.
- **Jest vs Vitest.** Vitest shares Vite's config and transform pipeline. *Chosen: Vitest.*

## Consequences

- The latest major versions (TypeScript 7, Vite 8, Starlette 1.x, SQLAlchemy 2.1) are pinned by lockfiles. Version upgrades are deliberate.
- OpenAPI→TypeScript generation is not yet in place. The only hand-written client type is `ServerStatus`. Generation is introduced in P0-02 with the first real contract, and P0-05 verifies that the generated contract matches the server.
- ESLint/Prettier aren't configured yet. `tsc --strict` and Vitest are the current web gates.
- Host ports are configurable (`LOREFORGE_API_HOST_PORT`, `LOREFORGE_WEB_HOST_PORT`) because the defaults (8000/5173) often collide with other local services.

## Validation

See [docs/progress/evidence/P0-01.md](../progress/evidence/P0-01.md) for the commands and observed results: 19 API tests, 5 web tests, ruff, mypy strict, tsc and build all green; a clean Compose start from an empty volume; and headless Chrome rendering API status through the same-origin proxy.
