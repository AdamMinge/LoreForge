# P0-04: Transactional operation, revision and history spike (implementation plan)

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Prove the mutation contract every later write will use:
- a durable operation ID (idempotency) with authorized replay
- changed-payload rejection
- expected-revision conflicts
- atomic multi-operation commit with rollback
- immutable revision history with as-of reconstruction
- restore by a new compensating operation, with audit

**Architecture:** A new `operations` module provides one reusable unit of work, `run_operation(db, actor, scope, operation_id, digest, apply)`. It records the operation row in the **same transaction** as the mutation. A unique key `(actor, scope, operation_id)` makes concurrent duplicates collide in the database. Replays re-load the target and **re-project it under current authorization**, never from a stored response. Lore entries (the P0-03 spike source) gain an append-only `lore_entry_revision` table written in the same transaction as each change. A minimal change-set endpoint commits several entry updates atomically.

**Spec:**
- 02-architecture "API conventions" (operation ID, digest, replay, reauthorization, 409 without secrets)
- 03-domain "History and Change Sets"
- 09-decisions WEB-007
- 10-acceptance REL-01, REL-02, REL-03, REL-04 (REL-05 partly; the browser reconnect part belongs to P0-07)
- roadmap P0-04

## Decisions (reversible defaults, recorded in ADR-0007)

| Topic | Default |
|---|---|
| Transport | `Operation-Id: <UUID>` request header on every state-changing **campaign** route. A missing or invalid value returns 422 `operation_id_required`. Login, logout and invitation redemption keep their own single-use semantics and are exempt (documented). |
| Key scope | Unique `(actor_account_id, scope, operation_id)`, where `scope` is `campaign:<id>` or `account:<id>` (campaign creation; corrected after review). Another actor reusing the same UUID is a different key. |
| Digest | SHA-256 over canonical JSON `{method, route template, path params, query, body}`. For raw uploads it covers the SHA-256 of the body bytes. The same key with a different digest returns 409 `operation_id_reused` with a fixed message. |
| Stored outcome | Operation row: `status` (`committed`), `result_type`, `result_id`, `http_status`, `created_at`. **No response body is stored.** |
| Replay | Same key and same digest: re-run authorization for the current actor and scope (a revoked actor gets the normal 404 or 403), then re-load the target and render the current authorized DTO with the original status code and the header `Operation-Replayed: true`. Exactly one effect: no new audit row and no revision bump. |
| Concurrency | The operation row is inserted first in the transaction (`INSERT … ON CONFLICT DO NOTHING RETURNING`). If the key already exists, the request reads it and replays; a concurrent in-flight twin blocks on the unique index until the first commits and then replays. Failed requests roll back the operation row too, so a retry after a failure re-executes. |
| Revisions | Every lore entry change writes `lore_entry_revision(entry_id, revision, title, summary, body, gm_secret, operation_id, actor, recorded_at, kind)`, where `kind` is `create`, `update` or `restore`. The table is append-only: a trigger blocks UPDATE, DELETE and TRUNCATE, like `audit_event`. |
| As-of read | `GET …/lore/{id}/revisions` (list, GM) and `GET …/lore/{id}/revisions/{n}` (full prior content, GM). Players get the usual 403/404. |
| Restore / compensation | `POST …/lore/{id}/restore` takes `{expected_revision, to_revision}` and creates a **new** revision equal to revision *n* (`kind=restore`). Earlier revisions are untouched. It is audited as `lore_entry.restored` and marks affected publications stale through the existing revision comparison. A preview endpoint is not needed because the revision content *is* the preview. |
| Change set | `POST /campaigns/{cid}/lore/changesets` takes `{operations: [{entry_id, expected_revision, changes}] (1–50)}` and validates every target, revision and field first. It then applies everything in one transaction or nothing, returning 409 `revision_conflict` with the failing **index** only and no content. |
| Retrofit | Operation IDs on P0-02/P0-03 campaign mutations: campaign create, invitation create/revoke, member revoke/reinstate, character create/assign, lore create/update/relation, publication publish/republish/audience/unpublish, asset upload. The web client generates `crypto.randomUUID()` per user action and reuses it on retry. |

## Tasks

- [x] **T1 Schema + operation core:** migration 0004 (`operation`, `lore_entry_revision` with the immutability trigger, and a backfill of revision 1 for existing entries); `operations.run_operation`; the digest function. Tests: digest stability and canonicalisation; unique key collision at the DB level; trigger blocks update and delete.
- [x] **T2 Idempotent lore writes + history:** lore create, update, restore and revision reads through `run_operation`. Tests:
  - REL-01: duplicate replays once, including across a fresh app instance on the same database
  - REL-02: changed payload gives 409; two writers with the same expected revision give exactly one 200 and one 409, with consistent history
  - as-of reconstruction of every prior revision
  - restore creates a new revision and leaves the old ones immutable
  - a player cannot read history
  - a replay by a revoked actor is denied
- [x] **T3 Atomic change set:** REL-03: a stale or foreign entry in operation k rolls back all operations; the error names the index only; a concurrent change-set race leaves consistent history.
- [x] **T4 Retrofit + client:** the `Operation-Id` requirement on all campaign mutations, with a route-inventory test (every unsafe campaign route requires the header, mutation-checked); web client header generation and retry reuse (Vitest); e2e is updated as needed; contracts are regenerated.
- [x] **T5 Review + evidence:** ADR-0007 (operation and history contract), an independent review, `evidence/P0-04.md`, and progress updates.
