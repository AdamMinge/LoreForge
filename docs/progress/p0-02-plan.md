# P0-02 — Invite/account/session and authorization spike: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Show with automated adversarial tests that invite-only accounts, server-side sessions, CSRF defenses and a default-deny campaign policy hold for a GM, two players, a player in another campaign, an outsider and a revoked member.

**Architecture:** New modules in `loreforge_api`: `identity/` (accounts, passwords, sessions, throttling, owner bootstrap CLI), `campaigns/` (campaigns, invitations, memberships, characters, policy, role-specific DTOs) and `audit.py`. All of it is SQLAlchemy ORM on the existing sync engine. Routes are thin; policy and services are plain functions that tests can call directly. The web app gets generated OpenAPI types plus minimal login, invite redemption and campaign screens.

**Spec:** 02-architecture "Identity and authorization" and "API conventions"; 03-domain "Authority matrix"; 10-acceptance SEC-01, SEC-02, SEC-03, SEC-06 (requests only; no streams yet), SEC-07 (CSRF/origin/auth rate limits); roadmap P0-02.

## Decisions (reversible defaults, recorded in ADR-0003 and ADR-0004)

| Topic | Default |
|---|---|
| Password hashing | argon2id via `argon2-cffi` (library defaults). Tests use a low-cost profile that is refused when `environment=production`. Password length 12–1024. |
| Session | Opaque 256-bit random token in the `lf_session` cookie (HttpOnly, SameSite=Lax, Path=/, Secure unless explicitly disabled for local HTTP dev; production refuses insecure cookies). Only the SHA-256 of the token is stored. Absolute lifetime 7 days, idle timeout 24 h. A fresh token is issued at every login (no fixation), and logout revokes it server-side. |
| CSRF | (1) Every unsafe `/api` request must carry an `Origin` header from `LOREFORGE_ALLOWED_ORIGINS` (missing or foreign → 403 `origin_rejected`). (2) Every authenticated unsafe request must send `X-CSRF-Token` matching a per-session token, whose hash is stored on the session and which is returned by login and by `GET /me`. A route-inventory test asserts that every unsafe route is either authenticated (so it gets check 2) or on an explicit public allowlist. |
| Rate limiting | An in-process sliding window. Login: 5 failures per 15 min per normalized email, 30 per IP. Invite redemption: 10 per 15 min per IP. Exceeding a limit returns 429 `rate_limited`. Limitation: single process only; to be revisited if more workers are added. |
| Enumeration | One `invalid_credentials` error for an unknown email and for a wrong password, with a dummy hash verification for unknown emails. One `invitation_invalid` error for unknown, expired, used or revoked tokens. |
| GM identity | GM = owner of the campaign's workspace. Owners are created by `python -m loreforge_api.identity.cli bootstrap-owner`, which reads the password from stdin or a prompt, refuses if an owner already exists, and has no default credentials. |
| Status codes | Unauthenticated → 401. Campaign not accessible to the actor (outsider, other workspace, revoked) → 404, identical to a nonexistent ID. Member lacking a GM permission → 403. An unassigned character → 404. |
| Invitations | Campaign-scoped, created by the GM, 256-bit token shown once, only its SHA-256 stored. Expiry defaults to 72 h (max 30 days). Single use is enforced by one atomic `UPDATE … WHERE redeemed_at IS NULL AND revoked_at IS NULL AND expires_at > now() RETURNING`. Redemption either attaches the token to the signed-in account or creates a new account plus session. An owner cannot redeem into their own campaign. |
| Characters (spike) | A minimal `player_character` (name plus a private `gm_notes` field) and `character_assignment`. These stand in for the Phase 1 entity registry and exist so object-level denial and DTO separation can be tested. Composite FKs keep the assignment's campaign consistent with both the character and the membership. |
| Audit | Append-only `audit_event` (UPDATE/DELETE blocked by a trigger). Stores the actor, action, scope IDs, target and request ID, and never a token, password or email. |
| Idempotency | **Not in P0-02.** The spike's mutations do not take operation IDs yet. P0-04 introduces the operation/revision contract and retrofits these endpoints. Recorded as a known gap. |

