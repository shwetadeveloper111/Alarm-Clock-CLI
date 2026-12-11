"""The alarm engine: decides what rings, snoozes and gets dismissed.

The engine has no I/O loop of its own. Whoever drives it (the shell's ticker
thread, or a test) calls :meth:`Engine.tick` regularly; each call returns the
:class:`Event` objects that happened since the previous tick. That keeps the
interesting behaviour deterministic with an injected fake clock.

Rules implemented here
----------------------
* An alarm rings at most once per occurrence.
* **Grace window**: an alarm that is late by no more than ``grace_seconds``
  (default 120) still rings; beyond that it is reported as *missed* (the
  computer was probably asleep). One-off alarms are then marked ``missed``.
* **Live reload**: the file's signature is checked each tick so alarms added
  from another terminal are picked up without a restart.
* **Snooze** silences a ringing alarm and re-rings it after a duration.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable, Dict, List, Optional, Tuple

from . import service
from .errors import AlarmError
from .models import STATUS_ACTIVE, STATUS_DONE, STATUS_MISSED, Alarm
from .schedule import is_within_grace, next_fire
from .storage import Store

DEFAULT_GRACE_SECONDS = 120


@dataclass
class Event:
    """Something the user should be told about.

    Attributes:
        kind: ``"ring"`` or ``"missed"``.
        alarm_id: Id of the alarm concerned.
        label: Label snapshot (may be empty).
        is_timer: True when the alarm is a timer.
        due: When it was supposed to ring.
        at: The time the event was produced.
        resumed: True for a ring that follows a snooze.
    """

    kind: str
    alarm_id: int
    label: str
    is_timer: bool
    due: datetime
    at: datetime
    resumed: bool = False


@dataclass
class RingState:
    """Snapshot of an alarm that is ringing or snoozed."""

    alarm_id: int
    label: str
    is_timer: bool
    snooze_minutes: int
    due: datetime


class Engine:
    """Tracks which alarms are ringing/snoozed and starts/stops the sound."""

    def __init__(
        self,
        store: Store,
        clock: Callable[[], datetime],
        player=None,
        grace_seconds: float = DEFAULT_GRACE_SECONDS,
    ) -> None:
        """Create an engine.

        Args:
            store: Where alarms are persisted.
            clock: Callable returning the current naive local datetime.
            player: Object with ``start``/``stop``/``close`` (optional).
            grace_seconds: How late an alarm may be and still ring.
        """
        self.store = store
        self._clock = clock
        self._player = player
        self._grace = grace_seconds
        self._lock = threading.RLock()
        self._alarms: List[Alarm] = []
        self._signature: Optional[Tuple[int, int]] = None
        self._loaded = False
        self._last_check = clock()
        self._ringing: Dict[int, RingState] = {}
        self._snoozed: Dict[int, Tuple[datetime, RingState]] = {}

    # ----- queries ---------------------------------------------------
    def ringing(self) -> List[RingState]:
        """Return the alarms currently ringing, ordered by id."""
        with self._lock:
            return [self._ringing[i] for i in sorted(self._ringing)]

    def snoozed(self) -> List[Tuple[RingState, datetime]]:
        """Return ``(state, rings_again_at)`` for snoozed alarms, by id."""
        with self._lock:
            return [(self._snoozed[i][1], self._snoozed[i][0]) for i in sorted(self._snoozed)]

    # ----- user actions ----------------------------------------------
    def snooze(self, alarm_id: int, duration: Optional[timedelta] = None) -> datetime:
        """Silence a ringing alarm and schedule it to ring again.

        Args:
            alarm_id: Must currently be ringing.
            duration: Defaults to the alarm's own snooze length.

        Returns:
            The moment it will ring again.
        """
        with self._lock:
            state = self._ringing.pop(alarm_id, None)
            if state is None:
                raise AlarmError(f"Alarm #{alarm_id} is not ringing.")
            length = duration or timedelta(minutes=state.snooze_minutes)
            until = self._clock() + length
            self._snoozed[alarm_id] = (until, state)
            self._sync_player()
            return until

    def dismiss(self, alarm_id: int) -> None:
        """Stop a ringing (or snoozed) alarm for good until its next occurrence."""
        with self._lock:
            found = self._ringing.pop(alarm_id, None)
            snoozed = self._snoozed.pop(alarm_id, None)
            if found is None and snoozed is None:
                raise AlarmError(f"Alarm #{alarm_id} is not ringing.")
            self._sync_player()

    def dismiss_all(self) -> List[int]:
        """Dismiss everything ringing or snoozed; return the affected ids."""
        with self._lock:
            ids = sorted(set(self._ringing) | set(self._snoozed))
            self._ringing.clear()
            self._snoozed.clear()
            self._sync_player()
            return ids

    def shutdown(self) -> None:
        """Silence and release the sound player."""
        with self._lock:
            self._ringing.clear()
            self._snoozed.clear()
            if self._player is not None:
                self._player.close()

    # ----- the clock loop --------------------------------------------
    def tick(self) -> List[Event]:
        """Advance the engine to "now" and return what happened.

        Order of work: reload the file if changed, wake snoozed alarms, ring or
        miss anything due, then sync the sound player.
        """
        with self._lock:
            now = self._clock()
            self._refresh()
            events: List[Event] = []

            for alarm_id in sorted(self._snoozed):
                until, state = self._snoozed[alarm_id]
                if until <= now:
                    del self._snoozed[alarm_id]
                    self._ringing[alarm_id] = state
                    events.append(
                        Event("ring", alarm_id, state.label, state.is_timer, until, now, True)
                    )

            for alarm in list(self._alarms):
                if alarm.id in self._ringing or alarm.id in self._snoozed:
                    continue
                due = self._due_time(alarm, now)
                if due is None:
                    continue
                if is_within_grace(due, now, self._grace):
                    self._ringing[alarm.id] = RingState(
                        alarm.id, alarm.label, alarm.is_timer, alarm.snooze_minutes, due
                    )
                    kind, final = "ring", STATUS_DONE
                else:
                    kind, final = "missed", STATUS_MISSED
                events.append(Event(kind, alarm.id, alarm.label, alarm.is_timer, due, now))
                if not alarm.is_recurring:
                    service.finish_alarm(self.store, alarm.id, final)
                    self._signature = None  # force reload of our own change

            self._last_check = now
            self._sync_player()
            return events

    # ----- internals -------------------------------------------------
    def _due_time(self, alarm: Alarm, now: datetime) -> Optional[datetime]:
        """Return the moment ``alarm`` was due if it is due by ``now``."""
        if not alarm.enabled or alarm.status != STATUS_ACTIVE:
            return None
        if alarm.fire_at:
            moment = alarm.fire_datetime
            return moment if moment is not None and moment <= now else None
        moment = next_fire(alarm, self._last_check)
        return moment if moment is not None and moment <= now else None

    def _refresh(self) -> None:
        """Reload alarms from disk if the file changed since the last look."""
        signature = self.store.signature()
        if not self._loaded or signature != self._signature:
            self._alarms = self.store.read().alarms
            self._signature = self.store.signature()
            self._loaded = True

    def _sync_player(self) -> None:
        """Start the sound while anything rings; stop it otherwise."""
        if self._player is None:
            return
        if self._ringing:
            self._player.start()
        else:
            self._player.stop()
