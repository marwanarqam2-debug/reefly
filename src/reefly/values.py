"""Shared value validation and formatting helpers.

Every domain module validates through these helpers so error codes and
messages stay consistent. Money is always integer USD cents; dates are
ISO ``YYYY-MM-DD``; timestamps are UTC ISO-8601 with a ``Z`` suffix.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

from reefly.errors import ConflictError, ValidationError

CODE_RE = re.compile(r"^[A-Z][A-Z0-9_-]{1,31}$")
MONEY_RE = re.compile(r"^-?\d+(\.\d{1,2})?$")


def now_iso() -> str:
    """Current UTC timestamp, second precision, ``Z`` suffix."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def today_iso() -> str:
    return date.today().isoformat()


def require_actor(actor: str | None) -> str:
    """Mutations need a named actor for the audit trail."""
    if actor is None or not actor.strip():
        raise ValidationError(
            "an actor is required for changes; pass --actor or set REEFLY_ACTOR",
            code="actor_required",
        )
    actor = actor.strip()
    if len(actor) > 80:
        raise ValidationError("actor name is too long (max 80 characters)")
    return actor


def validate_code(value: str, field: str = "code") -> str:
    value = value.strip().upper()
    if not CODE_RE.match(value):
        raise ValidationError(
            f"{field} must be 2-32 chars: a letter, then letters, digits, "
            f"'_' or '-'; got {value!r}",
            code="invalid_code",
        )
    return value


def validate_text(value: str, field: str, *, max_len: int = 200) -> str:
    value = value.strip()
    if not value:
        raise ValidationError(f"{field} must not be empty", code="empty_text")
    if len(value) > max_len:
        raise ValidationError(f"{field} is too long (max {max_len} characters)")
    return value


def optional_text(value: str | None, field: str, *, max_len: int = 500) -> str:
    if value is None:
        return ""
    value = value.strip()
    if len(value) > max_len:
        raise ValidationError(f"{field} is too long (max {max_len} characters)")
    return value


def validate_choice(value: str, choices: tuple[str, ...], field: str) -> str:
    value = value.strip().lower()
    if value not in choices:
        raise ValidationError(
            f"{field} must be one of {', '.join(choices)}; got {value!r}",
            code="invalid_choice",
        )
    return value


