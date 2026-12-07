"""Versioned output schema for debrief extraction. It has no action, visibility or
publication fields at all: a model cannot ask for anything but candidates."""

import uuid
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    model_validator,
)

SCHEMA_VERSION = "extraction/1"
MAX_CANDIDATES = 20


def _storable(value: str) -> str:
    # PostgreSQL text and JSONB cannot hold NUL: refuse it here, as invalid output, rather
    # than fail later while recording the job (review finding: the job was stranded).
    if "\x00" in value:
        raise ValueError("nul_character")
    return value


Text = Annotated[str, AfterValidator(_storable)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Evidence(_Strict):
    start: StrictInt = Field(ge=0)
    end: StrictInt = Field(ge=0)
    quote: Text = Field(min_length=1, max_length=300)


class Candidate(_Strict):
    kind: Literal["event", "state_change"]
    summary: Text = Field(min_length=1, max_length=500)
    entity_ids: list[uuid.UUID] = Field(default_factory=list, max_length=10)
    evidence: list[Evidence] = Field(min_length=1, max_length=5)
    confidence: Literal["high", "medium", "low"]
    uncertainty: Text | None = Field(default=None, max_length=300)


class ExtractionOutput(_Strict):
    abstained: StrictBool
    abstain_reason: Text | None = Field(default=None, max_length=300)
    candidates: list[Candidate] = Field(default_factory=list, max_length=MAX_CANDIDATES)

    @model_validator(mode="after")
    def _abstention_has_no_candidates(self) -> ExtractionOutput:
        if self.abstained and self.candidates:
            raise ValueError("abstain_with_candidates")
        return self


def json_schema() -> dict[str, object]:
    """The schema text given to the provider (it is also enforced here, independently)."""
    return ExtractionOutput.model_json_schema()
