"""Mechanics endpoints: dice for any active member; encounters for the GM only."""

import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field, StrictInt

from loreforge_api.campaigns.routes import Access
from loreforge_api.errors import ApiError
from loreforge_api.mechanics import commands, encounters, service
from loreforge_api.mechanics.models import DiceRoll, Encounter, MechanicalEvent
from loreforge_api.mechanics.rules.dice import DiceSource
from loreforge_api.operations.http import OperationKey, campaign_scope, run_operation
from loreforge_api.schemas import StrictRequest
from loreforge_api.security import CurrentActor, DbSession

router = APIRouter(tags=["mechanics"])


class RollRequest(StrictRequest):
    """Only the expression: the server chooses every die and computes the total."""

    expression: str = Field(min_length=1, max_length=32)
    character_id: uuid.UUID | None = None


class ManualRollRequest(StrictRequest):
    """A physical roll the member reports. Stored and shown as a report, never a server roll."""

    declared_total: StrictInt = Field(ge=-service.MAX_DECLARED, le=service.MAX_DECLARED)
    expression: str | None = Field(default=None, min_length=1, max_length=32)
    character_id: uuid.UUID | None = None


class RollView(BaseModel):
    id: uuid.UUID
    kind: Literal["server", "manual"]
    expression: str | None
    dice: list[int]
    modifier: int
    total: int
    character_id: uuid.UUID | None
    character_name: str | None
    actor_account_id: uuid.UUID
    actor_display_name: str
    rules_version: str
    created_at: datetime


def _views(db: DbSession, records: list[DiceRoll]) -> list[RollView]:
    names = service.names_for(db, records)
    return [_view(r, names) for r in records]


def _view(record: DiceRoll, names: service.Names) -> RollView:
    return RollView(
        id=record.id,
        kind="server" if record.kind == "server" else "manual",
        expression=record.expression,
        dice=list(record.dice),
        modifier=record.modifier,
        total=record.total,
        character_id=record.character_id,
        character_name=names.characters.get(record.character_id) if record.character_id else None,
        actor_account_id=record.actor_account_id,
        actor_display_name=names.accounts.get(record.actor_account_id, "unknown"),
        rules_version=record.rules_version,
        created_at=record.created_at,
    )


def _dice(request: Request) -> DiceSource:
    source: DiceSource = request.app.state.dice
    return source


def _record(
    db: DbSession,
    request: Request,
    response: Response,
    access: Access,
    actor: CurrentActor,
    key: uuid.UUID,
    body: StrictRequest,
    apply: service.Apply,
) -> RollView:
    def render(roll_id: uuid.UUID | None, _new: bool) -> RollView:
        if roll_id is None:  # pragma: no cover - always recorded
            raise ApiError(500, "internal_error", "The operation has no recorded result.")
        # A replay re-reads the stored dice; it never rolls again.
        return _views(db, [service.get_roll(db, access, actor.account_id, roll_id)])[0]

    return run_operation(
        db,
        request,
        response,
        actor=actor.account_id,
        scope=campaign_scope(access),
        key=key,
        body=body,
        result_type="dice_roll",
        status=201,
        apply=lambda operation: apply(operation).id,
        render=render,
    )


@router.post("/campaigns/{campaign_id}/rolls", status_code=201)
def create_roll(
    body: RollRequest,
    request: Request,
    response: Response,
    access: Access,
    actor: CurrentActor,
    db: DbSession,
    key: OperationKey,
) -> RollView:
    return _record(
        db,
        request,
        response,
        access,
        actor,
        key,
        body,
        lambda operation: service.server_roll(
            db,
            access,
            actor.account_id,
            expression=body.expression,
            character_id=body.character_id,
            source=_dice(request),
            operation_id=operation,
        ),
    )


@router.post("/campaigns/{campaign_id}/rolls/manual", status_code=201)
def report_roll(
    body: ManualRollRequest,
    request: Request,
    response: Response,
    access: Access,
    actor: CurrentActor,
    db: DbSession,
    key: OperationKey,
) -> RollView:
    return _record(
        db,
        request,
        response,
        access,
        actor,
        key,
        body,
        lambda operation: service.manual_report(
            db,
            access,
            actor.account_id,
            declared_total=body.declared_total,
            expression=body.expression,
            character_id=body.character_id,
            operation_id=operation,
        ),
    )


@router.get("/campaigns/{campaign_id}/rolls")
def list_rolls(access: Access, actor: CurrentActor, db: DbSession) -> list[RollView]:
    return _views(db, service.list_rolls(db, access, actor.account_id))


# --- encounters (GM only) ---------------------------------------------------------------------


class ParticipantView(BaseModel):
    id: uuid.UUID
    name: str
    character_id: uuid.UUID | None
    initiative: int | None
    initiative_modifier: int
    tie_break: int
    hp_current: int
    hp_max: int
    hp_temp: int


