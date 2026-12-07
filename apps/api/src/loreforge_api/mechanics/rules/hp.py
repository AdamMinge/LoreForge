"""Hit point algebra: 0 <= current <= maximum, temp >= 0; no death is inferred at 0."""

from dataclasses import dataclass

from loreforge_api.mechanics.rules.errors import MechanicsError

MAX_HP = 9999
MAX_AMOUNT = 9999


def _invalid() -> MechanicsError:
    return MechanicsError(
        "invalid_hit_points",
        f"Hit points need 1 <= maximum <= {MAX_HP}, 0 <= current <= maximum and temporary >= 0.",
    )


@dataclass(frozen=True)
class HitPoints:
    current: int
    maximum: int
    temp: int

    def __post_init__(self) -> None:
        if not (
            1 <= self.maximum <= MAX_HP
            and 0 <= self.current <= self.maximum
            and 0 <= self.temp <= MAX_HP
        ):
            raise _invalid()


def _amount(value: int) -> int:
    if not 1 <= value <= MAX_AMOUNT:
        raise MechanicsError("invalid_amount", f"The amount must be between 1 and {MAX_AMOUNT}.")
    return value


def damage(hp: HitPoints, amount: int) -> HitPoints:
    remaining = _amount(amount)
    absorbed = min(hp.temp, remaining)
    remaining -= absorbed
    return HitPoints(max(0, hp.current - remaining), hp.maximum, hp.temp - absorbed)


def heal(hp: HitPoints, amount: int) -> HitPoints:
    return HitPoints(min(hp.maximum, hp.current + _amount(amount)), hp.maximum, hp.temp)


def set_temp(hp: HitPoints, amount: int) -> HitPoints:
    """Temporary hit points do not stack: keep the higher value."""
    return HitPoints(hp.current, hp.maximum, max(hp.temp, _amount(amount)))


def override(
    hp: HitPoints, *, current: int | None, maximum: int | None, temp: int | None
) -> HitPoints:
    """GM override within bounds. An implicit current is clamped to a lowered maximum."""
    new_max = hp.maximum if maximum is None else maximum
    new_current = min(hp.current, new_max) if current is None else current
    return HitPoints(new_current, new_max, hp.temp if temp is None else temp)
