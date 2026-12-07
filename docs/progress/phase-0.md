# Phase 0 progress (living checklist)

Plan: [phase-0-plan.md](phase-0-plan.md). Status values: not started / in progress / verified / blocked.
"Verified" means the evidence file records the commands and observed results. Acceptance test IDs (10-acceptance.md) are only listed when an actual test exercises part of them.

| ID | Task | Status | Evidence | ADR | Next action |
|---|---|---|---|---|---|
| P0-01 | Compose + web/API/PostgreSQL skeleton, migration, env template, health, HTTPS plan | **verified** (local dev) | [evidence/P0-01.md](evidence/P0-01.md) | [0001](../adr/0001-phase0-toolchain-and-repository-layout.md) accepted for Phase 0; [0002](../adr/0002-deployment-and-https-plan.md) proposed | — |
| P0-02 | Invite/account/session and authorization spike | **verified** (local dev; review fixes applied) | [evidence/P0-02.md](evidence/P0-02.md) | [0003](../adr/0003-authentication-and-sessions.md), [0004](../adr/0004-authorization-policy.md) accepted for Phase 0 | HTTPS cookie and proxy client-IP re-validation in P0-07 |
| P0-03 | Publication + concurrent clients prototype | **verified** (local dev; review fixes applied) | [evidence/P0-03.md](evidence/P0-03.md) | [0005](../adr/0005-publication-strategy.md), [0006](../adr/0006-live-refresh.md) accepted for Phase 0 | Remote latency re-measurement and poll rate limits in P0-07 |
| P0-04 | Transactional operation/revision/history spike | **verified** (local dev; review fixes applied) | [evidence/P0-04.md](evidence/P0-04.md) | [0007](../adr/0007-operations-and-history.md) accepted for Phase 0 | Browser reconnect half of REL-05 in P0-07; operation-row retention later |
| P0-05 | Python mechanics probe | **verified** (local dev; review fixes applied) | [evidence/P0-05.md](evidence/P0-05.md) | [0008](../adr/0008-mechanics-authority.md) accepted for Phase 0 | MEC-03 and active-encounter initiative/turn correction in Phase 3; rolls scoped to sessions in Phase 1 |
| P0-06 | AI structured extraction/retrieval probe | **verified** (local dev, mock provider; review fixes applied) | [evidence/P0-06.md](evidence/P0-06.md) | [0009](../adr/0009-ai-gateway-and-boundary.md) accepted for Phase 0 | Real-provider smoke test after open decision #2; AI UI and accept flow (AI-02/04) in Phase 2; job worker, lease and timeouts in P0-07 |
| P0-07 | Deployment/reconnect/job recovery | not started | — | 0002 to validate | Needs the remote-access decision |
| P0-08 | Backup/restore | not started | — | — | Needs the backup target decision |

## Acceptance-test traceability (partial contributions only)

| Test ID | Implemented test(s) | Covers | Not yet covered |
|---|---|---|---|
| SEC-08 | `test_health_has_request_id_and_no_store`, `test_ready_ok_after_upgrade` | `Cache-Control: no-store` on API responses | Player projections, downloads, notifications |
| SEC-10 | `test_unhandled_error_is_generic_and_has_request_id`, `test_ready_reports_unavailable_database_without_leaking_dsn` | Exception text and DSN redacted from responses and logs | Tokens/passwords/prompts once those exist |
| SEC-07 | `test_validation_error_is_structured_422`, `test_validation_messages_never_echo_input_characters`, `test_fake_actor_and_role_fields_are_rejected`, `test_every_unsafe_route_is_session_checked_or_explicitly_public`, `test_unsafe_request_from_untrusted_origin_is_rejected`, `test_concurrent_login_attempts_cannot_exceed_the_limit` | Unexpected fields rejected; fixed field messages; CSRF token + origin on every unsafe route; atomic rate limits | HTML, uploads |
| SEC-03/04/05 | `test_publication_player.py`, `test_assets.py`, `test_publication_gm.py`; e2e `p0-03-publication.spec.ts` | Published snapshots only; targeted audience; search, relations, assets and ETags scoped; source edits never leak | Shared timeline (Phase 1); history and exports (P0-04, Phase 1) |
| REL-01–04 | `test_operations.py`, `test_lore_history.py`, `test_lore_changesets.py`, `test_operation_retrofit.py`, `test_replay_authorization.py`; e2e `p0-04-operations.spec.ts` | Idempotent keyed mutations with re-authorized replay; 409 on changed payload or stale revision; atomic change sets; append-only lore history with restore | Browser reconnect (REL-05, P0-07); history for the Phase 1 entity registry |
| MEC-01/02 | `test_mechanics_rules.py`, `test_rolls.py`, `test_encounters.py`; e2e `p0-05-mechanics.spec.ts` | Server dice with no reroll on replay; labelled manual reports; deterministic initiative and turns; HP algebra; GM-only, version-checked encounter commands with ordered append-only events | MEC-03 published encounter summary (Phase 3); conditions and resources |
| AI-01/03, SEC-09 | `test_ai_core.py`, `test_ai_jobs.py`, `test_ai_evaluation.py` (12 PL/EN fixtures) | Schema-validated candidates with exact evidence and uncertainty, or abstention or visible failure; server-scoped retrieval; injection inert; secrets only on opt-in; no canon or publication write; play continues without a provider | Real-provider evaluation; AI-02 regeneration and AI-04 accept flow (Phase 2) |
| SEC-01/02 | `test_inaccessible_campaign_is_indistinguishable_from_missing`, `test_player_cannot_use_gm_operations`, `test_revocation_is_effective_on_next_request`, `test_revoked_member_cannot_rejoin_with_an_unused_invitation` | Campaign scope, default deny, revocation | Worlds/timelines (Phase 1) |

