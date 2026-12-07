"""Encounter use cases: GM-only commands, each a version-checked state transition that
writes one append-only MechanicalEvent (inputs, random results, state before/after)."""

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from loreforge_api.campaigns.models import PlayerCharacter
from loreforge_api.campaigns.policy import NOT_FOUND, CampaignAccess, CampaignAction, authorize
from loreforge_api.errors import ApiError
from loreforge_api.mechanics import commands as c
from loreforge_api.mechanics.models import Encounter, EncounterParticipant, MechanicalEvent
from loreforge_api.mechanics.rules import RULES_VERSION
from loreforge_api.mechanics.rules import hp as hp_rules
from loreforge_api.mechanics.rules.dice import DiceSource, DiceSpec, roll
from loreforge_api.mechanics.rules.errors import MechanicsError
from loreforge_api.mechanics.rules.initiative import Combatant, advance, order
from loreforge_api.mechanics.service import rule_error

INITIATIVE_DIE = 20


def revision_conflict() -> ApiError:
    return ApiError(
        409, "revision_conflict", "This encounter was changed by someone else. Reload and retry."
    )


def invalid_state(message: str) -> ApiError:
    return ApiError(409, "invalid_state", message)


def participants_of(db: Session, encounter: Encounter) -> list[EncounterParticipant]:
    return list(
        db.scalars(
            select(EncounterParticipant)
            .where(EncounterParticipant.encounter_id == encounter.id)
            .order_by(EncounterParticipant.id)
        )
    )


def turn_order(participants: list[EncounterParticipant]) -> list[uuid.UUID]:
    """Initiative order, or [] while any initiative is still missing."""
    if any(p.initiative is None for p in participants):
        return []
    combatants = [
        Combatant(str(p.id), p.initiative, p.initiative_modifier, p.tie_break) for p in participants
    ]
    return [uuid.UUID(i) for i in order(combatants)]


def get_encounter(
    db: Session, access: CampaignAccess, encounter_id: uuid.UUID, *, lock: bool = False
) -> Encounter:
    authorize(access, CampaignAction.MANAGE_ENCOUNTERS)
    query = select(Encounter).where(
        Encounter.campaign_id == access.campaign.id, Encounter.id == encounter_id
    )
    found = db.scalars(query.with_for_update(key_share=True) if lock else query).one_or_none()
    if found is None:
        raise NOT_FOUND
    return found


def list_events(
    db: Session, access: CampaignAccess, encounter_id: uuid.UUID
) -> list[MechanicalEvent]:
    encounter = get_encounter(db, access, encounter_id)
    return list(
        db.scalars(
            select(MechanicalEvent)
            .where(MechanicalEvent.encounter_id == encounter.id)
            .order_by(MechanicalEvent.sequence)  # application order, not transaction start
        )
    )


def _hp(p: EncounterParticipant) -> dict[str, int]:
    return {"hp_current": p.hp_current, "hp_max": p.hp_max, "hp_temp": p.hp_temp}


def _progress(e: Encounter) -> dict[str, Any]:
    return {"status": e.status, "round": e.round, "turn_index": e.turn_index}


def _turns(e: Encounter, participants: list[EncounterParticipant]) -> dict[str, Any]:
    """Progress plus the computed order and whose turn it is (reconstructable from the log)."""
    ids = turn_order(participants)
    current = ids[e.turn_index] if e.status == "active" and ids else None
    return {
        **_progress(e),
        "order": [str(i) for i in ids],
        "current_participant_id": str(current) if current else None,
    }


def _snapshot(p: EncounterParticipant) -> dict[str, Any]:
    return {
        "id": str(p.id),
        "name": p.name,
        "character_id": str(p.character_id) if p.character_id else None,
        "initiative_modifier": p.initiative_modifier,
        **_hp(p),
    }


def no_change() -> ApiError:
    return ApiError(422, "no_change", "That command would not change anything.")


def _event(
    db: Session,
    encounter: Encounter,
    actor: uuid.UUID,
    operation_id: uuid.UUID,
    kind: str,
    *,
    inputs: dict[str, Any],
    before: dict[str, Any],
    after: dict[str, Any],
    participant_id: uuid.UUID | None = None,
    random: dict[str, Any] | None = None,
    reason: str | None = None,
) -> None:
    db.add(
        MechanicalEvent(
            campaign_id=encounter.campaign_id,
            encounter_id=encounter.id,
            sequence=encounter.revision,
            participant_id=participant_id,
            kind=kind,
            actor_account_id=actor,
            operation_id=operation_id,
            rules_version=RULES_VERSION,
            inputs=inputs,
            random=random,
            before=before,
            after=after,
            reason=reason,
        )
    )


