# 03 — Domain, authority and data model

## Core objects

Use opaque stable IDs, created/updated timestamps, explicit ownership and integer revisions on mutable aggregates. PostgreSQL constraints enforce required references, uniqueness and scope consistency where possible; services validate cross-record rules. The names below are conceptual, not a mandated physical schema.

| Aggregate | Meaning / important links |
|---|---|
| Account, AuthSession | Individual identity and server-side login session |
| Workspace | GM-owned security boundary; one workspace initially |
| World | Reusable setting/library inside workspace |
| Timeline | Independent or intentionally shared continuity in a world; default separate per campaign |
| Campaign | Carries world and timeline references; the player membership/publication boundary |
| Membership, Invitation, CharacterAssignment | Account–campaign access, status and expiry/revocation; assigned PC(s) |
| Session | Campaign event with lifecycle, dates/world-time range, preparation and play records |
| Entity, EntityType | Stable world/timeline/campaign identity and typed properties; custom type schema/version |
| Relationship | Directional typed link with validity, weight if relevant, source and visibility |
| Assertion | Fact, belief, rumour or other claim with subject, evidence, status, temporal scope and relevant perspective |
| Note, SceneDraft, Event | Authored text, plans or observed/recorded events, separately represented |
| Publication | Explicit campaign audience and approved safe snapshot/projection with source reference, revision and status |
| PlayerSubmission | Campaign/session, player, kind, assigned entity if applicable, draft/requested change, status and resolution |
| MechanicalState, MechanicalEvent | Character/combat state and authoritative rule-versioned operation log |
| ChangeSet, ChangeOperation, Revision | Proposed canonical mutation batch, before/after, expected revision, decision and commit provenance |
| Asset | Owned binary object, media type, size/hash, safe metadata; private storage and explicit authorized use |
| Job, Generation | Durable workflow state, source/version references, model/configuration and output provenance |

### Scope and reuse

Workspace → world → timeline → campaign → session is a conceptual hierarchy, not automatic inheritance of permissions. A campaign belongs to one world and references one timeline. Multiple campaigns may intentionally share timeline canon; players in those campaigns still have separate publication scopes. World library entities may be reused with explicit scope-aware references; creating a campaign must not implicitly publish an entire world.

Support reusable resources with references, instances, forks, snapshots and promotion as the longer-term direction. MVP: stable references, explicit copies and source version provenance; no automated inheritance/propagation across campaigns. Later, introduce per-reference update policies and promotion checks with previews. Never treat a link to a reusable entity as an access grant.

Entity registry has a common ID/type/label and validated flexible attributes. Operational fields (HP, initiative, membership, revisions, publication and rules version) live in structured records, not arbitrary JSONB. Custom fields are versioned, typed, size-limited, validated and default GM-only. Unknown IDs/aliases/partial information are valid in proposals but must resolve or be explicitly represented as unknown before a canonical change that needs an entity.

## Authority matrix (MVP)

| Operation | GM/owner | Invited active player |
|---|---|---|
| Manage workspace, worlds, timelines, campaign membership, custom schemas | Allowed in owned workspace | Denied |
| Read/write GM canonical entities, relationships, assertions, preparation and history | Allowed | Denied; only explicit safe projection can be read |
| View campaign/sessions, handouts, shared lore and player-visible combat | Full access | Published view only for membership |
| Publish/unpublish, grant/revoke, assign PCs | Allowed | Denied |
| View PC sheet | Full access | Own assigned sheet's allowed fields, or explicitly published summary of others |
| Modify canonical PC sheet/resources directly | Allowed with validation and history | Denied; submit proposal for assigned PC |
| Start/end encounter/session, advance rounds, apply damage/healing, override mechanics | Allowed | Denied |
| Request/report roll during active session | Allowed | Allowed within membership and intended assigned actor if applicable |
| Submit player note or own-PC change request | Moderate/read within campaign | Own submission only; GM can read submitted data |
| Review/apply a submission or Change Set | Allowed | Denied |
| Search, fetch assets, inspect job/history details | Authorized GM scope | Published search/assets; GM history/job details denied |
| Configure or invoke AI and review generations | Allowed in owned scope | Denied |

Membership and character assignment never grant permission to access an internal entity record. Default denial for any action not listed. Authentication without campaign membership grants no access. Server determines actor/scope, policy, allowed fields and current membership every time.

## Knowledge and visibility

