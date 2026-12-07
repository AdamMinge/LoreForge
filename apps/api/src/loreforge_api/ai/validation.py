"""Server-side validation of model output. The model cannot satisfy these checks by
assertion: quotes must match the notes exactly and references must be in the context
the server itself retrieved."""

import uuid
from dataclasses import dataclass

from pydantic import ValidationError

from loreforge_api.ai.schema import Candidate, Evidence, ExtractionOutput

MAX_RAW_CHARS = 100_000


class OutputInvalid(Exception):
    """The whole output is unusable. Carries a code only, never the output itself."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Rejection:
    index: int
    code: str


@dataclass(frozen=True)
class ValidatedExtraction:
    abstained: bool
    abstain_reason: str | None
    accepted: list[Candidate]
    rejected: list[Rejection]


def _evidence_holds(evidence: Evidence, notes: str) -> bool:
    return evidence.start < evidence.end <= len(notes) and (
        notes[evidence.start : evidence.end] == evidence.quote
    )


def validate_extraction(
    raw: str, notes: str, context_ids: frozenset[uuid.UUID]
) -> ValidatedExtraction:
    if len(raw) > MAX_RAW_CHARS:
        raise OutputInvalid("malformed_json")
    try:
        # JSON mode: strict types, but UUIDs arrive as JSON strings.
        parsed = ExtractionOutput.model_validate_json(raw)
    except ValidationError as error:
        errors = error.errors(include_input=False, include_url=False)
        if any(e["type"] == "json_invalid" for e in errors):
            raise OutputInvalid("malformed_json") from None
        if any("abstain_with_candidates" in e["msg"] for e in errors):
            raise OutputInvalid("abstain_with_candidates") from None
        raise OutputInvalid("schema_invalid") from None

    accepted: list[Candidate] = []
    rejected: list[Rejection] = []
    for index, candidate in enumerate(parsed.candidates):
        if any(entity not in context_ids for entity in candidate.entity_ids):
            rejected.append(Rejection(index, "unsupported_reference"))
            continue
        evidence = [e for e in candidate.evidence if _evidence_holds(e, notes)]
        if not evidence:
            rejected.append(Rejection(index, "no_valid_evidence"))
            continue
        accepted.append(candidate.model_copy(update={"evidence": evidence}))
    return ValidatedExtraction(parsed.abstained, parsed.abstain_reason, accepted, rejected)
