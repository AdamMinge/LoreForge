"""Validated encounter commands (request DTOs shared by routes and the service).

Each command names only *inputs*. The server computes every resulting value; a client
can never send a resulting HP, order, round or roll.
"""

import uuid
from typing import Annotated, Literal

from pydantic import Field, StrictInt, StringConstraints, field_validator, model_validator

from loreforge_api.mechanics.rules.hp import MAX_AMOUNT, MAX_HP
from loreforge_api.schemas import StrictRequest

MAX_MODIFIER = 30
MAX_INITIATIVE = 100
MAX_TIE_BREAK = 100

# JSON integers only: true, "3" and 2.0 are refused rather than coerced.
Amount = Annotated[StrictInt, Field(ge=1, le=MAX_AMOUNT)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class ParticipantSpec(StrictRequest):
    name: Name
    hp_max: StrictInt = Field(ge=1, le=MAX_HP)
    hp_current: StrictInt | None = Field(default=None, ge=0, le=MAX_HP)  # default: full
    initiative_modifier: StrictInt = Field(default=0, ge=-MAX_MODIFIER, le=MAX_MODIFIER)
    character_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _current_within_max(self) -> ParticipantSpec:
        if self.hp_current is not None and self.hp_current > self.hp_max:
            raise ValueError("hp_current cannot exceed hp_max")
        return self


class CreateEncounterRequest(StrictRequest):
    name: Name
    participants: list[ParticipantSpec] = Field(min_length=1, max_length=50)


class SetInitiative(StrictRequest):
    """``value`` given: a manual initiative. Omitted: the server rolls 1d20 + modifier."""

    type: Literal["set_initiative"]
    participant_id: uuid.UUID
    value: StrictInt | None = Field(default=None, ge=-MAX_INITIATIVE, le=MAX_INITIATIVE)


class SetTieBreak(StrictRequest):
    type: Literal["set_tie_break"]
    participant_id: uuid.UUID
    value: StrictInt = Field(ge=-MAX_TIE_BREAK, le=MAX_TIE_BREAK)


class Start(StrictRequest):
    type: Literal["start"]


class NextTurn(StrictRequest):
    type: Literal["next_turn"]


class End(StrictRequest):
    type: Literal["end"]


class Damage(StrictRequest):
    type: Literal["damage"]
    participant_id: uuid.UUID
    amount: Amount


class Heal(StrictRequest):
    type: Literal["heal"]
    participant_id: uuid.UUID
    amount: Amount


class TempHp(StrictRequest):
    type: Literal["temp_hp"]
    participant_id: uuid.UUID
    amount: Amount


class OverrideHp(StrictRequest):
    """GM correction within bounds; always recorded with its reason."""

    type: Literal["override_hp"]
    participant_id: uuid.UUID
    hp_current: StrictInt | None = Field(default=None, ge=0, le=MAX_HP)
    hp_max: StrictInt | None = Field(default=None, ge=1, le=MAX_HP)
    hp_temp: StrictInt | None = Field(default=None, ge=0, le=MAX_HP)
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("a reason is required")
        return value.strip()

    @model_validator(mode="after")
    def _changes_something(self) -> OverrideHp:
        if self.hp_current is None and self.hp_max is None and self.hp_temp is None:
            raise ValueError("an override must set at least one value")
        return self


Command = Annotated[
    SetInitiative | SetTieBreak | Start | NextTurn | End | Damage | Heal | TempHp | OverrideHp,
    Field(discriminator="type"),
]


class CommandRequest(StrictRequest):
    expected_revision: StrictInt = Field(ge=1)
    command: Command