def create_encounter(
    db: Session,
    access: CampaignAccess,
    actor: uuid.UUID,
    request: c.CreateEncounterRequest,
    *,
    operation_id: uuid.UUID,
) -> Encounter:
    authorize(access, CampaignAction.MANAGE_ENCOUNTERS)
    wanted = {p.character_id for p in request.participants if p.character_id is not None}
    if wanted:
        found = set(
            db.scalars(
                select(PlayerCharacter.id).where(
                    PlayerCharacter.campaign_id == access.campaign.id,
                    PlayerCharacter.id.in_(wanted),
                )
            )
        )
        if found != wanted:
            raise ApiError(422, "invalid_character", "That character is not in this campaign.")
    encounter = Encounter(campaign_id=access.campaign.id, name=request.name)
    db.add(encounter)
    db.flush()
    for spec in request.participants:
        current = spec.hp_max if spec.hp_current is None else spec.hp_current
        db.add(
            EncounterParticipant(
                campaign_id=access.campaign.id,
                encounter_id=encounter.id,
                name=spec.name,
                character_id=spec.character_id,
                initiative=None,
                initiative_modifier=spec.initiative_modifier,
                tie_break=0,
                hp_current=current,
                hp_max=spec.hp_max,
                hp_temp=0,
            )
        )
    db.flush()
    created = participants_of(db, encounter)
    _event(
        db,
        encounter,
        actor,
        operation_id,
        "encounter_created",
        inputs=request.model_dump(mode="json"),
        before={},
        after={**_progress(encounter), "participants": [_snapshot(p) for p in created]},
    )
    db.flush()
    return encounter


def _participant(
    participants: list[EncounterParticipant], participant_id: uuid.UUID
) -> EncounterParticipant:
    for p in participants:
        if p.id == participant_id:
            return p
    raise ApiError(422, "invalid_participant", "That participant is not in this encounter.")


def _rules(call: Any) -> Any:
    try:
        return call()
    except MechanicsError as error:
        raise rule_error(error) from None


def run_command(
    db: Session,
    access: CampaignAccess,
    actor: uuid.UUID,
    encounter_id: uuid.UUID,
    request: c.CommandRequest,
    *,
    source: DiceSource,
    operation_id: uuid.UUID,
) -> Encounter:
    encounter = get_encounter(db, access, encounter_id, lock=True)
    if encounter.revision != request.expected_revision:
        raise revision_conflict()
    if encounter.status == "ended":
        raise invalid_state("This encounter has ended.")
    participants = participants_of(db, encounter)
    cmd = request.command
    # The participant is its own event column; inputs hold only the command's values.
    record: dict[str, Any] = {
        "inputs": cmd.model_dump(mode="json", exclude={"type", "participant_id"})
    }
    before: dict[str, Any]
    kind = cmd.type

    match cmd:
        case c.SetInitiative() | c.SetTieBreak():
            if encounter.status != "planned":
                raise invalid_state("Initiative can only be changed before the encounter starts.")
            target = _participant(participants, cmd.participant_id)
            before = {"initiative": target.initiative, "tie_break": target.tie_break}
            if isinstance(cmd, c.SetTieBreak):
                target.tie_break = cmd.value
            elif cmd.value is not None:
                target.initiative = cmd.value
            else:
                spec = DiceSpec(1, INITIATIVE_DIE, target.initiative_modifier)
                result = roll(spec, source)
                target.initiative = result.total
                record["random"] = {
                    "expression": str(spec),
                    "dice": list(result.dice),
                    "total": result.total,
                }
            record.update(
                participant_id=target.id,
                before=before,
                after={"initiative": target.initiative, "tie_break": target.tie_break},
            )
        case c.Start():
            if encounter.status != "planned":
                raise invalid_state("The encounter has already started.")
            _rules(lambda: order([Combatant(str(p.id), p.initiative, 0, 0) for p in participants]))
            before = _turns(encounter, participants)
            encounter.status, encounter.round, encounter.turn_index = "active", 1, 0
            record.update(before=before, after=_turns(encounter, participants))
        case c.NextTurn():
            if encounter.status != "active":
                raise invalid_state("The encounter is not running.")
            before = _turns(encounter, participants)
            encounter.turn_index, encounter.round = _rules(
                lambda: advance(len(participants), encounter.turn_index, encounter.round)
            )
            record.update(before=before, after=_turns(encounter, participants))
        case c.End():
            before = _turns(encounter, participants)
            encounter.status = "ended"  # from planned too: a cancelled encounter
            record.update(before=before, after=_turns(encounter, participants))
        case c.Damage() | c.Heal() | c.TempHp() | c.OverrideHp():
            target = _participant(participants, cmd.participant_id)
            current = hp_rules.HitPoints(target.hp_current, target.hp_max, target.hp_temp)
            if isinstance(cmd, c.OverrideHp):
                record["reason"] = cmd.reason
                record["inputs"].pop("reason")
                new = _rules(
                    lambda: hp_rules.override(
                        current, current=cmd.hp_current, maximum=cmd.hp_max, temp=cmd.hp_temp
                    )
                )
            else:
                operation = {
                    "damage": hp_rules.damage,
                    "heal": hp_rules.heal,
                    "temp_hp": hp_rules.set_temp,
                }[cmd.type]
                new = _rules(lambda: operation(current, cmd.amount))
            before = _hp(target)
            target.hp_current, target.hp_max, target.hp_temp = new.current, new.maximum, new.temp
            record.update(participant_id=target.id, before=before, after=_hp(target))

    if record["before"] == record["after"] and "random" not in record:
        # Like restoring identical content (ADR-0007): no revision, no event, no 409s
        # for other GM tabs. A rolled initiative is a real event even if equal.
        raise no_change()
    encounter.revision += 1
    _event(db, encounter, actor, operation_id, kind, **record)
    db.flush()
    return encounter
