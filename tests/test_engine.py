"""Tests for alarmclock.engine (ringing, grace window, snooze, reload)."""

import unittest
from datetime import datetime, timedelta

from alarmclock import service
from alarmclock.engine import Engine
from alarmclock.errors import AlarmError
from alarmclock.models import STATUS_DONE, STATUS_MISSED

from .helpers import START, FakeClock, FakePlayer, make_store


class EngineTestCase(unittest.TestCase):
    """Base class wiring a store, fake clock, fake player and engine."""

    def setUp(self):
        """Build the fixtures at Fri 2026-12-11 16:40:00."""
        self.store = make_store(self)
        self.clock = FakeClock()
        self.player = FakePlayer()
        self.engine = Engine(self.store, self.clock, self.player, grace_seconds=120)

    def add(self, time_text, **kw):
        """Add an alarm via the service layer."""
        return service.add_alarm(self.store, self.clock(), time_text, **kw)

    def at(self, hh, mm, ss=0):
        """Set the fake clock to a time on the start date."""
        self.clock.set(datetime(2026, 12, 11, hh, mm, ss))


class RingingTests(EngineTestCase):
    """Basic ringing behaviour."""

    def test_nothing_rings_before_time(self):
        """No event before the alarm's moment."""
        self.add("16:42")
        self.at(16, 41, 59)
        self.assertEqual(self.engine.tick(), [])
        self.assertFalse(self.player.playing)

    def test_one_off_rings_and_is_marked_done(self):
        """A one-off rings once, starts sound and becomes done/disabled."""
        a = self.add("16:42", label="Tea")
        self.at(16, 42, 0)
        events = self.engine.tick()
        self.assertEqual([(e.kind, e.alarm_id, e.label) for e in events], [("ring", a.id, "Tea")])
        self.assertTrue(self.player.playing)
        stored = service.get_alarm(self.store, a.id)
        self.assertEqual((stored.status, stored.enabled), (STATUS_DONE, False))
        self.at(16, 42, 30)
        self.assertEqual(self.engine.tick(), [])  # no second ring

    def test_event_has_tick_time(self):
        """The event records when it was produced (used in the banner)."""
        self.add("16:42")
        self.at(16, 42, 42)
        event = self.engine.tick()[0]
        self.assertEqual(event.at, datetime(2026, 12, 11, 16, 42, 42))

    def test_recurring_rings_each_matching_day(self):
        """A weekday alarm rings today (Fri) and next Monday but not on Saturday."""
        a = self.add("16:45", repeat_text="weekdays")
        self.at(16, 45)
        self.assertEqual(len(self.engine.tick()), 1)
        self.engine.dismiss(a.id)
        self.clock.set(datetime(2026, 12, 12, 16, 45))  # Saturday
        self.assertEqual(self.engine.tick(), [])
        self.clock.set(datetime(2026, 12, 14, 16, 45))  # Monday
        events = self.engine.tick()
        self.assertEqual([e.alarm_id for e in events], [a.id])
        self.assertTrue(service.get_alarm(self.store, a.id).enabled)

    def test_recurring_does_not_ring_twice_same_minute(self):
        """Repeated ticks within the same occurrence ring only once."""
        a = self.add("16:45", repeat_text="daily")
        self.at(16, 45)
        self.engine.tick()
        self.engine.dismiss(a.id)
        self.at(16, 45, 30)
        self.assertEqual(self.engine.tick(), [])

    def test_disabled_alarm_is_silent(self):
        """Disabled alarms never ring."""
        a = self.add("16:42")
        service.set_enabled(self.store, self.clock(), a.id, False)
        self.at(16, 43)
        self.assertEqual(self.engine.tick(), [])

    def test_timer_rings(self):
        """A timer rings after its duration and is reported as a timer."""
        t = service.add_timer(self.store, self.clock(), "90s", "Eggs")
        self.clock.advance(seconds=90)
        event = self.engine.tick()[0]
        self.assertEqual((event.alarm_id, event.is_timer, event.label), (t.id, True, "Eggs"))

    def test_multiple_alarms_ring_together(self):
        """Two alarms due at once both ring."""
        self.add("16:42")
        self.add("16:42", label="b")
        self.at(16, 42)
        self.assertEqual(len(self.engine.tick()), 2)
        self.assertEqual(len(self.engine.ringing()), 2)


class GraceAndMissedTests(EngineTestCase):
    """Late alarms ring within grace and are missed beyond it."""

    def test_late_within_grace_still_rings(self):
        """90 seconds late (laptop just woke) still rings."""
        self.add("16:42")
        self.at(16, 43, 30)
        self.assertEqual(self.engine.tick()[0].kind, "ring")

    def test_late_beyond_grace_is_missed_one_off(self):
        """3 hours late is missed; one-off is marked missed and silent."""
        a = self.add("16:42")
        self.at(19, 42)
        events = self.engine.tick()
        self.assertEqual([e.kind for e in events], ["missed"])
        self.assertFalse(self.player.playing)
        stored = service.get_alarm(self.store, a.id)
        self.assertEqual((stored.status, stored.enabled), (STATUS_MISSED, False))

    def test_missed_recurring_stays_enabled(self):
        """A missed recurring alarm is reported but remains armed."""
        a = self.add("16:42", repeat_text="daily")
        self.at(19, 42)
        self.assertEqual(self.engine.tick()[0].kind, "missed")
        self.assertTrue(service.get_alarm(self.store, a.id).enabled)
        self.assertEqual(self.engine.tick(), [])  # reported only once

    def test_overdue_one_off_at_startup(self):
        """A one-off that came due while 'run' was closed is handled on start."""
        a = self.add("16:42")
        self.at(18, 0)
        fresh = Engine(self.store, self.clock, self.player)
        self.assertEqual(fresh.tick()[0].kind, "missed")
        self.assertEqual(service.get_alarm(self.store, a.id).status, STATUS_MISSED)

    def test_recurring_not_rung_for_past_moments_at_startup(self):
        """Starting the engine does not replay old recurring occurrences."""
        self.add("16:30", repeat_text="daily")
        self.assertEqual(self.engine.tick(), [])


