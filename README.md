# Loreforge — project specification

**Status:** revised planning baseline; Phase 0 in progress (see [docs/progress/phase-0.md](docs/progress/phase-0.md)). **Revision:** web multiplayer baseline, 2026-12-06. Documentation and UI language: English. AI accepts Polish and English.

Loreforge is a self-hostable, GM-led campaign management and session-running web application. There is one authoritative server and database, accessed by multiple authenticated web browser clients. The GM prepares and controls the campaign; invited players see and interact only with permitted campaign information. This is not a full virtual tabletop (VTT).

## Start here

Read in order:

1. [Product and scope](docs/01-product.md)
2. [Architecture](docs/02-architecture.md)
3. [Domain, history and data model](docs/03-domain.md)
4. [AI](docs/04-ai.md)
5. [Simulation](docs/05-simulation.md)
6. [Mechanics](docs/06-mechanics.md)
7. [UX](docs/07-ux.md)
8. [Roadmap](docs/08-roadmap.md)
9. [Decision register](docs/09-decisions.md)
10. [Security and acceptance tests](docs/10-acceptance.md)
11. [Agent instructions](AGENTS.md); Claude Code entry point: [CLAUDE.md](CLAUDE.md).

The decision register identifies accepted historical decisions carried forward, decisions superseded by the web-only direction, and proposed defaults requiring validation. Requirements with MUST / MUST NOT language are implementation constraints. Descriptions of post-MVP scope are not authorization to implement it now. Resolve contradictions explicitly in a new architecture decision record (ADR); do not silently select a conflicting interpretation.

## How to use this package

Copy the root agent instruction files and the docs directory into your project. Merge this README and agent instructions with existing repository files rather than overwriting unrelated project setup. The original source documents are superseded by the revised versions; do not keep both versions as active specifications. No application code is included.

Start with Phase 0 in the roadmap. Phase 0 delivers reproducible risk-reduction prototypes and evidence, not the finished product. Then implement small end-to-end vertical slices in the specified order.

## First Claude Code instruction

> Read CLAUDE.md, AGENTS.md, README.md, and docs/01-product.md through docs/10-acceptance.md in order. Inspect the repository and identify existing implementation and constraints. Produce a concise implementation plan for Phase 0 with dependencies, tests, and decisions to validate. Then implement the first unfinished Phase 0 item and its tests; run the checks, document commands and results, and update progress. Preserve the specified server-authoritative multi-user security model. Do not start Phase 1 or post-MVP features until Phase 0 criteria have been met or a concrete blocker/approved alternative is documented. Avoid broad refactors and do not invent missing business rules.

See [review notes](docs/11-review-notes.md) for what changed and which assumptions should be confirmed.

## Development quick start (Phase 0 skeleton)

Prerequisites: Docker with Compose, [uv](https://docs.astral.sh/uv/), Node 22.

```bash
cp infra/.env.example infra/.env     # set POSTGRES_PASSWORD (e.g. python3 -c 'import secrets; print(secrets.token_hex(24))')
docker compose -f infra/compose.yaml up -d --build --wait
# Web:  http://127.0.0.1:5173    API: http://127.0.0.1:8000/api/v1/health  (localhost only, plain HTTP: not for remote players)

scripts/test-api.sh                  # API: ruff, mypy, pytest against a disposable PostgreSQL
(cd apps/web && npm ci && npm test && npm run typecheck)
```

Progress, evidence and decisions: [docs/progress](docs/progress), [docs/adr](docs/adr).
