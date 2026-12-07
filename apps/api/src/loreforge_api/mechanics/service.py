"""Dice roll use cases. The server decides every die; a manual report is only a claim."""

import uuid
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import ColumnElement, select
from sqlalchemy.orm import Session

from loreforge_api.campaigns.models import CharacterAssignment, PlayerCharacter
from loreforge_api.campaigns.policy import (
    CampaignAccess,
    CampaignAction,
    CampaignRole,
    authorize,
)
from loreforge_api.errors import ApiError
from loreforge_api.identity.models import Account
from loreforge_api.mechanics.models import DiceRoll
from loreforge_api.mechanics.rules import RULES_VERSION
from loreforge_api.mechanics.rules.dice import DiceSource, parse, roll
from loreforge_api.mechanics.rules.errors import MechanicsError

MAX_DECLARED = 10_000
LIST_LIMIT = 100


def rule_error(error: MechanicsError) -> ApiError:
    return ApiError(422, error.code, error.message)


def _check_character(
    db: Session, access: CampaignAccess, actor: uuid.UUID, character_id: uuid.UUID | None
) -> None:
    if character_id is None:
        return
    if access.role is CampaignRole.GM:
        exists = db.scalar(
            select(PlayerCharacter.id).where(
                PlayerCharacter.campaign_id == access.campaign.id,
                PlayerCharacter.id == character_id,
            )
        )
        if exists is None:
            raise ApiError(422, "invalid_character", "That character is not in this campaign.")
        return
    assigned = db.scalar(
        select(CharacterAssignment.id).where(
            CharacterAssignment.campaign_id == access.campaign.id,
            CharacterAssignment.character_id == character_id,
            CharacterAssignment.account_id == actor,
            CharacterAssignment.status == "active",
        )
    )
    if assigned is None:  # same answer whether the character exists or not
        raise ApiError(
            403, "character_not_assigned", "You can only roll for a character assigned to you."
        )


def server_roll(
    db: Session,
    access: CampaignAccess,
    actor: uuid.UUID,
    *,
    expression: str,
    character_id: uuid.UUID | None,
    source: DiceSource,
    operation_id: uuid.UUID,
) -> DiceRoll:
    authorize(access, CampaignAction.ROLL_DICE)
    try:
        spec = parse(expression)
    except MechanicsError as error:
        raise rule_error(error) from None
    _check_character(db, access, actor, character_id)
    result = roll(spec, source)
    record = DiceRoll(
        campaign_id=access.campaign.id,
        actor_account_id=actor,
        character_id=character_id,
        kind="server",
        expression=str(spec),
        dice=list(result.dice),
        modifier=result.modifier,
        total=result.total,
        rules_version=RULES_VERSION,
        operation_id=operation_id,
    )
    db.add(record)
    db.flush()
    return record


def manual_report(
    db: Session,
    access: CampaignAccess,
    actor: uuid.UUID,
    *,
    declared_total: int,
    expression: str | None,
    character_id: uuid.UUID | None,
    operation_id: uuid.UUID,
) -> DiceRoll:
    authorize(access, CampaignAction.ROLL_DICE)
    canonical: str | None = None
    modifier = 0
    if expression is not None:
        try:
            spec = parse(expression)
        except MechanicsError as error:
            raise rule_error(error) from None
        low, high = spec.count + spec.modifier, spec.count * spec.sides + spec.modifier
        if not low <= declared_total <= high:
            raise ApiError(
                422, "invalid_declared_total", "The declared total is impossible for those dice."
            )
        canonical, modifier = str(spec), spec.modifier
    elif abs(declared_total) > MAX_DECLARED:
        raise ApiError(422, "invalid_declared_total", "The declared total is out of range.")
    _check_character(db, access, actor, character_id)
    record = DiceRoll(
        campaign_id=access.campaign.id,
        actor_account_id=actor,
        character_id=character_id,
        kind="manual",
        expression=canonical,
        dice=[],
        modifier=modifier,
        total=declared_total,
        rules_version=RULES_VERSION,
        operation_id=operation_id,
    )
    db.add(record)
    db.flush()
    return record


def _visible(access: CampaignAccess, actor: uuid.UUID) -> list[ColumnElement[bool]]:
    where: list[ColumnElement[bool]] = [DiceRoll.campaign_id == access.campaign.id]
    if access.role is not CampaignRole.GM:
        where.append(DiceRoll.actor_account_id == actor)
    return where


def list_rolls(db: Session, access: CampaignAccess, actor: uuid.UUID) -> list[DiceRoll]:
    authorize(access, CampaignAction.VIEW)
    return list(
        db.scalars(
            select(DiceRoll)
            .where(*_visible(access, actor))
            .order_by(DiceRoll.created_at.desc(), DiceRoll.id.desc())
            .limit(LIST_LIMIT)
        )
    )


def get_roll(db: Session, access: CampaignAccess, actor: uuid.UUID, roll_id: uuid.UUID) -> DiceRoll:
    record = db.scalar(select(DiceRoll).where(DiceRoll.id == roll_id, *_visible(access, actor)))
    if record is None:
        raise ApiError(404, "not_found", "The requested resource was not found.")
    return record


type Apply = Callable[[uuid.UUID], DiceRoll]


@dataclass(frozen=True)
class Names:
    accounts: dict[uuid.UUID, str]
    characters: dict[uuid.UUID, str]


def names_for(db: Session, records: list[DiceRoll]) -> Names:
    """Display labels for who rolled and for which character (one query each)."""
    actors = {r.actor_account_id for r in records}
    characters = {r.character_id for r in records if r.character_id is not None}
    accounts = {
        row.id: row.display_name
        for row in db.execute(
            select(Account.id, Account.display_name).where(Account.id.in_(actors))
        )
    }
    names = {
        row.id: row.name
        for row in db.execute(
            select(PlayerCharacter.id, PlayerCharacter.name).where(
                PlayerCharacter.id.in_(characters)
            )
        )
    }
    return Names(accounts, names)
