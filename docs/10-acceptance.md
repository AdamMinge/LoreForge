# 10 — Acceptance and security test specification

This document is the release gate, not a claim that tests exist or pass. For each scenario create automated unit/integration tests where practical; browser journeys and recovery drills may also be documented reproducible checks. Use synthetic data, deterministic fixtures and a disposable database. Scope collision tests should intentionally use realistic valid IDs so they exercise authorization, not just input validation.

## Synthetic test fixture
One GM owner, two timelines or worlds as appropriate, campaigns A and B including a shared-timeline test, active players Alice and Bob in A, player Carol in B, one authenticated outsider, revocable membership. Separate assigned PC-Alice and PC-Bob; private NPC, secret location, GM draft, GM-only annotated map, player-safe map derivative, published rumour/handout, targeted publication, active session and encounter. Prepare some guessed/known but unauthorized IDs. Add a second owner/workspace as a negative isolation fixture if supported by the schema; never relax workspace checks because MVP provisions one.

## Access/security checks

| ID | Scenario | Expected result |
|---|---|---|
| SEC-01 | Unauthenticated request, invalid/expired/replayed invite, expired session, logout | No data; invite single-use and expiry enforced; session no longer valid |
| SEC-02 | Alice uses GM route/mutation, supplies fake role/user/actor, extra patch fields, another player's character ID | Server denies unauthorized fields/actions; canon and audit effects unchanged except safe denial logs |
| SEC-03 | Alice requests B, a hidden entity, nested reference, note/history/jobs/exports, even within shared timeline | No hidden object/field/metadata disclosed; indistinguishable inaccessible/not-found where needed |
| SEC-04 | Alice searches secret terms; requests hidden relations, counts, autocomplete, asset URLs, raw map or thumbnail | No match, metadata or private bytes; safe projection only |
| SEC-05 | Publish targeted handout to Alice, then update private source, then republish/unpublish | Alice sees selected safe snapshot, Bob never sees it; private source edit doesn't leak; authorized later visibility reflects explicit operations |
| SEC-06 | Revoke Alice while signed in across tabs and while a live request/stream is active; retry old mutation/download | Revocation effective next request, no authorized replay after revocation; live stream closed/re-authorized promptly if implemented; browser clears stale sensitive view on detection |
| SEC-07 | CSRF request, incorrect origins, malformed inputs, malicious HTML, oversized files/dice, repeated authentication/invite attempts | Reject or safely render; limits and applicable protections work; no executable imported content |
| SEC-08 | Player inspect API response, browser network/cache, notification payloads and download links | Unauthorized canon/draft values and provider credentials never delivered; sensitive responses avoid shared caching |
| SEC-09 | Inject instructions into note and request unrelated AI retrieval/actions | Only authorized scoped retrieval; no arbitrary tool execution, credential disclosure or direct canon/publication |
| SEC-10 | Observe error/telemetry logs with intentionally sensitive data | Safe redacted diagnostic output; no tokens/passwords/private prompt payloads by default |

## Persistence, concurrency, history

| ID | Scenario | Expected result |
|---|---|---|
| REL-01 | Same mutation/key twice, including after server restart | Exactly one canonical effect, same logically appropriate authorized replay result |
| REL-02 | Same key but different request; two simultaneous GM updates using same expected revision | Changed key payload rejected; one valid update succeeds, one explicit conflict; history consistent |
| REL-03 | Multi-operation Change Set with stale dependency or invalid reference | No partial commit; invalid operation identified safely; revised proposal needs review |
| REL-04 | Correct/reverse committed event after another dependent change | Original immutable; preview/dependency check; new compensating event only when valid |
| REL-05 | Drop connection before/after commit; reload, reconnect and retry uncertain op | Committed state recovered; unsent content clearly distinguished; no duplicate effect |
| REL-06 | Stop worker mid-job; restart/expire lease; cancel/retry and provider failure | Recover within bounded attempts; provenance preserved, no implicit canonical writes; visible failures |
| REL-07 | Back up DB and referenced private assets; restore into empty environment | Integrity and permission checks pass; assets present; procedure reproducible and timing recorded |

