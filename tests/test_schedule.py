"""Tests for alarmclock.schedule (pure next-fire logic)."""

import unittest
from datetime import datetime, time, timedelta

from alarmclock.models import STATUS_DONE, Alarm
from alarmclock.schedule import format_delta, is_within_grace, next_fire, occurrence_after

FRI_NOON = datetime(2026, 12, 11, 12, 0, 0)  # a Friday


class OccurrenceTests(unittest.TestCase):
    """occurrence_after picks the first matching moment strictly later."""

    def test_later_today(self):
        """A time still ahead today is returned for today."""
        self.assertEqual(occurrence_after(time(18, 0), [], FRI_NOON), datetime(2026, 12, 11, 18, 0))

    def test_already_passed_rolls_to_tomorrow(self):
        """A time already past today means tomorrow."""
        self.assertEqual(occurrence_after(time(7, 0), [], FRI_NOON), datetime(2026, 12, 12, 7, 0))

    def test_exact_now_is_not_after(self):
        """The current instant itself does not count ('strictly after')."""
        self.assertEqual(occurrence_after(time(12, 0), [], FRI_NOON), datetime(2026, 12, 12, 12, 0))

    def test_weekday_skips_weekend(self):
        """Weekday alarms rolling past Friday land on Monday."""
        got = occurrence_after(time(7, 0), [0, 1, 2, 3, 4], FRI_NOON)
        self.assertEqual(got, datetime(2026, 12, 14, 7, 0))
        self.assertEqual(got.weekday(), 0)

    def test_same_weekday_next_week(self):
        """A single-day rule whose time passed today waits a full week."""
        got = occurrence_after(time(7, 0), [4], FRI_NOON)
        self.assertEqual(got, datetime(2026, 12, 18, 7, 0))

    def test_specific_days(self):
        """mon/wed/fri from Friday noon after the time -> Monday."""
        self.assertEqual(occurrence_after(time(7, 0), [0, 2, 4], FRI_NOON), datetime(2026, 12, 14, 7, 0))

    def test_month_and_year_rollover(self):
        """Dates roll over month and year boundaries correctly."""
        got = occurrence_after(time(6, 0), [], datetime(2026, 12, 31, 23, 0))
        self.assertEqual(got, datetime(2027, 1, 1, 6, 0))

    def test_leap_day(self):
        """Feb 28 -> Feb 29 in a leap year."""
        got = occurrence_after(time(6, 0), [], datetime(2028, 2, 28, 23, 0))
        self.assertEqual(got, datetime(2028, 2, 29, 6, 0))

    def test_midnight_alarm(self):
        """00:00 resolves to the start of the next day."""
        got = occurrence_after(time(0, 0), [], datetime(2026, 12, 11, 23, 59, 59))
        self.assertEqual(got, datetime(2026, 12, 12, 0, 0))


class NextFireTests(unittest.TestCase):
    """next_fire honours enabled/status/fire_at."""

    def test_recurring(self):
        """Recurring alarms use the weekday rule."""
        a = Alarm(id=1, time="07:00", days=[0, 1, 2, 3, 4])
        self.assertEqual(next_fire(a, FRI_NOON), datetime(2026, 12, 14, 7, 0))

    def test_disabled_never_fires(self):
        """Disabled alarms have no next fire."""
        a = Alarm(id=1, time="07:00", days=[1], enabled=False)
        self.assertIsNone(next_fire(a, FRI_NOON))

    def test_finished_never_fires(self):
        """Done/missed alarms have no next fire."""
        a = Alarm(id=1, time="07:00", fire_at="2026-12-12T07:00:00", status=STATUS_DONE)
        self.assertIsNone(next_fire(a, FRI_NOON))

    def test_one_off_future_and_past(self):
        """A one-off fires at fire_at only while it is in the future."""
        a = Alarm(id=1, time="07:00", fire_at="2026-12-12T07:00:00")
        self.assertEqual(next_fire(a, FRI_NOON), datetime(2026, 12, 12, 7, 0))
        self.assertIsNone(next_fire(a, datetime(2026, 12, 12, 7, 0, 1)))

    def test_wall_clock_time_is_kept_across_dst_dates(self):
        """07:30 stays 07:30 on days around a DST change (naive wall-clock)."""
        a = Alarm(id=1, time="07:30", days=[0, 1, 2, 3, 4, 5, 6])
        for day in (datetime(2026, 3, 7, 12), datetime(2026, 3, 28, 12), datetime(2026, 10, 24, 12)):
            nxt = next_fire(a, day)
            self.assertEqual((nxt.hour, nxt.minute), (7, 30))
            self.assertEqual(nxt.date(), day.date() + timedelta(days=1))


class GraceAndFormatTests(unittest.TestCase):
    """Grace window and duration formatting."""

    def test_within_grace(self):
        """On time and slightly late are within grace; very late is not."""
        due = datetime(2026, 12, 11, 7, 0, 0)
        self.assertTrue(is_within_grace(due, due, 120))
        self.assertTrue(is_within_grace(due, due + timedelta(seconds=120), 120))
        self.assertFalse(is_within_grace(due, due + timedelta(seconds=121), 120))

    def test_format_delta(self):
        """Compact rendering for several magnitudes."""
        cases = {
            timedelta(seconds=0): "0s",
            timedelta(seconds=45): "45s",
            timedelta(minutes=5): "5m",
            timedelta(hours=2, minutes=5): "2h 5m",
            timedelta(hours=1): "1h",
            timedelta(days=1, hours=3): "1d 3h",
            timedelta(days=2, minutes=1): "2d 1m",
            timedelta(seconds=-10): "0s",
        }
        for delta, expected in cases.items():
            with self.subTest(delta=delta):
                self.assertEqual(format_delta(delta), expected)


if __name__ == "__main__":
    unittest.main()