def validate_int(
    value: int, field: str, *, minimum: int | None = None, maximum: int | None = None
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{field} must be an integer", code="invalid_number")
    if minimum is not None and value < minimum:
        raise ValidationError(f"{field} must be at least {minimum}; got {value}")
    if maximum is not None and value > maximum:
        raise ValidationError(f"{field} must be at most {maximum}; got {value}")
    return value


def validate_float(
    value: float,
    field: str,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValidationError(f"{field} must be a number", code="invalid_number")
    result = float(value)
    if result != result or result in (float("inf"), float("-inf")):
        raise ValidationError(f"{field} must be a finite number")
    if minimum is not None and result < minimum:
        raise ValidationError(f"{field} must be at least {minimum}; got {result}")
    if maximum is not None and result > maximum:
        raise ValidationError(f"{field} must be at most {maximum}; got {result}")
    return result


def validate_range(
    low: float, high: float, field: str, *, allow_equal: bool = False
) -> tuple[float, float]:
    if low > high or (low == high and not allow_equal):
        raise ValidationError(
            f"{field} range is empty or reversed: {low}..{high}",
            code="invalid_range",
        )
    return low, high


def parse_date(value: str, field: str = "date") -> str:
    try:
        parsed = date.fromisoformat(value.strip())
    except ValueError:
        raise ValidationError(
            f"{field} must be an ISO date (YYYY-MM-DD); got {value!r}",
            code="invalid_date",
        ) from None
    return parsed.isoformat()


def date_or_today(value: str | None, field: str) -> str:
    """Validate an optional ISO date, defaulting to today when omitted.

    This is the one shared implementation for the ``on`` / ``as_of``
    style parameters every domain module accepts; modules must not
    redefine it locally.
    """
    return parse_date(value, field) if value else today_iso()


def add_days(day: str, days: int) -> str:
    """ISO date ``days`` after ``day`` (negative moves backwards)."""
    return (date.fromisoformat(day) + timedelta(days=days)).isoformat()


def days_between(start: str, end: str) -> int:
    """Whole days from ``start`` to ``end`` (negative if end is earlier)."""
    return (date.fromisoformat(end) - date.fromisoformat(start)).days


def require_not_before(day: str, floor: str, field: str, floor_name: str) -> None:
    """Refuse a date that precedes a floor date it must follow."""
    if day < floor:
        raise ValidationError(
            f"{field} {day} is before {floor_name} {floor}",
            code="date_order",
        )


def parse_money_cents(value: str, field: str = "amount") -> int:
    """Parse a decimal USD amount like ``12.50`` into integer cents."""
    text = value.strip().replace(",", "")
    if not MONEY_RE.match(text):
        raise ValidationError(
            f"{field} must be a USD amount like 12.50; got {value!r}",
            code="invalid_money",
        )
    negative = text.startswith("-")
    text = text.lstrip("-")
    whole, _, frac = text.partition(".")
    cents = int(whole) * 100 + int((frac + "00")[:2])
    return -cents if negative else cents


def optional_money_cents(value: str | int | None, field: str) -> int:
    """Optional non-negative money: None is zero, strings parse.

    The one shared implementation for the ``*_cost`` parameters
    several domain modules accept; modules must not redefine it
    locally (collection and transport each carried a copy until
    the 1.6.1 cleanup).
    """
    if value is None:
        return 0
    cents = parse_money_cents(value, field) if isinstance(value, str) else value
    return validate_int(cents, field, minimum=0)


def format_money(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return f"{sign}${cents // 100:,}.{cents % 100:02d}"


def percent(part: float, whole: float) -> float:
    if whole == 0:
        return 0.0
    return round(100.0 * part / whole, 1)


def median(values: list[int]) -> float | None:
    """Median of a list of day counts; None when there is no data."""
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return float(ordered[middle])
    return (ordered[middle - 1] + ordered[middle]) / 2


TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def parse_time_minutes(value: str, field: str = "time") -> int:
    """Parse an ``HH:MM`` 24-hour time into minutes after midnight."""
    match = TIME_RE.match(value.strip())
    if match is None:
        raise ValidationError(
            f"{field} must be a 24-hour time (HH:MM); got {value!r}",
            code="invalid_time",
        )
    return int(match.group(1)) * 60 + int(match.group(2))


def format_minutes(minutes: int) -> str:
    """Render minutes after midnight back as ``HH:MM``."""
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def add_months(day: str, months: int) -> str:
    """Add calendar months to an ISO date, clamping the day of month."""
    parsed = date.fromisoformat(day)
    total = (parsed.year * 12 + parsed.month - 1) + months
    year, month = divmod(total, 12)
    month += 1
    # Last day of the target month.
    if month == 12:
        next_month = date(year + 1, 1, 1)
    else:
        next_month = date(year, month + 1, 1)
    last_day = (next_month - date(year, month, 1)).days
    return date(year, month, min(parsed.day, last_day)).isoformat()


# -- equipment status transitions ---------------------------------------------
#
# The life-support equipment modules (alkalinity, ozone, power,
# rodi, skimmer, uv) share one manual status machine: running and
# standby swap freely, either can enter maintenance, maintenance
# returns to standby, anything can decommission, and a fault
# status (degraded, tripped) can only decommission by hand --
# recovery goes through the module's corrective gates, never a
# bare status flip. The map and its guard live here once; modules
# name their fault statuses and recovery hints.


def equipment_manual_moves(
    fault_statuses: tuple[str, ...],
) -> dict[str, tuple[str, ...]]:
    """Manual status moves for life-support equipment."""
    moves: dict[str, tuple[str, ...]] = {
        "standby": ("running", "maintenance", "decommissioned"),
        "running": ("standby", "maintenance", "decommissioned"),
        "maintenance": ("standby", "decommissioned"),
        "decommissioned": (),
    }
    for fault in fault_statuses:
        moves[fault] = ("decommissioned",)
    return moves


def guard_manual_move(
    entity: str,
    code: str,
    current: str,
    target: str,
    moves: dict[str, tuple[str, ...]],
    *,
    fault_hints: dict[str, str] | None = None,
) -> None:
    """Refuse an unchanged or non-manual equipment status move."""
    if target == current:
        raise ConflictError(
            f"{entity} {code} is already {target}",
            code="status_unchanged",
        )
    if target not in moves.get(current, ()):
        hint = (fault_hints or {}).get(current, "")
        raise ConflictError(
            f"a {current} {entity} cannot move to {target} directly{hint}",
            code="status_move_refused",
        )
