"""P0-05 T1: pure mechanics rules (dice, initiative, hit points), fixture-driven."""

import pytest

from loreforge_api.mechanics.rules.dice import (
    DiceSpec,
    ScriptedDice,
    SystemDice,
    parse,
    roll,
)
from loreforge_api.mechanics.rules.errors import MechanicsError
from loreforge_api.mechanics.rules.hp import HitPoints, damage, heal, override, set_temp
from loreforge_api.mechanics.rules.initiative import Combatant, advance, order

# --- dice grammar ----------------------------------------------------------------------------


def parse_error(text: str) -> MechanicsError:
    with pytest.raises(MechanicsError) as caught:
        parse(text)
    return caught.value


@pytest.mark.parametrize(
    ("text", "spec"),
    [
        ("d20", DiceSpec(1, 20, 0)),
        ("1d20", DiceSpec(1, 20, 0)),
        ("2d6+3", DiceSpec(2, 6, 3)),
        ("  4D8 - 2 ", DiceSpec(4, 8, -2)),
        ("100d100+1000", DiceSpec(100, 100, 1000)),
        ("3d4-1000", DiceSpec(3, 4, -1000)),
        ("1d2", DiceSpec(1, 2, 0)),
        (" 2d6 + 3 ", DiceSpec(2, 6, 3)),
    ],
)
def test_valid_expressions_parse(text: str, spec: DiceSpec) -> None:
    assert parse(text) == spec


@pytest.mark.parametrize(
    "text",
    [
        "",
        "20",
        "d",
        "0d6",  # no dice
        "101d6",  # too many dice
        "1d7",  # not a supported die
        "1d0",
        "1d1",
        "1d20+1001",  # modifier bound
        "1d20++1",
        "1d20+1d6",  # multi-term is later
        "2d6*2",
        "1d20; DROP TABLE",
        "1d20" + " " * 40,  # length bound
        "\u22121d6",  # unicode minus sign
        "1d20+",
        "1d2O",
        "1 0d6",  # whitespace inside a number is not ignored (review #6)
        "1d2 0",
        "\u0661d6",  # Arabic-Indic digit one (review #11: needs re.ASCII)
        "1d\u0662\u0660",
        "\uff11d6",  # fullwidth digit one
    ],
)
def test_invalid_expressions_are_refused_with_a_fixed_message(text: str) -> None:
    with pytest.raises(MechanicsError) as caught:
        parse(text)
    assert caught.value.code == "invalid_dice_expression"
    assert str(caught.value) == str(parse_error("1d7"))  # one fixed message; input never echoed


def test_roll_uses_the_injected_source_deterministically() -> None:
    source = ScriptedDice([3, 5])
    result = roll(DiceSpec(2, 6, 3), source)
    assert (result.dice, result.modifier, result.total) == ((3, 5), 3, 11)
    assert source.requested == [6, 6]


def test_scripted_dice_refuse_impossible_values() -> None:
    with pytest.raises(ValueError):
        roll(DiceSpec(1, 6, 0), ScriptedDice([7]))
    with pytest.raises(ValueError):
        roll(DiceSpec(2, 6, 0), ScriptedDice([1]))  # script exhausted


def test_system_dice_stay_in_range() -> None:
    result = roll(DiceSpec(100, 4, 0), SystemDice())
    assert len(result.dice) == 100
    assert all(1 <= d <= 4 for d in result.dice)
    assert set(result.dice) == {1, 2, 3, 4}  # 100 d4: every face (p of a miss < 1e-11)


# --- initiative ------------------------------------------------------------------------------


def c(cid: str, total: int, modifier: int = 0, tie_break: int = 0) -> Combatant:
    return Combatant(id=cid, initiative=total, modifier=modifier, tie_break=tie_break)


