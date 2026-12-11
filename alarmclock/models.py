"""Data model for alarms and timers.

An :class:`Alarm` is deliberately a plain, JSON-friendly dataclass. Three
shapes exist, distinguished by their fields:

* **recurring alarm** - ``days`` is non-empty, ``fire_at`` is ``None``.
* **one-off alarm**   - ``days`` is empty and ``fire_at`` holds the exact moment
  (resolved when the alarm is created, so it can never silently slide to the
  next day while ``alarm run`` is closed).
* **timer**           - a one-off alarm with ``is_timer`` set.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, time as dtime
from typing import Any, Dict, List, Optional

from .errors import AlarmError

WEEKDAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DEFAULT_SNOOZE_MINUTES = 5
MAX_SNOOZE_MINUTES = 24 * 60

STATUS_ACTIVE = "active"
STATUS_DONE = "done"
STATUS_MISSED = "missed"
STATUSES = (STATUS_ACTIVE, STATUS_DONE, STATUS_MISSED)


@dataclass
class Alarm:
    """A single alarm or timer.

    Attributes:
        id: Unique, never-reused integer id.
        time: Time of day as ``"HH:MM"`` (24h). For timers it is informational.
        label: Free text shown when ringing (may be empty).
        days: Weekday numbers (Mon=0 .. Sun=6) the alarm repeats on; empty
            means "once".
        enabled: Disabled alarms never ring.
        snooze_minutes: Default snooze length for this alarm.
        fire_at: ISO timestamp for one-off alarms and timers, else ``None``.
        status: ``active``, ``done`` (rang) or ``missed`` (slept through).
        is_timer: ``True`` for countdown timers.
    """

    id: int
    time: str
    label: str = ""
    days: List[int] = field(default_factory=list)
    enabled: bool = True
    snooze_minutes: int = DEFAULT_SNOOZE_MINUTES
    fire_at: Optional[str] = None
    status: str = STATUS_ACTIVE
    is_timer: bool = False

    def __post_init__(self) -> None:
        """Validate the freshly built alarm."""
        self.validate()

    def validate(self) -> None:
        """Check every field and normalise ``days``; raise AlarmError if bad."""
        if not isinstance(self.id, int) or isinstance(self.id, bool) or self.id < 1:
            raise AlarmError(f"Invalid alarm id: {self.id!r}")
        try:
            if not re.fullmatch(r"\d{2}:\d{2}", self.time):
                raise ValueError(self.time)
            datetime.strptime(self.time, "%H:%M")
        except (TypeError, ValueError):
            raise AlarmError(f"Invalid time of day: {self.time!r}")
        if not isinstance(self.label, str):
            raise AlarmError("Label must be text.")
        if not isinstance(self.days, list) or any(
            not isinstance(d, int) or isinstance(d, bool) or not 0 <= d <= 6
            for d in self.days
        ):
            raise AlarmError(f"Invalid repeat days: {self.days!r}")
        self.days = sorted(set(self.days))
        if not isinstance(self.snooze_minutes, int) or not (
            1 <= self.snooze_minutes <= MAX_SNOOZE_MINUTES
        ):
            raise AlarmError(
                f"Snooze must be between 1 and {MAX_SNOOZE_MINUTES} minutes."
            )
        if self.status not in STATUSES:
            raise AlarmError(f"Invalid status: {self.status!r}")
        if self.fire_at is not None:
            try:
                datetime.fromisoformat(self.fire_at)
            except (TypeError, ValueError):
                raise AlarmError(f"Invalid fire_at timestamp: {self.fire_at!r}")
        if not self.days and self.fire_at is None:
            raise AlarmError("A one-off alarm needs a fire_at timestamp.")
        if self.days and self.fire_at is not None:
            raise AlarmError("A recurring alarm cannot also have fire_at.")

    @property
    def kind(self) -> str:
        """Return ``"timer"`` or ``"alarm"`` (used in messages)."""
        return "timer" if self.is_timer else "alarm"

    @property
    def is_recurring(self) -> bool:
        """Return True if the alarm repeats on specific weekdays."""
        return bool(self.days)

    @property
    def time_of_day(self) -> dtime:
        """Return ``time`` as a :class:`datetime.time`."""
        return datetime.strptime(self.time, "%H:%M").time()

    @property
    def fire_datetime(self) -> Optional[datetime]:
        """Return ``fire_at`` as a datetime, or None for recurring alarms."""
        return datetime.fromisoformat(self.fire_at) if self.fire_at else None

    def to_dict(self) -> Dict[str, Any]:
        """Serialise to a JSON-compatible dict."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Any) -> "Alarm":
        """Build an Alarm from a dict (as read from JSON), validating it."""
        if not isinstance(data, dict):
            raise AlarmError("Alarm entry must be an object.")
        known = {f for f in cls.__dataclass_fields__}
        unknown = set(data) - known
        if unknown:
            raise AlarmError(f"Unknown alarm fields: {sorted(unknown)}")
        try:
            return cls(**data)
        except TypeError as exc:
            raise AlarmError(f"Malformed alarm entry: {exc}")
