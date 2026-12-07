# ADR-0008: Python mechanics authority, dice, initiative and hit-point conventions

- **Date:** 2026-12-07
- **Status:** Accepted for Phase 0 (P0-05). Rule conventions may be revised by the GM or project owner. Any change gets a new rules version, and recorded outcomes keep the version they were made under.
- **Requirements / decisions:** 06-mechanics (scope, MVP, test requirements); 03-domain permission matrix and PlayerSubmission dice report; 10-acceptance MEC-01, MEC-02; ADR-0007 (operations); roadmap P0-05

## Decision

### Authority

- Python in the API process is the only component that decides shared mechanical results.
- **Rolls and commands carry inputs only.** Request bodies for rolls and encounter commands contain inputs only: an expression, an amount, a participant or a reason. A client never sends a resulting total, a die, an HP value, an order or a round. Every request DTO rejects unknown fields (`extra=forbid`).
- **Randomness.** All randomness goes through a `DiceSource`. Production uses `SystemDice`, the operating-system CSPRNG via `secrets.SystemRandom`, created once per app in `create_app`. Tests replace `app.state.dice` with a scripted source. No configuration setting selects the source.
- **Rules isolation.** The rules live in `loreforge_api/mechanics/rules/`, which is pure code with no I/O, framework or database. They raise `MechanicsError(code, fixed message)`. Persistence and HTTP are separate (`models.py`, `service.py`, `encounters.py`, `routes.py`).
- **Packaging.** Extracting the rules into `packages/python` is deferred until a second runtime (the worker) needs them. This follows 02-architecture's rule against creating empty packages.
- **Rules version.** The version is `core-0.1`. It is stored on every roll and every mechanical event.

### Dice (MEC-01)

- **Grammar:** `[N]dM[±K]`.
  - N is 1–100.
  - M is one of {2, 3, 4, 6, 8, 10, 12, 20, 100}.
  - |K| is at most 1000.
  - The expression is at most 32 characters, case-insensitive, ASCII digits only.
  - Whitespace is allowed only at the ends and around the sign. `"1 0d6"` is refused rather than read as 10d6, because a typo must never become a different permanent roll.

  Anything else, including multi-term expressions, keep/drop and exploding dice, returns `422 invalid_dice_expression` with one fixed message that never echoes the input. Those extended forms are later work.
- **Strict numbers.** Numeric request fields across the mechanics API accept JSON integers only; `true`, `"17"` and `17.0` are refused.
- **Server roll.** `POST …/rolls` with `{expression, character_id?}`. The server stores the canonical expression, every die, the modifier, the total, the actor, the rules version and the operation, in `dice_roll`, which is append-only by trigger.
- **Replay never rerolls.** A replay re-reads the stored row (ADR-0007), so it never calls the dice source again, even after a restart.
- **Manual report.** `POST …/rolls/manual` with `{declared_total, expression?, character_id?}`.
  - It is stored as `kind=manual` with no dice and shown as "reported physical roll".
  - If an expression is given, the declared total must be achievable with it. Otherwise |total| ≤ 10 000.
  - A report never damages anyone or proves a narrative event (03-domain).
- **Who may roll.**
  - Any active member may roll.
  - A player may name only a character actively assigned to them. Otherwise the answer is `403 character_not_assigned`, the same whether or not the character exists.
  - The GM may name any character in the campaign; one outside it gives `422 invalid_character`.
- **Who sees rolls.** The GM sees every roll in the campaign; a player sees only their own. A shared roll feed comes with sessions.
- **Labels.** Every roll is shown with the actor's display name and the character, if any (06-mechanics: "clearly labeled with actor and declared value"). The web form for a physical report is separate from the roll form, so pressing Enter can never make an unintended server roll. Its "dice rolled" field is optional and empty by default.

### Initiative

- **Order** (computed by the server, never sent by a client):
  1. higher total first;
  2. then higher initiative modifier;
  3. then lower GM `tie_break` (−100…100);
  4. then participant ID (stable).
- **Rolled initiative.** The server rolls `1d20 + modifier` when the command omits `value`, and the dice are recorded in the event's `random`.
- **When initiative can change.** Initiative and tie-breaks can change only while the encounter is `planned`. While it is `active` they return `409 invalid_state`, because changing them mid-round would make "current participant" ambiguous. A mid-combat change is a later, explicit GM feature.
- **Turns.** `start` requires every initiative (`422 initiative_missing`) and sets round 1, turn 0. `next_turn` wraps after the last participant into round + 1.
- **Convention note.** This tie-break order is a documented Loreforge convention, not quoted rule text. The GM resolves any other preference through `tie_break`.

