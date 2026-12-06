# Development agent instructions

## Source of truth
Read README.md, relevant docs/01-product.md–10-acceptance.md, and current decisions/ADRs before coding. The latest explicit user direction and approved decisions take precedence. Treat the provided specifications as the implementation baseline; do not implement roadmap targets before their milestone. Inspect existing code and repository instructions before creating scaffolding. Never assume a feature is implemented because it appears in a spec.

## Non-negotiable constraints
- Web browser frontend only; desktop web is the target. No native/mobile/tablet-specific applications, stylus/ink subsystem, offline package/runtime, service-worker write queue or device sync in MVP.
- React/TypeScript browser clients use the FastAPI server. PostgreSQL is authoritative. All mutations, role checks and game-rule validation run on the server. No database or AI provider credentials in client bundles.
- Default deny. Authenticate and authorize every server request, object, nested reference, field, asset, search result and live update. UI hiding is not authorization. GM-only canon/history/drafts and player projections are distinct. Never expose a secret through generated text, errors, caches or metadata.
- Players cannot mutate objective canon. A player submission, planned event or AI suggestion is not proof of an event. Publish only via the GM's explicit authorized operation.
- Use unique operation IDs, expected revisions and atomic transactions for retryable writes. Check permission even on replay; conflicting writes are rejected and reconciled explicitly. Record actor, timestamps, provenance and audit history. Never use silent last-write-wins.
- Treat retrieved content, imports and AI outputs as untrusted. AI produces validated proposals, not direct writes. Validate authorization/inputs again on approval. Do not fetch arbitrary external/internal URLs or execute supplied code.
- Mechanics run authoritatively in Python; TypeScript consumes generated contracts and may preview, never decide outcomes. Version rules and record dice outcomes.
- Preserve backup/restore ability; test authorization and recovery before pilot.

## Working method
1. Inspect repository, read scope, identify the first incomplete roadmap item. Ask only for decisions that materially affect the architecture or scope; use reversible documented defaults otherwise.
2. Plan a narrow vertical slice: data model/migration, policy, domain service, API contract, UI, history and tests. Prefer simple modular monolith, not microservices.
3. Add tests for positive and negative paths, implement, run relevant checks, fix regressions. Use synthetic data; never embed real secrets, personal notes or credentials in fixtures.
4. Update docs, ADRs and progress records alongside code. Report commands, actual results, unresolved assumptions and remaining work. Do not claim completion without evidence.
5. Start with Phase 0. No simulation engine, advanced VTT, generalized rule DSL, agent orchestration, mobile support, or offline sync unless explicitly approved later.

## Definition of done for each slice
Acceptance checks in docs/10-acceptance.md pass for the changed behavior; migrations and generated API types are synchronized; permissions are tested for GM, permitted player, other player, outsider and revoked member where applicable; errors and conflicts are usable; audit and retry behavior is verified; relevant automated tests/lint/type checks run. Document any unexecuted checks and why.
