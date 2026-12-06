# Phase 0 progress (living checklist)

Plan: [phase-0-plan.md](phase-0-plan.md). Status values: not started / in progress / verified / blocked.
"Verified" means the evidence file records the commands and observed results. Acceptance test IDs (10-acceptance.md) are only listed when an actual test exercises part of them.

| ID | Task | Status | Evidence | ADR | Next action |
|---|---|---|---|---|---|
| P0-01 | Compose + web/API/PostgreSQL skeleton, migration, env template, health, HTTPS plan | **verified** (local dev) | [evidence/P0-01.md](evidence/P0-01.md) | [0001](../adr/0001-phase0-toolchain-and-repository-layout.md) accepted for Phase 0; [0002](../adr/0002-deployment-and-https-plan.md) proposed | — |
| P0-02 | Invite/account/session and authorization spike | not started | — | 0003, 0004 (to write) | Write the detailed plan: account/session/invite tables, password hashing library choice, CSRF approach, policy module, synthetic fixture (GM, Alice, Bob, Carol, outsider; campaigns A/B), OpenAPI→TS generation |
| P0-03 | Publication + concurrent clients prototype | not started | — | — | Depends on P0-02 |
| P0-04 | Transactional operation/revision/history spike | not started | — | — | Depends on P0-02 |
| P0-05 | Python mechanics probe | not started | — | — | Depends on P0-04 |
| P0-06 | AI structured extraction/retrieval probe | not started | — | — | Depends on P0-04; mock provider first |
| P0-07 | Deployment/reconnect/job recovery | not started | — | 0002 to validate | Needs the remote-access decision |
| P0-08 | Backup/restore | not started | — | — | Needs the backup target decision |

## Acceptance-test traceability (partial contributions only)

| Test ID | Implemented test(s) | Covers | Not yet covered |
|---|---|---|---|
| SEC-08 | `test_health_has_request_id_and_no_store`, `test_ready_ok_after_upgrade` | `Cache-Control: no-store` on API responses | Player projections, downloads, notifications |
| SEC-10 | `test_unhandled_error_is_generic_and_has_request_id`, `test_ready_reports_unavailable_database_without_leaking_dsn` | Exception text and DSN redacted from responses and logs | Tokens/passwords/prompts once those exist |
| SEC-07 | `test_validation_error_is_structured_422`, `test_validation_messages_never_echo_input_characters` | Unexpected fields rejected; fixed field messages (no input echo) | CSRF, origins, HTML, uploads, rate limits |

## Open decisions (need project owner / GM input)

1. **Remote-access model** for players: private overlay network/LAN with an internal CA, or a public DNS name with ACME. Blocks P0-07 (ADR-0002).
2. **AI provider** for the optional real-provider smoke test in P0-06. The mock provider is used until this is decided.
3. **Backup target and recovery expectations** (RPO/RTO). Blocks the P0-08 schedule; the restore drill itself can proceed locally.
4. **Supported desktop browsers/versions**, for P0-07.
5. **Version control remote:** a local git repository was initialized on 2026-12-06 for per-slice commits. No remote is configured and nothing is pushed.

## Log

- 2026-12-06: P0-01 independently reviewed; 8 findings fixed or accepted (see evidence). Local git initialized. P0-02 plan written ([p0-02-plan.md](p0-02-plan.md)).
- 2026-12-06: Repository inspected (spec-only, no code, no git). Phase 0 plan written. P0-01 implemented test-first and verified locally; ADR-0001 and ADR-0002 (proposed) recorded.
