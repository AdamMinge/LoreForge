"""Bounded dice grammar ``NdM±K`` and server-side rolling with an injectable source."""

import re
import secrets
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Protocol

from loreforge_api.mechanics.rules.errors import MechanicsError

MAX_LENGTH = 32
MAX_DICE = 100
MAX_MODIFIER = 1000
DIE_SIZES = frozenset({2, 3, 4, 6, 8, 10, 12, 20, 100})
# Whitespace only at the ends and around the sign: "1 0d6" is a typo, not 10d6.
_GRAMMAR = re.compile(
    r"\s*(\d{0,3})d(\d{1,4})\s*(?:([+-])\s*(\d{1,4}))?\s*", re.IGNORECASE | re.ASCII
)


@dataclass(frozen=True)
class DiceSpec:
    count: int
    sides: int
    modifier: int

    def __str__(self) -> str:
        sign = f"{self.modifier:+d}" if self.modifier else ""
        return f"{self.count}d{self.sides}{sign}"


@dataclass(frozen=True)
class RollResult:
    spec: DiceSpec
    dice: tuple[int, ...]
    modifier: int
    total: int


def invalid_expression() -> MechanicsError:
    return MechanicsError(
        "invalid_dice_expression",
        "Use a dice expression like 1d20, 2d6+3 or 4d8-2 "
        "(1-100 dice of d2, d3, d4, d6, d8, d10, d12, d20 or d100; modifier up to 1000).",
    )


def parse(text: str) -> DiceSpec:
    if len(text) > MAX_LENGTH:
        raise invalid_expression()
    match = _GRAMMAR.fullmatch(text)
    if match is None:
        raise invalid_expression()
    count = int(match[1]) if match[1] else 1
    sides = int(match[2])
    modifier = int(match[4]) * (-1 if match[3] == "-" else 1) if match[3] else 0
    if not 1 <= count <= MAX_DICE or sides not in DIE_SIZES or abs(modifier) > MAX_MODIFIER:
        raise invalid_expression()
    return DiceSpec(count, sides, modifier)


class DiceSource(Protocol):
    def die(self, sides: int) -> int:
        """A uniformly random integer in 1..sides."""
        ...


class SystemDice:
    """Production source: the operating system CSPRNG."""

    def __init__(self) -> None:
        self._random = secrets.SystemRandom()

    def die(self, sides: int) -> int:
        return self._random.randint(1, sides)


@dataclass
class ScriptedDice:
    """Deterministic test source: returns the scripted faces in order."""

    faces: Iterable[int]
    requested: list[int] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._faces = iter(self.faces)

    def die(self, sides: int) -> int:
        self.requested.append(sides)
        face = next(self._faces, None)
        if face is None or not 1 <= face <= sides:
            raise ValueError(f"scripted face {face!r} impossible for d{sides}")
        return face


def roll(spec: DiceSpec, source: DiceSource) -> RollResult:
    dice = tuple(source.die(spec.sides) for _ in range(spec.count))
    return RollResult(spec, dice, spec.modifier, sum(dice) + spec.modifier)
