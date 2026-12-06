# 08 — Roadmap and implementation order

The MVP is the complete prepare–play–debrief workflow, not the entire feature list. Build usable vertical slices with migrations, authorization, domain validation, API/UI, audit, tests and documented evidence. Start with a synthetic campaign; pilot real data only after security and recovery gates. Do not use the historical 400–740 hour estimate as a commitment: re-estimate after Phase 0 based on measured complexity.

## Milestones

| Milestone | Work | Exit gate |
|---|---|---|
| Phase 0 / 0.0: risk reduction | Deployment, DB, auth/roles, publication, concurrency, history, AI and rule feasibility, recovery | Reproducible Phase 0 checks and ADRs or documented approved alternatives |
| Phase 1 / 0.1: campaign foundation | Accounts, campaigns/membership, entities/relations, history, safe publication/assets/search | GM and two players use one synthetic campaign with no cross-role/campaign disclosure; backup restore |
| Phase 2 / 0.2: preparation | GM notes/scenes, provider adapter, retrieval, generation/review, maps/portraits or manual assets | Prepare session; approved drafts/canon and explicitly published player handouts kept separate |
| Phase 3 / 0.3: live play and debrief (MVP) | Live online session, notebook, rolls, combat, player submissions, authorized state refresh, evidence-linked debrief | Full product release scenario plus MVP-01 and tests in 10-acceptance.md |
| Phase 4 / 0.5: controlled simulation | Actors, clocks, event-driven consequences, richer AI, advanced mechanics/maps in prioritized increments | Controlled world evolution and regression/security tests |
| Phase 5 / 1.0: platform maturity | Advanced reuse, extensibility, interoperability, reliability and polish | Stable integrated platform with validated migration/recovery |

No active simulation, full rules engine, native/tablet support, offline data package/sync, or full VTT in Phases 0–3.

## Phase 0 — first backlog (do in order unless dependencies justify otherwise)

Each P0 item can be a small throwaway prototype or a clearly identified reusable vertical slice. Record environment, commands, observed results, limitations, and ADR in docs/progress and docs/adr. No need to scaffold every future package. If a probe fails, diagnose and test a simpler safe alternative without removing security requirements.

| ID | Task | Evidence / exit criterion |
|---|---|---|
| P0-01 | Inspect repo; minimal Compose + frontend/API/PostgreSQL skeleton; migration, env template, health check, HTTPS plan | Clean local startup, health and migration from empty DB, browser reaches API, no secrets committed |
| P0-02 | Invite/account/session and authorization spike | Two player accounts, two campaigns, GM. Valid invite works once; unauthorized campaign/object request fails; revoked membership fails next request; cookie/CSRF checks; no player data leaked |
| P0-03 | Publication + concurrent clients prototype | GM private entity and published snapshot; two player browsers see only authorized view; field/asset/search/relationship/error tests; scoped refresh/polling (evaluate SSE only if justified) |
| P0-04 | Transactional operation/revision and history spike | Duplicate op replays once, changed payload fails, two stale writers conflict, atomic rollback on partial failure, restore/reconstruct prior revision and compensate with audit |
| P0-05 | Python mechanics probe | Deterministic fixtures for dice, HP and initiative; replay does not reroll; direct player mutation denied; generated TS contract matches server |
| P0-06 | AI structured extraction/retrieval probe | Synthetic Polish/English fixtures, validated schemas, evidence and uncertainty, injected instructions ineffective, unavailable provider doesn't block play; mock test and optional budgeted real-provider smoke test |
| P0-07 | Deployment/reconnect/job recovery | Two desktop browser profiles or devices access HTTPS; LB/proxy settings verified as applicable; disconnect/restart reloads committed state, worker lease recovered, logs do not reveal secrets |
| P0-08 | Backup/restore | Restore DB, private assets and needed configuration to clean test environment; compare references and authorized views; record procedure, actual recovery time and limitations |

Freeze validated ADRs for auth, server deployment, publication strategy, operation/history contract, browser support, database/asset backups, AI adapter and licensed mechanics subset before scheduling Phase 1. If provider choice or remote hosting needs GM input, use mock/local-only safely for the probe and record the missing decision explicitly.

## Phase 1 — recommended first implementation slices
1. Production-shaped bootstrap owner and account lifecycle; campaign invitation, membership, assignment; authorization matrix and tests.
2. CRUD for workspace/world/timeline/campaign; core entity types and validated properties; history/revision operation contract.
3. Explicit publication + player routes, safe per-audience projections and protected assets; authorized search/relations.
4. Campaign session CRUD and lifecycle, basic GM text notes, server save/reconnect, backup/restore runbook.

## Phase 2 — preparation slices
5. Durable jobs/schema versions, mock adapter then configured text provider; scoped retrieval.
6. Structured entity/scene generation, draft alternatives and selective regeneration, review/approval and provenance.
7. Asset upload/generation capability and simple map grid/token/annotation; sanitized handout publication.

## Phase 3 — play/debrief slices
8. Multi-client active session and authorized state refresh, own sheet and player submissions, roll/report and resolution.
9. GM encounter and essential mechanics, versioned events and overrides.
10. Debrief extraction from preserved inputs, entity resolution, Change Set review, atomic commit/compensation.
11. Next-session preparation with updated canon, authorization/recovery/security hardening, pilot and UX refinements.

## Project management
Use a living checklist in docs/progress with requirements/test IDs, status (not started/in progress/verified/blocked), evidence, dependencies and next action. An issue may be split further without expanding its scope. Track costs/estimates only after prototypes. When a milestone fails an exit gate, do not mark it complete or advance to later capabilities; fix or document the genuinely blocked item and obtain approval for a material compromise.