class EncounterView(BaseModel):
    id: uuid.UUID
    name: str
    status: Literal["planned", "active", "ended"]
    round: int
    turn_index: int
    revision: int
    order: list[uuid.UUID]  # computed by the server; empty until every initiative is set
    current_participant_id: uuid.UUID | None
    participants: list[ParticipantView]


class MechanicalEventView(BaseModel):
    id: uuid.UUID
    sequence: int  # the encounter revision this event produced; the log's order
    kind: str
    participant_id: uuid.UUID | None
    actor_account_id: uuid.UUID
    rules_version: str
    inputs: dict[str, Any]
    random: dict[str, Any] | None
    before: dict[str, Any]
    after: dict[str, Any]
    reason: str | None
    recorded_at: datetime


def _encounter_view(db: DbSession, encounter: Encounter) -> EncounterView:
    participants = encounters.participants_of(db, encounter)
    order = encounters.turn_order(participants)
    current = order[encounter.turn_index] if encounter.status == "active" and order else None
    return EncounterView(
        id=encounter.id,
        name=encounter.name,
        status="active"
        if encounter.status == "active"
        else "ended"
        if encounter.status == "ended"
        else "planned",
        round=encounter.round,
        turn_index=encounter.turn_index,
        revision=encounter.revision,
        order=order,
        current_participant_id=current,
        participants=[
            ParticipantView(
                id=p.id,
                name=p.name,
                character_id=p.character_id,
                initiative=p.initiative,
                initiative_modifier=p.initiative_modifier,
                tie_break=p.tie_break,
                hp_current=p.hp_current,
                hp_max=p.hp_max,
                hp_temp=p.hp_temp,
            )
            for p in participants
        ],
    )


def _event_view(event: MechanicalEvent) -> MechanicalEventView:
    return MechanicalEventView(
        id=event.id,
        sequence=event.sequence,
        kind=event.kind,
        participant_id=event.participant_id,
        actor_account_id=event.actor_account_id,
        rules_version=event.rules_version,
        inputs=event.inputs,
        random=event.random,
        before=event.before,
        after=event.after,
        reason=event.reason,
        recorded_at=event.recorded_at,
    )


def _encounter_operation(
    db: DbSession,
    request: Request,
    response: Response,
    access: Access,
    actor: CurrentActor,
    key: uuid.UUID,
    body: StrictRequest,
    status: int,
    apply: Callable[[uuid.UUID], Encounter],
) -> EncounterView:
    def render(encounter_id: uuid.UUID | None, _new: bool) -> EncounterView:
        if encounter_id is None:  # pragma: no cover - always recorded
            raise ApiError(500, "internal_error", "The operation has no recorded result.")
        return _encounter_view(db, encounters.get_encounter(db, access, encounter_id))

    return run_operation(
        db,
        request,
        response,
        actor=actor.account_id,
        scope=campaign_scope(access),
        key=key,
        body=body,
        result_type="encounter",
        status=status,
        apply=lambda operation: apply(operation).id,
        render=render,
    )


@router.post("/campaigns/{campaign_id}/encounters", status_code=201)
def create_encounter(
    body: commands.CreateEncounterRequest,
    request: Request,
    response: Response,
    access: Access,
    actor: CurrentActor,
    db: DbSession,
    key: OperationKey,
) -> EncounterView:
    return _encounter_operation(
        db,
        request,
        response,
        access,
        actor,
        key,
        body,
        201,
        lambda operation: encounters.create_encounter(
            db, access, actor.account_id, body, operation_id=operation
        ),
    )


@router.get("/campaigns/{campaign_id}/encounters/{encounter_id}")
def get_encounter(encounter_id: uuid.UUID, access: Access, db: DbSession) -> EncounterView:
    return _encounter_view(db, encounters.get_encounter(db, access, encounter_id))


@router.get("/campaigns/{campaign_id}/encounters/{encounter_id}/events")
def list_encounter_events(
    encounter_id: uuid.UUID, access: Access, db: DbSession
) -> list[MechanicalEventView]:
    return [_event_view(e) for e in encounters.list_events(db, access, encounter_id)]


@router.post("/campaigns/{campaign_id}/encounters/{encounter_id}/commands")
def run_encounter_command(
    encounter_id: uuid.UUID,
    body: commands.CommandRequest,
    request: Request,
    response: Response,
    access: Access,
    actor: CurrentActor,
    db: DbSession,
    key: OperationKey,
) -> EncounterView:
    """One GM command (initiative, turn, HP, override, end) under an expected revision."""
    return _encounter_operation(
        db,
        request,
        response,
        access,
        actor,
        key,
        body,
        200,
        lambda operation: encounters.run_command(
            db,
            access,
            actor.account_id,
            encounter_id,
            body,
            source=_dice(request),
            operation_id=operation,
        ),
    )