## Open decisions (need project owner / GM input)

1. **Remote-access model** for players: private overlay network/LAN with an internal CA, or a public DNS name with ACME. Blocks P0-07 (ADR-0002).
2. **AI provider** for the optional real-provider smoke test in P0-06. The mock provider is used until this is decided.
3. **Backup target and recovery expectations** (RPO/RTO). Blocks the P0-08 schedule; the restore drill itself can proceed locally.
4. **Supported desktop browsers/versions**, for P0-07.
5. **Version control remote:** a local git repository was initialized on 2026-12-06 for per-slice commits. No remote is configured and nothing is pushed.

## Log

- 2026-12-07: P0-06 implemented (T1–T4) and verified with a mock provider: 437 API, 48 web, 4 e2e. Model output is untrusted: strict schema, exact evidence checked by the server, references only to retrieved context; GM-only jobs with no canon writes; 503 without a provider (ADR-0009). Independent review: 0 critical, 3 important (a job stranded after a post-call failure, weak evidence rules and self-fulfilling metrics, an unbounded context budget) and 8 minor or nit findings, all fixed test-first or documented. Baseline: 12/12 outcomes, 7/7 evidence linkage, 1 known-undetectable unsupported candidate (GM-private), 0 writes.
- 2026-12-07: P0-05 implemented (T1–T5) and verified: 356 API, 48 web, 4 e2e. Python decides every die, HP change and turn; a replay never rerolls; every encounter command writes one ordered, append-only mechanical event (ADR-0008). Independent review: 0 critical, 2 important (event order, roll attribution) and 11 minor or nit findings, all fixed test-first or documented. P0-06 plan written (mock provider).
- 2026-12-07: P0-04 implemented (T1–T5) and verified: 248 API, 40 web, 3 e2e. Every campaign mutation takes an `Operation-Id`; replays re-project current state under current authorization; lore history is append-only, with restore as compensation (ADR-0007). Independent review: 0 critical, 1 important (a test gap) and 8 minor or nit findings, all fixed test-first or documented. P0-05 plan written.
- 2026-12-07: P0-03 implemented (T1–T6) and verified: 177 API, 32 web, 2 e2e. Publish→visible median 2.8 s with 3 s polling, so SSE is not built (ADR-0006). Independent review: 0 critical, 3 important and 4 minor findings, all fixed test-first or documented. P0-04 plan written.
- 2026-12-07: P0-02 security review: 6 findings fixed test-first (revoked-member rejoin, invitation list/revoke, atomic and lockout-resistant login throttle, read-only session lookup, `__Host-` cookie, audit target). P0-03 plan written; T1 schema committed.
- 2026-12-06: P0-02 implemented and verified (99 API, 17 web, 1 e2e).
- 2026-12-06: P0-01 independently reviewed; 8 findings fixed or accepted (see evidence). Local git initialized. P0-02 plan written ([p0-02-plan.md](p0-02-plan.md)).
- 2026-12-06: Repository inspected (spec-only, no code, no git). Phase 0 plan written. P0-01 implemented test-first and verified locally; ADR-0001 and ADR-0002 (proposed) recorded.
