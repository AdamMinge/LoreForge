"""Server-side validation of model output. The model cannot satisfy these checks by
assertion: quotes must match the notes exactly and references must be in the context
the server itself retrieved."""

import re
import unicodedata
import uuid
from dataclasses import dataclass

from pydantic import ValidationError

from loreforge_api.ai.schema import Candidate, Evidence, ExtractionOutput

MAX_RAW_CHARS = 100_000
# A quote must carry some meaning of its own: a lone name or a letter proves nothing.
MIN_QUOTE_CHARS = 12
MIN_QUOTE_WORDS = 2
_WORDS = re.compile(r"[^\W_]+")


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


def _anchored(evidence: Evidence, notes: str) -> Evidence | None:
    """The evidence as an exact span of the notes, or None.

    Offsets are Python code points into the (NFC) notes. The model sees the notes
    JSON-escaped, so its offsets are treated as hints: a quote found exactly once in the
    notes is re-anchored by the server; an ambiguous one is never guessed.
    """
    quote = unicodedata.normalize("NFC", evidence.quote)
    if len(quote.strip()) < MIN_QUOTE_CHARS or len(_WORDS.findall(quote)) < MIN_QUOTE_WORDS:
        return None
    start, end = evidence.start, evidence.end
    if not (start < end <= len(notes) and notes[start:end] == quote):
        start = notes.find(quote)
        if start < 0 or notes.find(quote, start + 1) >= 0:
            return None
        end = start + len(quote)
    return Evidence(start=start, end=end, quote=quote)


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
        evidence = [e for e in (_anchored(e, notes) for e in candidate.evidence) if e]
        if not evidence:
            rejected.append(Rejection(index, "no_valid_evidence"))
            continue
        accepted.append(candidate.model_copy(update={"evidence": evidence}))
    return ValidatedExtraction(parsed.abstained, parsed.abstain_reason, accepted, rejected)
