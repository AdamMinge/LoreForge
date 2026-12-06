# 06 — RPG mechanics

## Scope and authority
System-agnostic domain interface with trusted, versioned modules; D&D 5e (2024 rules direction) first, with content limited to what is verified as lawfully usable. Do not bundle proprietary rulebook text, artwork or datasets without authorization. Validate rule licensing and attribution obligations before distribution. Keep rule content separable from engine and campaign-specific user content. The GM can apply house rules/overrides within validated input and with a recorded reason.

Python is the sole authoritative mechanics runtime. TypeScript displays generated contracts and may preview arithmetic but never decides shared results. No second offline rules engine. Shared declarative definitions/test fixtures where they add value; avoid premature custom rule DSL. Campaign pins system/rule version; existing recorded outcomes remain reproducible after module updates. Migrations of pinned rules are explicit and reviewed.

## MVP
- Character profile: current/max HP, AC, essential resources/counters and conditions. Server validates ranges/types; system-specific edge cases and GM overrides documented as fixtures.
- Encounter: participants, initiatives (manual or roll), deterministic ordering including explicit tie-break convention, current participant, round, start/end.
- Typed damage/healing/resource/condition operations; server computes and records transitions. Define and test exact bounds/algebra and condition semantics for supported subset before implementation.
- Dice: bounded grammar for common dice expressions (e.g. NdM +/- integer); server rolls using trusted RNG, persists expression, individual dice, modifier and result. Cannot accept a client-computed result as a server roll. Manual/physical dice report clearly labeled with actor and declared value; distinguish report from application.
- GM overrides for values, turn/initiative and approved corrections, recorded with reason and provenance.
- Player sees assigned sheet's allowed fields and explicitly published live encounter summary; no unpublished participant, initiative, HP or GM notes. Players can roll/report and submit change requests, but cannot apply damage/healing, change turns, edit arbitrary sheets or override.
- GM maps use images, grid calibration, tokens and annotations; player handout/summary is an explicitly published safe derivative. No movement simulation or dynamic fog of war.

All mechanical updates use version-checked atomic transactions, idempotent operation IDs, and append-only MechanicalEvents: actor/time, session/encounter, targets, rule version, inputs, random results, state before/after, rationale if override. Corrections create compensating events and check dependencies; do not reroll on retry. Do not infer death/story facts automatically from tracked mechanical state.

## Test requirements
Use deterministic fixtures for initiative order, ties, turn/round progression, resource boundaries, damage/healing conditions and overrides; inject deterministic RNG in tests. Verify server roll replay produces the original result, invalid expressions/limits fail, stale concurrent writes conflict, and player commands/outputs cannot access or change unauthorized data.

## Later capabilities
Versioned mechanical profiles, transformations, full/simplified PC sheets, effect triggers, stacking/expiration, spells/targeting, inventory containers/transactions, encounter balancing, advancement, rest/downtime, licensed versioned rules reference, house-rule precedence and validated homebrew. Do not implement the complete D&D ruleset for MVP; add supported rules incrementally with fixtures and documented system-specific assumptions.
