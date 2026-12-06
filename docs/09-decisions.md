# 09 — Decision register

The supplied baseline stated that 142 earlier decisions had been accepted, but contained only the IDs/text below rather than a full verbatim record. Do not invent missing decisions or assume an omitted ID was rejected. The following preserves the recorded meaning except where the new web-only multi-client direction supersedes it.

## Carried-forward historical decisions

| ID | Decision | Status in this baseline |
|---|---|---|
| DEC-049 | Progressive AI transparency | Retained |
| DEC-057 | Collective factions with lightweight resources | Retained, post-MVP |
| DEC-060 | Hybrid event-driven simulation | Retained, post-MVP |
| DEC-074 | References, instances, forks, snapshots and promotion | Retained direction; advanced policies deferred |
| DEC-131 | Complete prepare–play–debrief MVP | Retained, online multi-client acceptance |
| DEC-132 | Incremental usable releases | Retained |
| DEC-133 | Phase 0 feasibility prototypes | Retained, browser/security-first probes |
| DEC-134 | Shared declarative definitions and dual runtimes | Amended: shared schemas/fixtures, one authoritative Python runtime; no TS offline runtime |
| DEC-135 | Provider gateway with one initial adapter | Retained (image capability optional/configured separately) |
| DEC-136 | Image generation, grid calibration, tokens, annotations | Retained, GM tools and reviewed player derivative |
| DEC-137 | Essential D&D tracking and GM overrides | Retained |
| DEC-138 | Simulation foundations early; active simulation after MVP | Retained |
| DEC-139 | Specification-driven vertical slices and acceptance tests | Retained |
| DEC-140 | Modular version-controlled documentation | Retained |
| DEC-141 | Synthetic tests then real campaign pilot | Retained |
| DEC-142 | Milestone planning refined after validation | Retained |

## New direction and implementation defaults

WEB IDs are newly introduced identifiers, deliberately distinct from the original 142. "User direction" was explicitly requested; "baseline default" is a recommended planning decision to adopt unless the GM changes it. ADRs must record validation of the technical choices, including alternatives and consequences.

| ID | Decision | Status |
|---|---|---|
| WEB-001 | One server and many authenticated web clients, with GM and restricted players; no tablet-specific frontend | User direction — supersedes one-account/tablet-first scope |
| WEB-002 | Desktop web, online-only MVP, no native apps/ink/offline queues or offline packages; reconnect from server | Baseline default inferred from WEB-001; separate offline requirement can be revisited |
| WEB-003 | One GM workspace owner initially; invite-only individual accounts, campaign memberships, character assignments; delegated GMs deferred | Baseline default |
| WEB-004 | Server-authoritative Python and PostgreSQL; browser never trusted; retain React/TS/Vite, FastAPI, Compose baseline | Baseline default; exact versions/auth choices validated in Phase 0 |
| WEB-005 | Default-deny role/scope/action policies, explicit publication snapshots and safe live/own-PC projections, hidden data never sent to player clients | Baseline default |
| WEB-006 | Players view own allowed PC data, shared session material, roll/report and submit notes/PC requests; no direct canonical writes; GM decides | Baseline default; exact player interaction scope can be revised |
| WEB-007 | Revision-checked transactions, durable idempotency, append-only audit and compensation; no multi-device offline sync | Baseline default; extends historical reliability |
| WEB-008 | Authenticated scoped polling first; SSE invalidation optional after measured need; no mandatory WebSocket stack | Baseline default; validate latency/revocation |
| WEB-009 | AI GM-only, no autonomous canon/publication; fixed GM approval; optional capabilities do not block play | Baseline default |
| WEB-010 | Keep modular monolith, separate durable job worker, private local assets initially; avoid distributed infrastructure until need evidenced | Baseline default |
| WEB-011 | Default private deployment/setup, individually authenticated HTTPS access; verify remote access before real player invitation | Baseline default; public hosting/network specifics unselected |
| WEB-012 | Synthetic permission/adversarial tests, full prepare/play/debrief gate, backup restore before pilot | Baseline default |

## ADR process
Store ADRs in docs/adr/NNNN-short-title.md. Include date/status, context, requirement/decision IDs, options considered, chosen decision, consequences, validation commands/results, and any superseded decision. Do not convert an unverified assumption into a claimed accepted decision. Only the explicit user or authorized project owner may approve material scope changes. Routine reversible technical defaults can be chosen and documented during implementation.
