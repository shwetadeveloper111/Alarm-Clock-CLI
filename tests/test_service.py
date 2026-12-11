"""Tests for alarmclock.service (create/edit/remove/enable/timer rules)."""

import unittest
from datetime import datetime, timedelta

from alarmclock import service
from alarmclock.errors import AlarmError
from alarmclock.models import STATUS_ACTIVE, STATUS_DONE, STATUS_MISSED

from .helpers import START, make_store

NOW = START  # Fri 2026-12-11 16:40:00


class AddTests(unittest.TestCase):
    """add_alarm / add_timer."""

    def setUp(self):
        """Create a temp store."""
        self.store = make_store(self)

    def test_one_off_later_today(self):
        """A time still ahead today is resolved to today."""
        a = service.add_alarm(self.store, NOW, "18:00")
        self.assertEqual(a.id, 1)
        self.assertEqual(a.fire_datetime, datetime(2026, 12, 11, 18, 0))
        self.assertEqual(a.days, [])

    def test_one_off_past_time_is_tomorrow(self):
        """A time already passed today is resolved to tomorrow."""
        a = service.add_alarm(self.store, NOW, "7:30am")
        self.assertEqual(a.fire_datetime, datetime(2026, 12, 12, 7, 30))

    def test_recurring_has_no_fire_at(self):
        """Recurring alarms store days, not fire_at."""
        a = service.add_alarm(self.store, NOW, "07:30", "Gym", "weekdays", "10")
        self.assertIsNone(a.fire_at)
        self.assertEqual(a.days, [0, 1, 2, 3, 4])
        self.assertEqual(a.label, "Gym")
        self.assertEqual(a.snooze_minutes, 10)

    def test_ids_increment_and_persist(self):
        """Ids increase and alarms are persisted."""
        service.add_alarm(self.store, NOW, "18:00")
        service.add_alarm(self.store, NOW, "19:00")
        self.assertEqual([a.id for a in service.list_alarms(self.store)], [1, 2])

    def test_bad_input_does_not_write(self):
        """Invalid input raises and creates no file."""
        for args in [("99:00",), ("7:30", "", "funday"), ("7:30", "", "once", "0")]:
            with self.subTest(args=args):
                with self.assertRaises(AlarmError):
                    service.add_alarm(self.store, NOW, *args)
        self.assertFalse(self.store.path.exists())

    def test_snooze_must_be_whole_minutes(self):
        """Fractional-minute snooze values are rejected."""
        with self.assertRaises(AlarmError):
            service.add_alarm(self.store, NOW, "18:00", snooze_text="90s")

    def test_timer(self):
        """A timer fires at now+duration and is marked as a timer."""
        t = service.add_timer(self.store, NOW, "10m", "Tea")
        self.assertTrue(t.is_timer)
        self.assertEqual(t.fire_datetime, NOW + timedelta(minutes=10))
        self.assertEqual(t.time, "16:50")
        self.assertEqual(t.label, "Tea")

    def test_timer_invalid_duration(self):
        """Bad timer durations raise AlarmError."""
        with self.assertRaises(AlarmError):
            service.add_timer(self.store, NOW, "soon")


