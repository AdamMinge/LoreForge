# P0-05: Python mechanics probe (implementation plan)

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Prove that Python is the sole authority for shared mechanical results:
- dice are rolled by the server with a trusted RNG and persisted, and a replay never rerolls
- a manual or physical roll is a labelled report, never a server roll
- initiative ordering is deterministic, including ties
- HP algebra is defined and fixture-tested
- every encounter transition is a version-checked, idempotent operation that writes an append-only mechanical event with state before and after
- players cannot apply GM commands
- the generated TypeScript contract matches the server

**Architecture:** The pure rules code goes in `loreforge_api/mechanics/rules/`. It has no FastAPI, SQLAlchemy or I/O; randomness comes through an injected `DiceSource` and determinism through fixtures. Persistence and HTTP go in `mechanics/models.py`, `service.py` and `routes.py`, which reuse `run_operation` (ADR-0007), the `Access` policy (ADR-0004) and the audit log. Following 02-architecture's "do not create empty packages", rules stay inside the API package for now. Extracting them to `packages/python` is a Phase 1 decision once a second consumer (the worker) needs them.

**Spec:**
- 06-mechanics (MVP, test requirements)
- 03-domain (permission matrix rows "Start/end encounter … override" and "Request/report roll"; PlayerSubmission dice report)
- 10-acceptance MEC-01, MEC-02 (MEC-03, the published encounter summary, needs sessions and publication of live state; deferred to Phase 3, see below)
- roadmap P0-05

## Global constraints

- Server RNG: `secrets.SystemRandom()` in production; tests inject a deterministic `DiceSource`. A client-supplied total is never accepted as a server roll.
- No proprietary rule text or datasets. The probe implements only generic dice, HP and initiative arithmetic, with conventions documented in ADR-0008.
- No death or narrative inference from 0 HP (06-mechanics).
- Rules version label: `core-0.1`, recorded on every roll and mechanical event.

## Decisions (reversible defaults, recorded in ADR-0008)

| Topic | Default |
|---|---|
| Dice grammar | `^\s*(\d{0,3})d(\d{1,4})\s*([+-]\s*\d{1,4})?\s*$`, case-insensitive. N 1–100 (empty means 1); M one of {2,3,4,6,8,10,12,20,100}; modifier ≤ 1000 in absolute value; at most 32 characters. Anything else returns 422 `invalid_dice_expression` with a fixed message. Multi-term expressions, keep/drop and exploding dice are later. |
| Roll record | `dice_roll`, append-only: `campaign_id`, `actor_account_id`, `character_id?`, `kind` (`server` or `manual`), `expression?`, `dice int[]` (empty for manual), `modifier`, `total`, `rules_version`, `operation_id`, `created_at`. A manual report stores `declared_total` as the total, with `kind=manual`, and the UI labels it "reported by <actor>". |
| Roll visibility | The GM sees every roll in the campaign; a player sees their own rolls. There is no shared roll feed until sessions exist. |
| Who may roll | Any active member. `character_id` is optional; a player may name only a character assigned to them (otherwise 403 `character_not_assigned`), and the GM may name any campaign character. |
| Sessions | 03-domain restricts rolls to active sessions, but sessions arrive in Phase 1, so the probe scopes rolls to the campaign. This is recorded as a known gap. |
| Initiative order | Descending total; tie → higher initiative modifier; tie → the GM's explicit `tie_break` integer (lower goes first); final tie → participant ID (stable). The order is recomputed by the server, never sent by the client. |
| HP algebra | `0 ≤ current ≤ max`, `temp ≥ 0`, `max` 1–9999, amounts 1–9999. Damage reduces temp first, then current, with a floor of 0. Healing raises current up to max and never temp, and healing at 0 works. Setting temp HP keeps the higher of the old and new values (no stacking). Overrides set any field within bounds and require a non-empty `reason` (≤ 500 characters). |
| Encounter | `encounter` (`campaign_id`, `name`, `status` `planned`/`active`/`ended`, `round`, `turn_index`, `revision`) plus `encounter_participant` (`name`, `character_id?`, `initiative?`, `initiative_modifier`, `tie_break`, `hp_current`, `hp_max`, `hp_temp`). All commands are GM-only and take `expected_revision` and `Operation-Id`: create (with participants), set initiative (manual value or a server roll `1d20+mod`), start (requires every initiative), next turn (wraps and increments the round), apply damage, heal, set temp, override, end. |
| Mechanical event | `mechanical_event`, append-only: `encounter_id`, `kind`, `actor`, `operation_id`, `rules_version`, `inputs` jsonb, `random` jsonb (the dice), `before` jsonb, `after` jsonb, `reason?`, `recorded_at`. Written in the same transaction as the state change. The REL-04 counterpart: the GM can list events. |
| Correction | A correction is an override with a reason. It writes a new event; earlier events are never edited. |

## Tasks

- [x] **T1 Pure rules + fixtures:** `mechanics/rules/dice.py` (`parse(expr) -> DiceSpec`, `roll(spec, source) -> RollResult`, `DiceSource` protocol, `SystemDice`, `ScriptedDice`), `initiative.py` (`order(participants) -> list[id]`, `advance(order, turn_index, round) -> (turn_index, round)`) and `hp.py` (`damage`, `heal`, `set_temp`, `override`, returning a new `HitPoints` and raising `MechanicsError` on invalid input). Unit tests: grammar valid/invalid/bounds table, a deterministic roll fixture, the RNG range property, the tie-break table, round wrap and HP algebra tables, including boundaries.
- [x] **T2 Server rolls (MEC-01):** migration 0005 (`dice_roll` with an append-only trigger); `POST /campaigns/{cid}/rolls` (`{expression, character_id?}`), `POST …/rolls/manual` (`{declared_total, expression?, character_id?}`) and `GET …/rolls`. Tests:
  - the server rolls with injected dice
  - a replay returns the stored dice and does not call the source again
  - a client `total` field is rejected (`extra=forbid`)
  - invalid expressions return 422
  - a manual roll is labelled
  - visibility (player own / GM all)
  - a foreign character gives 403
  - an outsider gets 404 and a revoked member 404
- [x] **T3 Encounter + mechanical events (MEC-02):** migration 0006 (encounter, participant, `mechanical_event` append-only) and the GM command endpoints. Tests:
  - fixture-driven initiative order with ties
  - turn and round progression
  - damage, heal and temp through the API with before/after events
  - an override without a reason gives 422
  - a stale `expected_revision` gives 409 and changes nothing
  - an initiative-roll replay does not reroll
  - every GM command returns 403 for a player and 404 for an outsider, with no event or state change
  - players cannot read encounters (no published summary yet)
- [x] **T4 Web + contracts:** a dice panel on the campaign page for any member (expression, Roll / Report physical roll, own history showing the dice and a "reported" label). A minimal GM encounter tracker is not built; the probe is API-level, and the tracker belongs to Phase 3. Vitest coverage: the server result is shown, a manual roll is labelled, and the client never sends a total for a server roll. Contracts are regenerated and checked. The e2e test covers a player server roll plus a GM viewing it.
- [x] **T5 Review + evidence:** ADR-0008 (mechanics authority, dice grammar, initiative and HP conventions, rules version), an independent review, `evidence/P0-05.md`, and progress updates.

## Review focus

- A replay must return the stored dice even after a server restart (no reroll).
- A client trying to smuggle a result: extra fields, `kind=server` on the manual route, or huge N or M.
- Concurrent GM commands on one encounter: exactly one wins and the other gets 409.
- HP at the boundaries: damage on 0 HP, healing above max, temp HP replace versus stack.
- A player naming another player's character on a roll.
