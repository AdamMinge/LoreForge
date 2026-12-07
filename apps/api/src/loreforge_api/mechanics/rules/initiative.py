"""Deterministic initiative order and turn/round progression (ADR-0008 convention)."""

from collections.abc import Sequence
from dataclasses import dataclass

from loreforge_api.mechanics.rules.errors import MechanicsError


@dataclass(frozen=True)
class Combatant:
    id: str
    initiative: int | None
    modifier: int
    tie_break: int


def order(combatants: Sequence[Combatant]) -> list[str]:
    """Higher total first; then higher modifier; then lower GM tie-break; then ID."""
    if any(c.initiative is None for c in combatants):
        raise MechanicsError("initiative_missing", "Every participant needs an initiative.")
    ranked = sorted(
        combatants, key=lambda c: (-(c.initiative or 0), -c.modifier, c.tie_break, c.id)
    )
    return [c.id for c in ranked]


def advance(count: int, turn_index: int, round_: int) -> tuple[int, int]:
    """The next (turn_index, round): wraps after the last participant into a new round."""
    if count < 1:
        raise MechanicsError("no_participants", "The encounter has no participants.")
    following = turn_index + 1
    return (0, round_ + 1) if following >= count else (following, round_)