class SnoozeDismissTests(EngineTestCase):
    """Snooze and dismiss."""

    def ring(self):
        """Create an alarm that is ringing now; return its id."""
        a = self.add("16:42", label="Wake")
        self.at(16, 42)
        self.engine.tick()
        return a.id

    def test_snooze_default_and_rering(self):
        """Snooze silences, then the alarm rings again after 5 minutes."""
        alarm_id = self.ring()
        until = self.engine.snooze(alarm_id)
        self.assertEqual(until, datetime(2026, 12, 11, 16, 47, 0))
        self.assertFalse(self.player.playing)
        self.assertEqual(self.engine.ringing(), [])
        self.at(16, 46, 59)
        self.assertEqual(self.engine.tick(), [])
        self.at(16, 47, 0)
        events = self.engine.tick()
        self.assertEqual([(e.kind, e.resumed) for e in events], [("ring", True)])
        self.assertTrue(self.player.playing)

    def test_snooze_custom_duration(self):
        """An explicit duration overrides the alarm's default."""
        alarm_id = self.ring()
        until = self.engine.snooze(alarm_id, timedelta(minutes=10))
        self.assertEqual(until, datetime(2026, 12, 11, 16, 52, 0))

    def test_snooze_uses_alarm_setting(self):
        """The per-alarm snooze length is the default."""
        self.add("16:41", snooze_text="2")
        self.at(16, 41)
        self.engine.tick()
        until = self.engine.snooze(1)
        self.assertEqual(until, datetime(2026, 12, 11, 16, 43, 0))

    def test_snooze_can_repeat(self):
        """Snoozing again after a re-ring works."""
        alarm_id = self.ring()
        self.engine.snooze(alarm_id)
        self.at(16, 47)
        self.engine.tick()
        self.engine.snooze(alarm_id)
        self.assertEqual(len(self.engine.snoozed()), 1)

    def test_dismiss_stops_sound_and_state(self):
        """Dismiss clears the ringing alarm and silences sound."""
        alarm_id = self.ring()
        self.engine.dismiss(alarm_id)
        self.assertFalse(self.player.playing)
        self.assertEqual(self.engine.ringing(), [])
        self.at(17, 0)
        self.assertEqual(self.engine.tick(), [])

    def test_dismiss_cancels_snooze(self):
        """Dismissing a snoozed alarm prevents its re-ring."""
        alarm_id = self.ring()
        self.engine.snooze(alarm_id)
        self.engine.dismiss(alarm_id)
        self.at(17, 0)
        self.assertEqual(self.engine.tick(), [])

    def test_sound_continues_while_any_alarm_rings(self):
        """Sound stays on until the last ringing alarm is dismissed."""
        self.add("16:42")
        self.add("16:42")
        self.at(16, 42)
        self.engine.tick()
        self.engine.dismiss(1)
        self.assertTrue(self.player.playing)
        self.engine.dismiss(2)
        self.assertFalse(self.player.playing)

    def test_errors_for_non_ringing(self):
        """Snooze/dismiss of something not ringing raise AlarmError."""
        with self.assertRaises(AlarmError):
            self.engine.snooze(5)
        with self.assertRaises(AlarmError):
            self.engine.dismiss(5)

    def test_dismiss_all(self):
        """dismiss_all clears both ringing and snoozed alarms."""
        self.add("16:42")
        self.add("16:42")
        self.at(16, 42)
        self.engine.tick()
        self.engine.snooze(2)
        self.assertEqual(self.engine.dismiss_all(), [1, 2])
        self.assertEqual(self.engine.dismiss_all(), [])

    def test_removed_alarm_can_still_be_dismissed(self):
        """Deleting an alarm from disk while it rings does not break dismiss."""
        alarm_id = self.ring()
        service.remove_alarm(self.store, alarm_id)
        self.engine.tick()
        self.engine.dismiss(alarm_id)

    def test_shutdown_closes_player(self):
        """shutdown() silences and releases the player."""
        self.ring()
        self.engine.shutdown()
        self.assertTrue(self.player.closed)
        self.assertEqual(self.engine.ringing(), [])


class LiveReloadTests(EngineTestCase):
    """The engine notices changes made by other processes."""

    def test_alarm_added_after_start_is_picked_up(self):
        """An alarm created while the engine runs still rings."""
        self.engine.tick()  # engine already running with empty file
        self.clock.advance(seconds=5)
        self.add("16:42")
        self.at(16, 42)
        self.assertEqual(len(self.engine.tick()), 1)

    def test_alarm_disabled_after_start_is_silent(self):
        """Disabling from another terminal takes effect."""
        a = self.add("16:42")
        self.engine.tick()
        service.set_enabled(self.store, self.clock(), a.id, False)
        self.at(16, 42)
        self.assertEqual(self.engine.tick(), [])

    def test_alarm_removed_after_start_is_silent(self):
        """Removing from another terminal takes effect."""
        a = self.add("16:42")
        self.engine.tick()
        service.remove_alarm(self.store, a.id)
        self.at(16, 42)
        self.assertEqual(self.engine.tick(), [])


if __name__ == "__main__":
    unittest.main()