class ModifyTests(unittest.TestCase):
    """remove / enable / disable / edit / finish."""

    def setUp(self):
        """Create a store with one recurring alarm and one one-off."""
        self.store = make_store(self)
        self.rec = service.add_alarm(self.store, NOW, "07:30", "Gym", "weekdays")
        self.once = service.add_alarm(self.store, NOW, "18:00", "Once")

    def test_remove(self):
        """Removal deletes the alarm and unknown ids error."""
        service.remove_alarm(self.store, self.rec.id)
        self.assertEqual([a.id for a in service.list_alarms(self.store)], [self.once.id])
        with self.assertRaises(AlarmError):
            service.remove_alarm(self.store, 99)

    def test_disable_and_enable(self):
        """Disable then enable toggles the flag."""
        self.assertFalse(service.set_enabled(self.store, NOW, self.rec.id, False).enabled)
        self.assertTrue(service.set_enabled(self.store, NOW, self.rec.id, True).enabled)

    def test_enabling_done_one_off_rearms_it(self):
        """A finished one-off gets a fresh fire_at when enabled again."""
        service.finish_alarm(self.store, self.once.id, STATUS_DONE)
        later = NOW + timedelta(days=2)
        a = service.set_enabled(self.store, later, self.once.id, True)
        self.assertEqual(a.status, STATUS_ACTIVE)
        self.assertEqual(a.fire_datetime, datetime(2026, 12, 13, 18, 0))

    def test_cannot_reenable_finished_timer(self):
        """Finished timers cannot be re-enabled."""
        t = service.add_timer(self.store, NOW, "1m")
        service.finish_alarm(self.store, t.id, STATUS_DONE)
        with self.assertRaises(AlarmError):
            service.set_enabled(self.store, NOW, t.id, True)

    def test_edit_time_and_repeat(self):
        """Editing time/repeat updates fields and keeps recurring shape."""
        a = service.edit_alarm(self.store, NOW, self.rec.id, time_text="8pm", repeat_text="mon,wed")
        self.assertEqual((a.time, a.days), ("20:00", [0, 2]))
        self.assertIsNone(a.fire_at)

    def test_edit_recurring_to_once_sets_fire_at(self):
        """Switching to 'once' resolves a concrete fire_at."""
        a = service.edit_alarm(self.store, NOW, self.rec.id, repeat_text="once")
        self.assertEqual(a.days, [])
        self.assertEqual(a.fire_datetime, datetime(2026, 12, 12, 7, 30))

    def test_edit_once_to_recurring_clears_fire_at(self):
        """Switching to a repeat rule drops fire_at."""
        a = service.edit_alarm(self.store, NOW, self.once.id, repeat_text="daily")
        self.assertIsNone(a.fire_at)

    def test_edit_label_and_snooze_only(self):
        """Label and snooze changes leave the schedule alone."""
        a = service.edit_alarm(self.store, NOW, self.once.id, label="  New  ", snooze_text="15m")
        self.assertEqual((a.label, a.snooze_minutes), ("New", 15))
        self.assertEqual(a.fire_datetime, datetime(2026, 12, 11, 18, 0))

    def test_edit_can_clear_label(self):
        """An empty string clears the label."""
        self.assertEqual(service.edit_alarm(self.store, NOW, self.rec.id, label="").label, "")

    def test_edit_rearms_missed_alarm(self):
        """Changing the time of a missed one-off makes it active again."""
        service.finish_alarm(self.store, self.once.id, STATUS_MISSED)
        a = service.edit_alarm(self.store, NOW, self.once.id, time_text="19:00")
        self.assertEqual(a.status, STATUS_ACTIVE)

    def test_edit_errors(self):
        """No options, unknown id, and editing a timer's time are errors."""
        with self.assertRaises(AlarmError):
            service.edit_alarm(self.store, NOW, self.rec.id)
        with self.assertRaises(AlarmError):
            service.edit_alarm(self.store, NOW, 99, label="x")
        timer = service.add_timer(self.store, NOW, "5m")
        with self.assertRaises(AlarmError):
            service.edit_alarm(self.store, NOW, timer.id, time_text="9:00")
        self.assertEqual(service.edit_alarm(self.store, NOW, timer.id, label="ok").label, "ok")

    def test_finish_alarm_ignores_removed(self):
        """finish_alarm on a missing id is a silent no-op."""
        service.finish_alarm(self.store, 99, STATUS_DONE)

    def test_finish_marks_and_disables(self):
        """Finishing sets status and disables the alarm."""
        service.finish_alarm(self.store, self.once.id, STATUS_DONE)
        a = service.get_alarm(self.store, self.once.id)
        self.assertEqual((a.status, a.enabled), (STATUS_DONE, False))


class UpcomingTests(unittest.TestCase):
    """upcoming() picks the soonest ring."""

    def test_none_when_empty(self):
        """No alarms means no upcoming alarm."""
        self.assertIsNone(service.upcoming(make_store(self), NOW))

    def test_picks_soonest_enabled(self):
        """Disabled alarms are ignored; the earliest remaining wins."""
        store = make_store(self)
        service.add_alarm(store, NOW, "20:00", "late")
        soon = service.add_alarm(store, NOW, "17:00", "soon")
        off = service.add_alarm(store, NOW, "16:50", "off")
        service.set_enabled(store, NOW, off.id, False)
        alarm, moment = service.upcoming(store, NOW)
        self.assertEqual(alarm.id, soon.id)
        self.assertEqual(moment, datetime(2026, 12, 11, 17, 0))


if __name__ == "__main__":
    unittest.main()