Separate three axes:
- **Epistemic status:** objective canon, belief (holder), rumour (source/credibility), uncertainty.
- **Lifecycle:** draft, planned, proposed, occurred/recorded, corrected/superseded. A planned scene does not become an event unless evidence and explicit GM action establish occurrence.
- **Audience:** GM-only by default; published to all active campaign players or selected active campaign members. A belief can be public or private; a true fact can be a secret.

Publication is independent of canonical state: approving an NPC does not publish it; publishing a rumour does not make it true. GM deliberately selects audience and safe content fields, previews the actual player view, and publishes/unpublishes via an audited operation.

MVP player reads use explicit publication snapshots or explicit safe computed projections (e.g. allowlisted own-PC fields and deliberately shared live combat fields). Snapshot updates require GM republishing; private source edits do not automatically modify a snapshot. On deletion/unpublish, remove the corresponding projection; GM resolves dependencies and stale publications explicitly. Own-character projections require current assignment, not a permanent entitlement. Public means campaign-shared, never anonymous internet access.

No raw GM DTOs on player requests. Apply the same filtering before search/index querying, counts, graph traversals, relationship labels, autocomplete, asset serving, activity feeds, live updates and exports. A relationship may be visible only if the permitted projection includes safely visible endpoints and text. Do not expose hidden source IDs, hidden revisions, guessed aliases, indirect secret links or private metadata in errors. Player-visible assets must be reviewed/sanitized derivatives: e.g., an annotated GM map and player map are distinct; a hidden layer is not a security boundary.

## Session and submission lifecycle

Session: planned → active → ended → debriefed. A GM may reopen an ended/debriefed session through explicit audited action. Restrict roll and gameplay submissions to active sessions; notes/change requests subject to agreed session state (MVP active or ended until debrief; GM resolves pending submissions before marking debriefed). No automatic narrative event creation from mechanical actions alone.

PlayerSubmission: submitted → accepted/rejected/withdrawn. A player can withdraw an unresolved own submission; GM can accept/reject with an optional comment appropriate for player display. Accepting a canonical effect creates and applies the relevant validated change/operation atomically with the resolution; acceptance of a note may only acknowledge evidence. A player dice report stores declared result and source (manual/physical); a server roll stores computed result. Neither implicitly damages a target or proves a narrative event.

## History and Change Sets

Current state + immutable operation records + revision snapshots or reconstructable before/after history. Store real recording time and fictional world time/validity separately; do not pretend uncertain fictional dates are exact. MVP implement current-state history and as-of revision reconstruction of changed entities; advanced temporal queries later.

Change Set contains scope, origin (manual/AI/debrief/simulation), schema/version, author/job, optional source session and status. Operations contain action, target, validated patch/typed fields, expected revision, before/after preview, supporting evidence, uncertainty, rationale, dependencies and risk. Server calculates authoritative before/after during validation, not from untrusted client or AI claims.

Lifecycle: draft → validated → in_review → committed / rejected / superseded. Allow per-operation approve/edit/reject; dependencies must be satisfied or excluded. At commit choose a validated subset; recheck current ownership, authorization, schema, references, revisions and dependencies atomically. Conflicts block commit and show rebase/re-review. Committed operations are immutable; edits to proposals create new proposal versions. Apply correction/reversal by new compensating operations, with dependency checks and explicit preview; do not delete original audit records. Track affected publications separately and warn when stale.

Every shared write (including membership changes, publication and gameplay) has a durable operation/event with actor, recording time, scope, operation ID and provenance. Use immutable audit records; security operations must not be reversible via general canon rollback.

## Debrief

1. Preserve original GM notes, submitted player evidence and typed mechanical logs with immutable source references/revisions.
2. Normalize text and extract evidence-linked candidate events in Polish/English. Allow unclear participants, dates and contradictory sources.
3. Resolve entities/aliases within authorized scope. Do not invent missing identities.
4. Propose structured changes and separate deterministic consistency effects from interpretative or speculative consequences.
5. Validate and review per operation; identify conflicts, confidence/uncertainty and dependencies.
6. GM commits selected changes transactionally; update searchable canon and history. Publication is a separate action.
7. Generate next-session preparation from the new version, not from discarded drafts or stale snapshots.

Configurable authority by entity, operation/property and risk is a future extension; MVP has fixed GM approval for AI/debrief canon changes and strict player boundaries. Record evidence without assuming all recorded activities happened in fiction.
