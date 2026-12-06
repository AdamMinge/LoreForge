# 11 — Review notes and migration from the brainstorming baseline

## Changes made
| Original issue | Revision |
|---|---|
| Single-owner authentication and explicit no-player-account requirement conflict with the new direction | Individual invite-only player accounts, campaign-scoped memberships and PC assignments; one owner remains MVP |
| Tablet/stylus/HarmonyOS, smartphone and eight-hour offline feasibility dominate roadmap | Desktop browser web client and server-authoritative online operation; no tablet or mobile-specific implementation |
| IndexedDB/offline package, durable local operations and dual mechanics runtime add conflict/reconciliation complexity | Durable database mutations, operation replay protection, revision-based concurrency, online reconnect; Python authoritative rules |
| Visibility mentioned but no concrete model | Default private canon; separate publication audience, snapshot and safe live projection; scope filtering everywhere |
| Player functionality and authority unspecified | Explicit MVP permission matrix and own-character proposal/submission flow, roll/report, published views |
| Shared timeline risks leaking content between campaigns | Timeline continuity separated from campaign player membership/publication |
| AI/debrief could conflate planned scenes, mechanical logs, assertions and canon | Separate epistemic, lifecycle and visibility axes; evidence-linked proposals, validation, GM review, commit, separate publish |
| Original broad features are not ordered into implementable slices | Phase 0 risk-reduction probes then foundation, preparation, live play/debrief; active simulation and advanced features deferred |
| Sparse completion criteria | Concrete security, concurrency, persistence, licensing, recovery and end-to-end acceptance scenarios |
| Original AGENTS instructions assume offline tablet and no player account | Updated root AGENTS.md plus Claude-specific CLAUDE.md and starting prompt |

## Retained direction
React/TypeScript/Vite, Python/FastAPI modular monolith, PostgreSQL JSONB/search/vector direction, worker, Docker Compose, private assets, AI gateway, synthetic-first pilots, RPG system independence with D&D 5e 2024 first, world/timeline/campaign/session hierarchy, typed relationships/custom fields, history, reusable resources, Polish/English input, NPC/map generation, GM overrides and later simulation. Deep reuse, automatic consequences and advanced editor/map/mechanics are still in the product direction.

## Assumptions introduced for review
These are practical defaults, not user-confirmed choices beyond the explicit web-only/multi-client direction.
- No offline play for MVP; desktop browsers are supported, tablet and phone browser optimization is not a requirement. Browser clients need a live server connection.
- One workspace owner is the GM; separate delegated/co-GM permissions are deferred. Players can join invited campaigns only.
- Players can view their assigned safe character data and submit changes/rolls/notes; the GM has final authority. More direct player permissions can be added later with an explicit policy design.
- Published snapshots do not silently update from private sources; GM republishes as needed. Own-sheet and live-session safe projections can update automatically within permitted scope.
- Basic scoped polling first instead of mandatory bidirectional live transport. Measure latency and decide if SSE is warranted.
- Invite-only private self-hosted deployment initially; exact remote-access model, hosting location, backup targets, supported desktop browser versions and AI provider remain Phase 0 decisions.

No original files were overwritten. This new set is a replacement planning baseline, not a completed application, validated technology prototype, or a full reconstruction of the unprovided 142-decision register.
