"""Operations on stored alarms (create, edit, remove, enable, ...).

These functions contain the business rules but do no printing, so both the
one-shot CLI and the interactive shell can share them. Each one performs a
single read-modify-write through :meth:`Store.update`.
"""

from __future__ import annotations

from datetime import datetime
from typing import List, Optional, Tuple

from .errors import AlarmError
from .models import (
    DEFAULT_SNOOZE_MINUTES,
    MAX_SNOOZE_MINUTES,
    STATUS_ACTIVE,
    Alarm,
)
from .schedule import next_fire, occurrence_after
from .storage import Database, Store
from .timeparse import parse_days, parse_duration, parse_time


def snooze_minutes_from_text(text: Optional[str]) -> int:
    """Convert user text (``"10"``, ``"10m"``) into whole snooze minutes.

    ``None`` yields the default (5). Fractions of a minute are rejected.
    """
    if text is None:
        return DEFAULT_SNOOZE_MINUTES
    seconds = int(parse_duration(text, bare_minutes=True).total_seconds())
    if seconds % 60:
        raise AlarmError("Snooze must be a whole number of minutes.")
    minutes = seconds // 60
    if not 1 <= minutes <= MAX_SNOOZE_MINUTES:
        raise AlarmError(f"Snooze must be between 1 and {MAX_SNOOZE_MINUTES} minutes.")
    return minutes


def add_alarm(
    store: Store,
    now: datetime,
    time_text: str,
    label: str = "",
    repeat_text: str = "once",
    snooze_text: Optional[str] = None,
) -> Alarm:
    """Create and save a new alarm.

    A one-off alarm gets its exact ``fire_at`` resolved now: the next time the
    wall clock shows ``time_text`` (today if still ahead, otherwise tomorrow).
    """
    hour, minute = parse_time(time_text)
    days = parse_days(repeat_text)
    snooze = snooze_minutes_from_text(snooze_text)
    time_str = f"{hour:02d}:{minute:02d}"

    def build(db: Database) -> Alarm:
        """Create the alarm inside the transaction."""
        fire_at = None
        if not days:
            tod = datetime.strptime(time_str, "%H:%M").time()
            fire_at = occurrence_after(tod, [], now).isoformat()
        alarm = Alarm(
            id=db.allocate_id(),
            time=time_str,
            label=label.strip(),
            days=days,
            snooze_minutes=snooze,
            fire_at=fire_at,
        )
        db.alarms.append(alarm)
        return alarm

    return store.update(build)


def add_timer(
    store: Store,
    now: datetime,
    duration_text: str,
    label: str = "",
    snooze_text: Optional[str] = None,
) -> Alarm:
    """Create a countdown timer that rings ``duration_text`` from ``now``."""
    delta = parse_duration(duration_text)
    snooze = snooze_minutes_from_text(snooze_text)
    fire = (now + delta).replace(microsecond=0)

    def build(db: Database) -> Alarm:
        """Create the timer inside the transaction."""
        alarm = Alarm(
            id=db.allocate_id(),
            time=fire.strftime("%H:%M"),
            label=label.strip(),
            snooze_minutes=snooze,
            fire_at=fire.isoformat(),
            is_timer=True,
        )
        db.alarms.append(alarm)
        return alarm

    return store.update(build)


def list_alarms(store: Store) -> List[Alarm]:
    """Return all alarms ordered by id."""
    return sorted(store.read().alarms, key=lambda a: a.id)


def get_alarm(store: Store, alarm_id: int) -> Alarm:
    """Return one alarm or raise AlarmError for an unknown id."""
    return store.read().get(alarm_id)


def remove_alarm(store: Store, alarm_id: int) -> Alarm:
    """Delete an alarm and return the removed object."""

    def remove(db: Database) -> Alarm:
        """Delete inside the transaction."""
        alarm = db.get(alarm_id)
        db.alarms.remove(alarm)
        return alarm

    return store.update(remove)


def set_enabled(store: Store, now: datetime, alarm_id: int, enabled: bool) -> Alarm:
    """Enable or disable an alarm.

    Re-enabling a one-off alarm re-arms it for the next occurrence of its time.
    A timer that already finished (or whose moment passed) cannot be re-enabled.
    """

    def change(db: Database) -> Alarm:
        """Apply the change inside the transaction."""
        alarm = db.get(alarm_id)
        if enabled:
            if alarm.is_timer:
                moment = alarm.fire_datetime
                if alarm.status != STATUS_ACTIVE or moment is None or moment <= now:
                    raise AlarmError(
                        f"Timer #{alarm.id} already finished; create a new one with 'timer'."
                    )
            elif not alarm.days:
                alarm.fire_at = occurrence_after(alarm.time_of_day, [], now).isoformat()
                alarm.status = STATUS_ACTIVE
        alarm.enabled = enabled
        alarm.validate()
        return alarm

    return store.update(change)


def edit_alarm(
    store: Store,
    now: datetime,
    alarm_id: int,
    time_text: Optional[str] = None,
    label: Optional[str] = None,
    repeat_text: Optional[str] = None,
    snooze_text: Optional[str] = None,
) -> Alarm:
    """Change fields of an existing alarm; unspecified fields stay as they are.

    Changing the time or repeat rule re-arms the alarm (status back to
    ``active``). The ``enabled`` flag is never changed by an edit. Timers only
    allow label and snooze changes.
    """
    if all(v is None for v in (time_text, label, repeat_text, snooze_text)):
        raise AlarmError("Nothing to change. Use --time, --repeat, --label or --snooze.")
    new_time = parse_time(time_text) if time_text is not None else None
    new_days = parse_days(repeat_text) if repeat_text is not None else None
    new_snooze = snooze_minutes_from_text(snooze_text) if snooze_text is not None else None

    def change(db: Database) -> Alarm:
        """Apply the edit inside the transaction."""
        alarm = db.get(alarm_id)
        if alarm.is_timer and (new_time or new_days is not None):
            raise AlarmError("A timer's time can't be changed; remove it and set a new one.")
        reschedule = False
        if new_time is not None:
            alarm.time = f"{new_time[0]:02d}:{new_time[1]:02d}"
            reschedule = True
        if new_days is not None:
            alarm.days = new_days
            reschedule = True
        if reschedule:
            alarm.status = STATUS_ACTIVE
            alarm.fire_at = (
                None
                if alarm.days
                else occurrence_after(alarm.time_of_day, [], now).isoformat()
            )
        if label is not None:
            alarm.label = label.strip()
        if new_snooze is not None:
            alarm.snooze_minutes = new_snooze
        alarm.validate()
        return alarm

    return store.update(change)


def finish_alarm(store: Store, alarm_id: int, status: str) -> None:
    """Mark a one-off alarm as ``done``/``missed`` and disable it.

    Called by the engine after a one-off rings or is skipped. Silently ignores
    alarms that were removed in the meantime.
    """

    def mark(db: Database) -> None:
        """Apply the status change inside the transaction."""
        for alarm in db.alarms:
            if alarm.id == alarm_id:
                alarm.status = status
                alarm.enabled = False
                alarm.validate()

    store.update(mark)


def upcoming(store: Store, now: datetime) -> Optional[Tuple[Alarm, datetime]]:
    """Return ``(alarm, moment)`` for the soonest ring, or None if none."""
    best: Optional[Tuple[Alarm, datetime]] = None
    for alarm in list_alarms(store):
        moment = next_fire(alarm, now)
        if moment is not None and (best is None or moment < best[1]):
            best = (alarm, moment)
    return best
