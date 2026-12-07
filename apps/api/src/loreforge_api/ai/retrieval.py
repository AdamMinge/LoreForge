"""Scoped context retrieval. The campaign comes from the caller's access, never from the
notes or the model; the model is given no tools and cannot widen the scope."""

import re
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from loreforge_api.lore.models import LoreEntry

MAX_TERMS = 200
MAX_ENTRIES = 8
MAX_CONTEXT_CHARS = 8_000
_WORD = re.compile(r"[^\W_]{3,}")  # letters/digits only: nothing tsquery could interpret
_STOP = frozenset(
    """the and for with into from that this was were are his her their they them then
    than but not you she him its our out who has had have will would been being
    nie się jest oraz ale czy jak ten tak dla przez przy przed pod nad jego jej ich był była było
    który która które także tylko""".split()
)


# Polish diacritics are folded on both sides (built-in translate(), no extension needed)
# and terms match by prefix: a cheap stand-in for stemming, so "Wilczej Skale" in the
# notes finds the entry "Wilcza Skała". Precision is traded for recall (ADR-0009).
_FOLD_FROM = "ąćęłńóśźżĄĆĘŁŃÓŚŹŻ"
_FOLD_TO = "acelnoszzACELNOSZZ"
_FOLD = str.maketrans(_FOLD_FROM, _FOLD_TO)


def _prefix(word: str) -> str:
    return word if len(word) <= 4 else word[: max(4, len(word) - 2)]


def search_terms(notes: str) -> list[str]:
    """Distinct folded prefixes of the notes' meaningful words, in order of appearance."""
    seen: dict[str, None] = {}
    for word in _WORD.findall(notes.lower()):
        if word not in _STOP:
            seen.setdefault(_prefix(word.translate(_FOLD)))
        if len(seen) >= MAX_TERMS:
            break
    return list(seen)


def retrieve(db: Session, campaign_id: uuid.UUID, notes: str) -> list[LoreEntry]:
    """Campaign lore entries sharing words with the notes, best match first."""
    terms = search_terms(notes)
    if not terms:
        return []
    query = func.to_tsquery("simple", " | ".join(f"{term}:*" for term in terms))
    text = LoreEntry.title + " " + LoreEntry.summary + " " + LoreEntry.body
    document = func.to_tsvector("simple", func.lower(func.translate(text, _FOLD_FROM, _FOLD_TO)))
    return list(
        db.scalars(
            select(LoreEntry)
            .where(LoreEntry.campaign_id == campaign_id, document.op("@@")(query))
            .order_by(func.ts_rank(document, query).desc(), LoreEntry.id)
            .limit(MAX_ENTRIES)
        )
    )
