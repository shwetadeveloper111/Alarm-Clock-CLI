"""Pure scheduling logic: "when does this alarm ring next?".

Everything takes ``now``/``after`` as an argument instead of reading the
clock, so behaviour (including month/year rollovers) is deterministic in tests.

Times are *naive local wall-clock* datetimes. An alarm for 07:30 therefore
always rings at 07:30 on the wall clock, also on days when daylight-saving time
changes.
"""

from __future__ import annotations

from datetime import datetime, time as dtime, timedelta
from typing import Iterable, Optional

from .models import STATUS_ACTIVE, Alarm


def occurrence_after(
    time_of_day: dtime, days: Iterable[int], after: datetime
) -> datetime:
    """Return the first datetime strictly after ``after`` at ``time_of_day``.

    Args:
        time_of_day: The wall-clock time to hit.
        days: Allowed weekday numbers (Mon=0). Empty means "any day".
        after: Reference moment; the result is always later than this.
    """
    allowed = set(days)
    for offset in range(8):
        day = after.date() + timedelta(days=offset)
        if allowed and day.weekday() not in allowed:
            continue
        candidate = datetime.combine(day, time_of_day)
        if candidate > after:
            return candidate
    raise RuntimeError("unreachable: an occurrence always exists within 8 days")


def next_fire(alarm: Alarm, after: datetime) -> Optional[datetime]:
    """Return when ``alarm`` next rings strictly after ``after`` (or None).

    ``None`` means it will never ring again: disabled, already done/missed, or
    a one-off whose moment has passed.
    """
    if not alarm.enabled or alarm.status != STATUS_ACTIVE:
        return None
    if alarm.fire_at:
        moment = alarm.fire_datetime
        return moment if moment is not None and moment > after else None
    return occurrence_after(alarm.time_of_day, alarm.days, after)


def is_within_grace(due: datetime, now: datetime, grace_seconds: float) -> bool:
    """Return True if an alarm due at ``due`` may still ring at ``now``.

    Alarms that are late by more than ``grace_seconds`` (for example because
    the computer was asleep) are treated as missed instead of ringing hours
    late.
    """
    return (now - due).total_seconds() <= grace_seconds


def format_delta(delta: timedelta) -> str:
    """Format a timedelta compactly: ``45s``, ``14m``, ``2h 5m``, ``1d 3h``.

    Negative values are clamped to ``0s``. Seconds are only shown below one
    minute.
    """
    total = max(0, int(delta.total_seconds()))
    if total < 60:
        return f"{total}s"
    days, rest = divmod(total, 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    parts = [
        f"{value}{unit}"
        for value, unit in ((days, "d"), (hours, "h"), (minutes, "m"))
        if value
    ]
    return " ".join(parts)
