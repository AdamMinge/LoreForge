# 05 — World simulation (post-MVP)

## Product direction
After the complete prepare–play–debrief MVP, activate configurable actors (NPCs/factions) with goals, plans, prerequisites, resources, deadlines and adaptive strategies. Factions are collective actors with lightweight structured resources, not a mandatory simulation of each individual member. Progress clocks have conditions, dependencies, triggers and regression rules.

Hybrid event-driven execution can be triggered by committed session events, advancing fictional world time, significant events, or explicit GM request. Real elapsed time does not automatically advance fictional time. Model information propagation: source, recipient, communication channel, time, credibility, misinformation and perspective. An actor cannot act on hidden GM knowledge merely because the simulator can retrieve it.

## Foundations to establish in MVP
- Stable actor/entity identity, typed relationships, time-stamped events with source and explicit canon status.
- Separation of objective truth, subjective belief, rumours and secrets.
- Provenance, dependency tracking and validated reviewable Change Sets.
- World/time/campaign scopes and explicit publication; no simulation worker, scheduling loop, economy or clock automation in MVP.

## Later architecture
Generate candidate consequences using AI interpretation with deterministic constraints and optional probabilistic/system rules. Validate all proposals through domain services. Store consequence tree, cause/dependencies, affected scope, significance, actor perspective, assumptions, rule version and any random result/seed needed for reproducibility. Prevent duplicate processing by recording unique event/actor/trigger identities; bound depth, work and retries; detect cycles and runaway propagation. Link opportunities to quests and unresolved arcs.

Use GM approval initially; configurable narrow authority by actor/event/risk is a later explicit design decision. No autonomous private-content disclosure to players; even approved simulation changes remain GM-only unless published. No simulation job is triggered from an unapproved proposal or mere player report.

What-if scenarios are isolated branches/snapshots with explicit source revisions. No silent canonical writes or publication; promotion requires review and conflict checks. Later acceptance: synthetic actor with goal, rival faction, timed clock and asymmetric information yields traceable proposals, rejects contradictory/unauthorized effects, is idempotent on repeated triggers, and does not change canon until GM approval.
