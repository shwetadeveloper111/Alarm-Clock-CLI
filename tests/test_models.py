"""Tests for alarmclock.models.Alarm validation and (de)serialisation."""

import unittest
from datetime import datetime

from alarmclock.errors import AlarmError
from alarmclock.models import Alarm


class AlarmModelTests(unittest.TestCase):
    """Alarm enforces its invariants."""

    def test_recurring_alarm_defaults(self):
        """A recurring alarm has sensible defaults."""
        a = Alarm(id=1, time="07:30", days=[4, 0, 0])
        self.assertEqual(a.days, [0, 4])
        self.assertTrue(a.enabled)
        self.assertEqual(a.snooze_minutes, 5)
        self.assertEqual(a.kind, "alarm")
        self.assertTrue(a.is_recurring)
        self.assertIsNone(a.fire_datetime)

    def test_one_off_requires_fire_at(self):
        """A non-recurring alarm without fire_at is invalid."""
        with self.assertRaises(AlarmError):
            Alarm(id=1, time="07:30")

    def test_recurring_cannot_have_fire_at(self):
        """days and fire_at are mutually exclusive."""
        with self.assertRaises(AlarmError):
            Alarm(id=1, time="07:30", days=[1], fire_at="2026-12-12T07:30:00")

    def test_timer_kind_and_fire_datetime(self):
        """Timers report kind 'timer' and expose fire_datetime."""
        a = Alarm(id=2, time="08:00", fire_at="2026-12-12T08:00:00", is_timer=True)
        self.assertEqual(a.kind, "timer")
        self.assertEqual(a.fire_datetime, datetime(2026, 12, 12, 8, 0))

    def test_invalid_fields(self):
        """Bad id, time, days, snooze, status and fire_at are rejected."""
        bad_kwargs = [
            dict(id=0, time="07:30", days=[1]),
            dict(id=1, time="25:00", days=[1]),
            dict(id=1, time="7:30", days=[1]),
            dict(id=1, time="07:30", days=[7]),
            dict(id=1, time="07:30", days=[1], snooze_minutes=0),
            dict(id=1, time="07:30", days=[1], snooze_minutes=99999),
            dict(id=1, time="07:30", days=[1], status="weird"),
            dict(id=1, time="07:30", fire_at="not-a-date"),
        ]
        for kwargs in bad_kwargs:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(AlarmError):
                    Alarm(**kwargs)

    def test_round_trip(self):
        """to_dict/from_dict preserve every field."""
        a = Alarm(id=3, time="06:00", label="Run", days=[0, 2], snooze_minutes=9)
        self.assertEqual(Alarm.from_dict(a.to_dict()), a)

    def test_from_dict_rejects_junk(self):
        """Non-dicts, unknown keys and missing keys are errors."""
        for data in ["x", None, {"id": 1}, {"id": 1, "time": "07:00", "days": [1], "bogus": 1}]:
            with self.subTest(data=data):
                with self.assertRaises(AlarmError):
                    Alarm.from_dict(data)


if __name__ == "__main__":
    unittest.main()
