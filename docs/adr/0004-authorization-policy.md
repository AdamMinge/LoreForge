# ADR-0004: Campaign authorization policy and role-specific projections

- **Date:** 2026-12-06
- **Status:** Accepted for Phase 0 (validated by P0-02 tests). Publication and live projections are extended in P0-03.
- **Requirements / decisions:** WEB-003, WEB-005, WEB-006; 03-domain "Authority matrix", "Knowledge and visibility"; 02-architecture "API conventions"; 10-acceptance SEC-02, SEC-03, SEC-06; roadmap P0-02

## Decision

1. **Scope resolution on every request.** `campaigns.policy.resolve_campaign_access(db, actor, campaign_id)` reads the campaign and its workspace owner fresh from PostgreSQL on each request:
   - The workspace owner gets role **gm**.
   - An account with an **active** membership gets role **player**.
   - Anyone else, including other-workspace GMs, revoked members, outsiders and nonexistent IDs, gets the same 404 `not_found` error with the same message, so an inaccessible campaign is indistinguishable from a missing one.
2. **Action check with default deny.** `authorize(access, action)` checks against an explicit allowlist per role. GM gets all campaign actions. Player gets only `campaign.view` (projection) and `characters.view_own`. Every other action returns 403 `forbidden`, because the player already knows the campaign exists.
3. **Nested objects are always scoped by the campaign in the path.** Characters, memberships and assignments are looked up with `campaign_id = <path campaign>`. An ID from another campaign therefore returns 404 even for the GM. The database backs this with composite foreign keys: `character_assignment(campaign_id, character_id)` → `player_character(campaign_id, id)` and `(campaign_id, account_id)` → `membership(campaign_id, account_id)`.
4. **Separate DTOs, not hidden fields.**
   - `GmCampaignView` and `PlayerCampaignView`, and `GmCharacterView` and `PlayerCharacterView`, are distinct models.
   - Player models do not declare GM fields, so serialization cannot leak them.
   - Players see only characters with an *active* assignment to them. Other characters return 404.
5. **Revocation.** Revoking a membership sets it to `revoked` and revokes that member's character assignments in the same transaction, then writes an audit event. Because every request re-resolves access, revocation takes effect on the member's next request in all tabs. The account and its session stay valid for other campaigns. **A revoked member cannot let themselves back in:** redeeming any invitation (for example an unused link posted earlier) returns 403 `membership_revoked`, and the refused attempt does not consume the invitation. Only the GM can reinstate the membership (`POST …/members/{id}/reinstate`, audited as `membership.reinstated`), and old character assignments stay revoked.
6. **Invitations.**
   - Invitations are campaign-scoped, single-use, have bounded expiry, and are stored as a hash only.
   - Redemption claims the invitation with one conditional `UPDATE … RETURNING`, which is atomic under concurrency. It then creates the account if needed and the membership, all in one transaction, so any failure releases the claim.
   - The workspace owner cannot join as a player.
   - Unknown, expired, revoked and used invitations all return one `invitation_invalid` error.
   - The GM can list a campaign's invitations (`pending`, `redeemed`, `revoked`, `expired`; never the token) and revoke a pending one (idempotent, audited as `invitation.revoked`). Both are campaign-scoped: an invitation ID from another campaign returns 404.
7. **Audit.** Membership, invitation, campaign, character and assignment writes, plus login and logout, append to `audit_event`, whose UPDATE, DELETE and TRUNCATE are blocked by a database trigger. Events carry actor, scope IDs, target and request ID only, never e-mails, tokens or private text.
8. **No world/timeline access through membership.** Worlds and timelines don't exist yet (Phase 1). The policy grants nothing beyond the campaign record and the player's own character projection.

## Options considered

- **A generic RBAC/permission table** was deferred. The MVP has two fixed roles and the matrix in 03-domain. Explicit code is easier to audit and test, and a policy table can replace `_ALLOWED` later without changing callers.
- **403 for every denial** was rejected: it discloses that a campaign or object exists to outsiders (02-architecture requires an indistinguishable 404).
- **Hiding GM fields in serializers by role** was rejected as fragile. Separate response models make a leak a type error.

## Consequences / follow-ups

- **Player mutations (P0-03+) must lock the membership row (`FOR SHARE`) inside the write transaction** so a concurrent revocation cannot interleave between check and write (02-architecture). P0-02 has no player-initiated campaign writes; redemption locks the membership row `FOR UPDATE`.
- `PlayerCharacter` is a spike stand-in. The Phase 1 entity registry replaces it, and own-character projections move to the safe-projection mechanism of P0-03.
- Workspace isolation is tested with a second workspace and owner (GM2) even though the MVP provisions one.

## Validation

See [evidence/P0-02.md](../progress/evidence/P0-02.md): `tests/test_campaign_access.py` (39 tests, including the secret-marker sweep over every player-reachable GET route and a concurrent redemption race), `tests/test_schema.py` (composite-FK scope and append-only audit), and the Playwright journey across four browser contexts.