### Hit points

- **Invariants:** `1 ≤ max ≤ 9999`, `0 ≤ current ≤ max` and `0 ≤ temp ≤ 9999`, enforced in the rules and by a database CHECK. Amounts are 1–9999.
- **Damage:** temporary HP absorb it first, then current HP, with a floor of 0. Nothing is inferred at 0 HP: no death and no condition (06-mechanics).
- **Healing:** raises current HP up to max, never touches temporary HP, and works from 0.
- **Temporary HP:** they do not stack; the higher of the old and new value is kept.
- **Override:** the GM may set any of current, max or temp within the bounds, with a required non-blank reason (≤ 500 characters). If max is lowered without a new current value, current is clamped to the new max. An explicit out-of-bounds value is `422 invalid_hit_points`.

### Encounters and mechanical events (MEC-02)

- **Routes.**
  - `POST …/encounters` creates an encounter with 1–50 participants.
  - `GET …/encounters/{id}` and `GET …/encounters/{id}/events` read it.
  - `POST …/encounters/{id}/commands` takes `{expected_revision, command}`, a discriminated union of `set_initiative`, `set_tie_break`, `start`, `next_turn`, `damage`, `heal`, `temp_hp`, `override_hp` and `end`.
- **Access.** Every route is GM-only (`encounters.manage`): players get 403 and outsiders 404.
- **Command execution.** Each command:
  1. locks the encounter (`FOR NO KEY UPDATE`);
  2. checks the expected revision (`409 revision_conflict`);
  3. refuses to change an `ended` encounter (`409 invalid_state`);
  4. applies the rule and bumps the revision;
  5. writes exactly one `mechanical_event`, in the same transaction, with `inputs`, `random`, `before`, `after`, `reason`, the actor, the operation and the rules version. The table is append-only by trigger.

  A command that would change nothing returns `422 no_change`. Examples are healing at full HP, an unchanged tie-break, and an override to the current values. Like `nothing_to_restore` (ADR-0007), it writes no event and bumps no revision. A rolled initiative is always an event, even if the total is unchanged.
- **Event order and completeness.**
  - Each event carries `sequence`, the encounter revision it produced, unique per encounter. The log is ordered by `sequence`, because `recorded_at` is the transaction *start* and cannot order overlapping transactions. The database enforces one event per revision.
  - An event's `participant_id` must belong to the event's encounter (composite FK).
  - The `encounter_created` event snapshots every participant: ID, name, character, modifier and starting HP.
  - `start`, `next_turn` and `end` record the computed order and the current participant before and after.
  - So the log alone reconstructs the encounter.
- **Ending.** `end` is allowed from `planned` too, as a cancel.
- **Corrections.** Corrections are new events (`override_hp` with a reason). Existing events are never edited.

## Deferred, with reasons

- **MEC-03 (published encounter summary and own-PC field view):** needs sessions and publication of live state (Phase 3). Until then, players cannot read encounters at all.
- **Rolls only during active sessions** (03-domain): sessions arrive in Phase 1. The probe scopes rolls to the campaign.
- **Conditions, resources, AC, death saves and a licensed rules subset:** not part of the P0-05 exit criterion. They will be added with fixtures once the licensing review (06-mechanics) is recorded.
- **A GM combat-tracker UI:** the probe is proven at the API level; the tracker belongs to the Phase 3 live session screen.
- **Correcting initiative or turn during an active encounter** (06-mechanics MVP: "GM overrides … turn/initiative … with reason"). It is not part of the P0-05 exit criterion. It needs a defined rule for keeping the current participant across a re-sort, and it will be built with the tracker in Phase 3 as reasoned `override_initiative` and `set_turn` commands. Until then a mistaken initiative while active means ending and recreating the encounter, which the log keeps.
- **Pruning operation rows.** `dice_roll.operation_id` and `mechanical_event.operation_id` reference `operation.id`, so operation rows that still have outcomes cannot be pruned. ADR-0007's deferred retention must keep those rows, or detach them first.

## Options considered

- **A client-side dice library with server verification:** rejected. Shared results must not depend on client randomness, and verification still requires the server to know the dice.
- **A rule DSL or declarative rule files:** rejected as premature (06-mechanics). Plain Python functions with fixture tables are enough for this subset.
- **One endpoint per command:** rejected in favour of one `commands` endpoint with a discriminated union. It keeps a single lock, revision, event and operation path and gives one route-inventory entry. The contract still types each command exactly.