@pytest.mark.parametrize(
    ("combatants", "expected"),
    [
        ([c("a", 10), c("b", 15), c("c", 12)], ["b", "c", "a"]),
        # tie on total -> higher modifier first
        ([c("a", 14, 1), c("b", 14, 3)], ["b", "a"]),
        # tie on total and modifier -> lower GM tie_break first
        ([c("a", 14, 2, tie_break=2), c("b", 14, 2, tie_break=1)], ["b", "a"]),
        # full tie -> stable by id
        ([c("b", 14, 2), c("a", 14, 2)], ["a", "b"]),
        ([c("a", -2), c("b", 0)], ["b", "a"]),
    ],
)
def test_initiative_order_is_deterministic(
    combatants: list[Combatant], expected: list[str]
) -> None:
    assert order(combatants) == expected
    assert order(list(reversed(combatants))) == expected  # input order never matters


def test_order_requires_every_initiative() -> None:
    with pytest.raises(MechanicsError) as caught:
        order([c("a", 3), Combatant(id="b", initiative=None, modifier=0, tie_break=0)])
    assert caught.value.code == "initiative_missing"


@pytest.mark.parametrize(
    ("count", "turn", "round_", "expected"),
    [(3, 0, 1, (1, 1)), (3, 1, 1, (2, 1)), (3, 2, 1, (0, 2)), (1, 0, 4, (0, 5))],
)
def test_turns_advance_and_wrap_into_the_next_round(
    count: int, turn: int, round_: int, expected: tuple[int, int]
) -> None:
    assert advance(count, turn, round_) == expected


def test_advance_needs_participants() -> None:
    with pytest.raises(MechanicsError):
        advance(0, 0, 1)


# --- hit points ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("before", "amount", "after"),
    [
        (HitPoints(10, 20, 0), 3, HitPoints(7, 20, 0)),
        (HitPoints(10, 20, 5), 3, HitPoints(10, 20, 2)),  # temp absorbs first
        (HitPoints(10, 20, 5), 8, HitPoints(7, 20, 0)),  # overflow into current
        (HitPoints(4, 20, 0), 9, HitPoints(0, 20, 0)),  # floor at 0, no death inferred
        (HitPoints(0, 20, 0), 5, HitPoints(0, 20, 0)),
    ],
)
def test_damage(before: HitPoints, amount: int, after: HitPoints) -> None:
    assert damage(before, amount) == after


@pytest.mark.parametrize(
    ("before", "amount", "after"),
    [
        (HitPoints(10, 20, 0), 5, HitPoints(15, 20, 0)),
        (HitPoints(18, 20, 3), 5, HitPoints(20, 20, 3)),  # capped at max, temp untouched
        (HitPoints(0, 20, 0), 1, HitPoints(1, 20, 0)),  # healing from 0 works
    ],
)
def test_heal(before: HitPoints, amount: int, after: HitPoints) -> None:
    assert heal(before, amount) == after


def test_temporary_hit_points_do_not_stack() -> None:
    assert set_temp(HitPoints(5, 20, 4), 6) == HitPoints(5, 20, 6)
    assert set_temp(HitPoints(5, 20, 6), 4) == HitPoints(5, 20, 6)


@pytest.mark.parametrize("amount", [0, -1, 10_000])
def test_amounts_are_bounded(amount: int) -> None:
    for operation in (damage, heal, set_temp):
        with pytest.raises(MechanicsError) as caught:
            operation(HitPoints(5, 20, 0), amount)
        assert caught.value.code == "invalid_amount"


def test_override_sets_any_valid_state_and_rejects_invalid_ones() -> None:
    assert override(HitPoints(5, 20, 0), current=25, maximum=30, temp=2) == HitPoints(25, 30, 2)
    assert override(HitPoints(5, 20, 0), current=None, maximum=4, temp=None) == HitPoints(4, 4, 0)
    for bad in ({"current": -1}, {"maximum": 0}, {"temp": -1}, {"current": 31, "maximum": 30}):
        args = {"current": None, "maximum": None, "temp": None, **bad}
        with pytest.raises(MechanicsError) as caught:
            override(HitPoints(5, 20, 0), **args)
        assert caught.value.code == "invalid_hit_points"


def test_hit_points_validate_on_construction() -> None:
    for bad in ((21, 20, 0), (-1, 20, 0), (5, 0, 0), (5, 20, -1), (5, 10_000, 0)):
        with pytest.raises(MechanicsError):
            HitPoints(*bad)
