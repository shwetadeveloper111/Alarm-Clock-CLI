"""Pure parsing helpers for user-typed times, durations and repeat rules.

Nothing here touches the clock or the filesystem, which keeps it trivial to
test. All failures raise :class:`~alarmclock.errors.AlarmError` with a message
that tells the user what formats are accepted.
"""

from __future__ import annotations

import re
from datetime import timedelta
from typing import List, Tuple

from .errors import AlarmError
from .models import WEEKDAY_NAMES

_TIME_RE = re.compile(r"^(\d{1,2})(?::(\d{2}))?\s*([ap]m)?$", re.IGNORECASE)
_DURATION_RE = re.compile(r"^(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?$")

_FULL_DAY_NAMES = (
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
)
_DAY_LOOKUP = {name: i for i, name in enumerate(WEEKDAY_NAMES)}
_DAY_LOOKUP.update({name: i for i, name in enumerate(_FULL_DAY_NAMES)})

WEEKDAYS = [0, 1, 2, 3, 4]
WEEKENDS = [5, 6]
EVERY_DAY = [0, 1, 2, 3, 4, 5, 6]


def parse_time(text: str) -> Tuple[int, int]:
    """Parse a clock time into ``(hour, minute)`` in 24-hour form.

    Accepted: ``07:30``, ``7:30``, ``19:30``, ``7:30pm``, ``7:30 PM``, ``7pm``.
    A bare ``7`` is rejected as ambiguous (AM or PM?). ``12am`` is midnight and
    ``12pm`` is noon.
    """
    match = _TIME_RE.match(text.strip())
    bad = AlarmError(
        f"Invalid time {text!r}. Use e.g. 07:30, 19:30, 7:30pm or 7pm."
    )
    if not match:
        raise bad
    hour = int(match.group(1))
    minute = int(match.group(2)) if match.group(2) is not None else 0
    suffix = match.group(3).lower() if match.group(3) else None
    if minute > 59:
        raise bad
    if suffix:
        if not 1 <= hour <= 12:
            raise bad
        hour = hour % 12 + (12 if suffix == "pm" else 0)
    else:
        if match.group(2) is None:
            raise AlarmError(
                f"Ambiguous time {text!r}: add minutes (7:00) or am/pm (7am)."
            )
        if hour > 23:
            raise bad
    return hour, minute


def parse_duration(text: str, bare_minutes: bool = False) -> timedelta:
    """Parse durations such as ``90s``, ``10m``, ``1h30m`` into a timedelta.

    Args:
        text: User input; whitespace and case are ignored.
        bare_minutes: If True a plain number (``"10"``) means minutes.

    Raises:
        AlarmError: if the text is malformed or the duration is zero.
    """
    cleaned = re.sub(r"\s+", "", text.lower())
    if bare_minutes and cleaned.isdigit():
        cleaned += "m"
    match = _DURATION_RE.match(cleaned)
    if not cleaned or not match:
        raise AlarmError(
            f"Invalid duration {text!r}. Use e.g. 90s, 10m or 1h30m."
        )
    hours, minutes, seconds = (int(g) if g else 0 for g in match.groups())
    result = timedelta(hours=hours, minutes=minutes, seconds=seconds)
    if result <= timedelta(0):
        raise AlarmError("Duration must be greater than zero.")
    return result


def _day_index(token: str, original: str) -> int:
    """Return the weekday number for a day name token, or raise AlarmError."""
    try:
        return _DAY_LOOKUP[token]
    except KeyError:
        raise AlarmError(
            f"Invalid repeat rule {original!r}. Use once, daily, weekdays, "
            "weekends or days like mon,wed,fri / mon-fri."
        )


def parse_days(text: str) -> List[int]:
    """Parse a repeat rule into a sorted list of weekday numbers (Mon=0).

    ``once`` yields an empty list. Keywords: ``daily``, ``weekdays``,
    ``weekends``. Otherwise a comma list of day names and/or ranges is accepted
    (``mon,wed,fri``, ``mon-fri``, ``fri-mon`` wraps around the weekend).
    """
    rule = text.strip().lower()
    if rule in ("once", ""):
        return []
    if rule in ("daily", "everyday", "every-day"):
        return list(EVERY_DAY)
    if rule == "weekdays":
        return list(WEEKDAYS)
    if rule == "weekends":
        return list(WEEKENDS)
    days = set()
    for part in rule.split(","):
        part = part.strip()
        if "-" in part:
            start_s, _, end_s = part.partition("-")
            start, end = _day_index(start_s.strip(), text), _day_index(end_s.strip(), text)
            day = start
            days.add(day)
            while day != end:
                day = (day + 1) % 7
                days.add(day)
        else:
            days.add(_day_index(part, text))
    return sorted(days)


def format_days(days: List[int]) -> str:
    """Render weekday numbers as ``once``/``daily``/``weekdays``/``mon,wed``."""
    ordered = sorted(set(days))
    if not ordered:
        return "once"
    if ordered == EVERY_DAY:
        return "daily"
    if ordered == WEEKDAYS:
        return "weekdays"
    if ordered == WEEKENDS:
        return "weekends"
    return ",".join(WEEKDAY_NAMES[d] for d in ordered)
