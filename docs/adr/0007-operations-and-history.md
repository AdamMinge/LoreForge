# ADR-0007: Idempotent operations, expected revisions and append-only history

- **Date:** 2026-12-07
- **Status:** Accepted for Phase 0 (P0-04). Every later state-changing endpoint must use this contract.
- **Requirements / decisions:** 02-architecture "API conventions"; 03-domain "History and Change Sets"; 09-decisions WEB-007; 10-acceptance REL-01–REL-04 (REL-05: the server half; the browser reconnect is P0-07); roadmap P0-04

## Decision

### Operation IDs

- **Transport.** Every state-changing campaign or workspace request carries an `Operation-Id` header. The value must be a canonical `8-4-4-4-12` hexadecimal UUID (either case) and not the nil UUID. Braces, `urn:uuid:`, undashed hex, signs and whitespace are rejected. A missing or invalid value returns `422 operation_id_required`, and the error never echoes the value it received. The header is declared on every keyed route in `contracts/openapi.json`, with the replay and error semantics in its description.
- **Exempt routes:**
  - `auth/login` and `auth/logout`: session semantics, no shared state.
  - `invitations/redeem`: the single-use token is already the idempotency key.
  - the read-only publication `/preview`: it persists nothing.

  A route-inventory test enforces that every other unsafe route depends on `operation_key`.
- **Key scope.** The unique key is `(actor_account_id, scope, operation_id)`:
  - `scope` is `campaign:<id>` for campaign routes;
  - `scope` is `account:<id>` for campaign creation.

  The same UUID from another actor, or in another campaign, is a different key. Because the actor is part of the key, nobody can probe another actor's operations.
- **Digest.** SHA-256 over canonical JSON (sorted keys, no whitespace) of `{method, route template, path params, sorted query parameters, validated body}`.
  - The body is the parsed Pydantic model, so key order and whitespace don't matter, while every value does.
  - Raw image uploads use `{label, sha256(body bytes)}` instead, so a different label or different bytes under one key give `409`.
  - The same key with a different digest returns `409 operation_id_reused` with a fixed message.
- **What is stored.** The operation row records `result_type`, `result_id` and `http_status`. **No response body is stored**, so nothing secret or stale is kept for replay.
- **Execution** (`operations.http.run_operation`):
  1. Authorization (the `Access` dependency) runs first.
  2. `claim` inserts the operation row first in the transaction (`INSERT … ON CONFLICT DO NOTHING RETURNING`).
  3. The mutation runs, `complete` records the result, and the transaction commits once.
  4. Any error rolls back the claim along with everything else, so retrying a failed request re-executes it.
  5. A concurrent twin blocks on the unique index until the first transaction ends, then replays.
- **Replay.** Authorization is re-checked by the normal dependency, so a revoked member gets `404` and a non-GM gets `403`. The result is re-loaded and rendered as the **current** authorized view, with the original status code and `Operation-Replayed: true`. A replay creates no new audit row, revision bump or side effect.
- **Secrets are never replayed.** A replayed invitation creation returns `token: null`. The web UI says the link can no longer be shown and asks the GM to revoke the invitation and create another.
- **Web client.**
  - Each user action gets one `crypto.randomUUID()`.
  - On a network failure (unknown outcome), the client retries a keyed change up to two more times with the **same** key and backoff.
  - It never retries an HTTP response, never retries reads, and never retries the exempt routes (login, logout, redeem, preview). A retry of those could not be recognised as the same action. For example, a retried redemption whose first attempt committed would report a false failure.
  - If every attempt fails, it says the change "may or may not have been saved" and asks the user to reload and check. The old message claimed nothing was saved.

### Expected revisions

Mutable aggregates (campaign, lore entry, publication) carry an integer `revision`. Writes send `expected_revision`, and a mismatch is `409 revision_conflict` with no current content in the body. The row is locked before the comparison, so two writers with the same expected revision get exactly one `200` and one `409`. Lore rows use `FOR NO KEY UPDATE`, because keys never change, so foreign-key checks from relation or publication inserts are not blocked.

### History

- **Revision records.** Every lore entry change writes a `lore_entry_revision` row in the same transaction. Each row holds:
  - the full content
  - `kind`: `create`, `update`, `restore`, or `baseline` for pre-existing entries backfilled by migration 0004
  - `restored_from`
  - the operation, the actor and the time
- **Append-only.** Triggers reject `UPDATE`, `DELETE` and `TRUNCATE` on revision rows, as for `audit_event`.
- **Reading history.** `GET …/lore/{id}/revisions` and `…/revisions/{n}` reconstruct any prior state. They are GM-only, because revisions contain `gm_secret`.
- **Restore.** Restore is a compensating operation: it writes a **new** revision equal to revision *n* (`kind=restore`) and audits `lore_entry.restored`. If revision *n* has the same content as the current state, the request is `422 nothing_to_restore`. Otherwise it would make a revision with no change and mark every publication stale. History is never rewritten. Published handouts are unaffected until the GM republishes, because they become stale by revision comparison (ADR-0005).

### Change sets

`POST …/lore/changesets` applies 1–50 entry updates atomically:

- Targets are locked in a stable order (by ID), so overlapping change sets cannot deadlock.
- Every operation is validated before any is applied.
- If any target is stale, foreign, unknown or duplicated, everything rolls back. The error carries only the operation **index** (`loc: ["body","operations",k,…]`), never titles or content.

## Consequences

- Any new mutation endpoint must:
  - take `OperationKey` and go through `run_operation`;
  - provide a `render` that re-checks visibility.

  The inventory test fails if this is forgotten.
- **Known gaps (deliberate):**
  - **Manual retry uses a fresh key.** After a `NetworkError`, a manual retry by the user is a new action with a new key, so it can still duplicate a create. Reconnect and resume (REL-05, browser half) belong to P0-07.
  - **Secure context only.** `crypto.randomUUID` exists only in secure contexts (HTTPS or localhost), so plain-HTTP LAN access is unsupported, consistent with ADR-0002/0003.
- The operation table grows with every change. Retention (for example, pruning rows older than the longest client retry window) is deferred until there is real volume. It is safe because an expired key simply re-executes.
- Storing no response means a replay can differ from the first response if the target changed in between. This is intended: it always shows the current truth under current authorization.
- History stores full snapshots, not diffs. At lore-entry sizes this is simpler and cheap; revisit if entries become large.

## Options considered

- **Store the response body for replay:** rejected. It would keep secrets (invitation tokens) and data a since-revoked actor may no longer see.
- **Idempotency key in the body:** rejected. A header keeps request DTOs clean and works for raw uploads.
- **Global key uniqueness (without actor/scope):** rejected. It would let one actor detect another actor's keys.
- **Event sourcing for lore:** rejected as premature. Revision snapshots meet REL-04 with ordinary tables.