## Domain, mechanics and AI

| ID | Scenario | Expected result |
|---|---|---|
| DOM-01 | Create world/timelines/campaigns and typed entity/relationship; incorrect scope reference | Valid scope accepted; inconsistent link rejected; shared timeline no implicit publication |
| DOM-02 | Approve a scene draft, record rumour or subjective belief | No inferred occurrence/objective fact; visibility separate |
| DOM-03 | Player submits own-PC change, note or withdrawal; other player attempts access or change | Allowed own actions only; GM resolution traceable; no automatic canonical effect |
| MEC-01 | Dice valid/invalid/bounded expressions, deterministic fixture, physical roll | Trusted server result stored; manual clearly labeled; replay doesn't reroll |
| MEC-02 | Initiative ties, turns/rounds, HP/resources and overrides | Defined rule fixtures hold, transactions/history correct; player cannot perform GM commands |
| MEC-03 | Publish encounter summary or own-PC field view | Only explicitly allowed fields/participants visible; no hidden HP/initiative or private notes leaked |
| AI-01 | Polish/English synthetic notes, ambiguity, contradictory evidence | Schema-valid candidate or explicit failure; source references and uncertainty; no unsupported inferred canon |
| AI-02 | Generate draft, selectively regenerate, stale result | Alternatives retained, approved unrelated material unaffected; stale source revalidated |
| AI-03 | No credentials/provider outage/job invalid outputs | Core session works; visible bounded failure; invalid output never committed |
| AI-04 | Review, edit, reject and commit selected debrief operations | Only approved compatible changes become canon; evidence/provenance retained; player view unchanged unless explicitly published |

## End-to-end acceptance (MVP-01)

1. Boot clean server through documented setup, create GM account and seed synthetic world, timeline, campaign, entities/relations and planned session.
2. Invite Alice and Bob; redeem distinct individual accounts, assign PCs; open 3 independent browser sessions. Ensure unrelated campaign B and secret content are inaccessible.
3. GM uses AI (configured or controlled test adapter) to prepare scenes/encounter and generate draft content; approves selected drafts, preserves alternatives and publishes a reviewed player-safe map/handout plus shared session summary.
4. Start session. GM records notes and creature/PC combat updates; both players see only authorized state. Alice submits own roll and note and a PC correction request; GM resolves them, Bob cannot inspect private submissions. Test a conflict and idempotent retry.
5. Interrupt a browser connection and then restart server/worker; reconnect and recover committed state. Verify no offline save is falsely advertised.
6. End session. Use mock fixture and optional controlled provider run to extract evidence-linked events from mixed Polish/English notes/logs; reject one false claim, select approved changes, commit and inspect revisions. Publish only selected recap.
7. Prepare next session using updated canon, not rejected/unused drafts. Unpublish one handout and revoke Bob; verify actual server rejection and refresh behavior.
8. Restore backup to clean environment; verify canonical state, membership revocation, references and safe projections from backup point.

## Provisional measurable goals to validate in Phase 0
- Three concurrent desktop browser sessions minimum; test a larger synthetic party (e.g. GM + six players) before pilot.
- With polling, authorized shared state normally refreshes in approximately 3–5 seconds on the test connection; measure and document, not a guaranteed SLA.
- Zero unauthorized data exposures in explicit negative tests; zero duplicate committed effects for tested replay scenarios.
- All selected Change Set operations commit atomically; all accepted mechanical state transitions satisfy supported rule fixtures.
- Define practical recovery point/time requirements from the GM's deployment needs; document observed recovery, backup schedule and gaps. No invented reliability promises.
- AI evaluation thresholds fixed after Phase 0, with zero unreviewed canonical writes regardless of model quality.

Release gate: security, integrity and end-to-end checks pass; known limitations and unverified environments listed; synthetic pilot first. Track test IDs against actual implemented tests in docs/progress rather than claiming coverage from this checklist.