## API (all under `/api/v1`)

| Method & path | Who | Notes |
|---|---|---|
| `POST /auth/login` | public (origin-checked, throttled) | `{email,password}` → `{account, csrf_token}` and sets the cookie |
| `POST /auth/logout` | authenticated | 204; revokes the session and clears the cookie |
| `GET /me` | authenticated | `{account:{id,display_name}, is_workspace_owner, csrf_token}` |
| `GET /campaigns` | authenticated | `[{id,name,role}]`: owned workspaces plus active memberships only |
| `POST /campaigns` | workspace owner | `{name, gm_notes?}` |
| `GET /campaigns/{cid}` | GM → `GmCampaignView` (includes `gm_notes`); player → `PlayerCampaignView` `{id,name,role}` | |
| `POST /campaigns/{cid}/invitations` | GM | `{expires_in_hours?}` → `{id, token, expires_at}` |
| `POST /invitations/redeem` | public or authenticated | `{token, new_account?:{email,password,display_name}}` |
| `GET /campaigns/{cid}/members` | GM | `[{membership_id, account_id, display_name, status}]` |
| `POST /campaigns/{cid}/members/{mid}/revoke` | GM | Effective on the member's next request |
| `POST /campaigns/{cid}/characters` | GM | `{name, gm_notes?}` |
| `POST /campaigns/{cid}/characters/{chid}/assignments` | GM | `{account_id}`; the account must be an active member |
| `GET /campaigns/{cid}/characters` | GM → all (GM DTO); player → own active assignments (player DTO `{id,name}`) | |
| `GET /campaigns/{cid}/characters/{chid}` | GM → GM DTO; player → player DTO only if assigned, else 404 | |

## Synthetic fixture (tests)

Workspace W1 is owned by GM. Campaign A has Alice and Bob; campaign B has Carol. Characters PC-Alice and PC-Bob in A, and PC-Carol in B, each with `gm_notes` containing the marker `SECRET-GM-NOTE`. Campaign A's `gm_notes` contains `SECRET-CAMPAIGN-NOTE`. Outsider Oscar is an account with no memberships. Workspace W2 is owned by GM2 and has campaign Z. Tests use a template-cloned database per test, migrated once per session, for speed.

## Tasks

- [ ] **T1 Schema + models:** migration `0002_identity_campaigns` covering the tables above, constraints, composite FKs, partial unique active assignment, and the audit immutability trigger. Tests: `test_audit_event_is_append_only`, `test_assignment_requires_same_campaign_membership`, `test_migration_round_trip_to_base`.
- [ ] **T2 Identity:** passwords, session create/lookup/revoke/expiry, throttle, login/logout/me routes, bootstrap CLI. Tests: login ok and cookie flags; wrong password and unknown email give the same error; throttle 429; logout invalidates; expired, idle and revoked sessions give 401; CSRF missing or wrong gives 403; origin missing or foreign gives 403; bootstrap refuses a second owner; insecure cookies rejected in production.
- [ ] **T3 Policy + campaigns + invitations + members + characters:** Tests cover the authority matrix and SEC-01/02/03/06 adversarial cases: invite single use, concurrent double redemption gives exactly one success, expired invite, outsider and other-workspace 404s, player GM-route 403s, Alice → Bob's character 404, extra fields rejected (`role`, `account_id` on redeem), the secret-marker sweep over every player response, revocation effective on the next request, and the route-inventory CSRF test.
- [ ] **T4 Contracts + web:** export `contracts/openapi.json`, generate `apps/web/src/api/schema.d.ts` with `openapi-typescript`, and add `scripts/check-contracts.sh` (fails on drift). Minimal UI: login, invite redemption (`#/invite/<token>`), campaign list, GM campaign page (members, invite, revoke) and player campaign page. Vitest tests for the API client CSRF header and for role-specific rendering.
- [ ] **T5 Evidence:** compose env (`LOREFORGE_ALLOWED_ORIGINS`, `LOREFORGE_COOKIE_SECURE=false` for local HTTP), a curl/browser drill, ADR-0003 (auth and sessions) and ADR-0004 (authorization policy), the evidence file, an independent review, then fixes.
