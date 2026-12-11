"""Tests for alarmclock.timeparse (times, durations, repeat rules)."""

import unittest
from datetime import timedelta

from alarmclock.errors import AlarmError
from alarmclock.timeparse import format_days, parse_days, parse_duration, parse_time


class ParseTimeTests(unittest.TestCase):
    """parse_time accepts 24h and 12h formats and rejects nonsense."""

    def test_24h_formats(self):
        """HH:MM and H:MM are read as 24-hour time."""
        self.assertEqual(parse_time("07:30"), (7, 30))
        self.assertEqual(parse_time("7:30"), (7, 30))
        self.assertEqual(parse_time("19:30"), (19, 30))
        self.assertEqual(parse_time("00:00"), (0, 0))
        self.assertEqual(parse_time("23:59"), (23, 59))

    def test_12h_formats(self):
        """am/pm suffixes work with or without space and in any case."""
        self.assertEqual(parse_time("7:30pm"), (19, 30))
        self.assertEqual(parse_time("7:30 PM"), (19, 30))
        self.assertEqual(parse_time("7am"), (7, 0))
        self.assertEqual(parse_time("7pm"), (19, 0))

    def test_noon_and_midnight(self):
        """12am is midnight and 12pm is noon."""
        self.assertEqual(parse_time("12am"), (0, 0))
        self.assertEqual(parse_time("12:15am"), (0, 15))
        self.assertEqual(parse_time("12pm"), (12, 0))
        self.assertEqual(parse_time("12:45pm"), (12, 45))

    def test_surrounding_whitespace_is_ignored(self):
        """Leading and trailing spaces are fine."""
        self.assertEqual(parse_time("  8:05  "), (8, 5))

    def test_invalid_values(self):
        """Out-of-range or malformed input raises AlarmError."""
        for bad in ["24:00", "7:60", "13pm", "0am", "abc", "", "7:5", "7:30:00", "-1:00"]:
            with self.subTest(bad=bad):
                with self.assertRaises(AlarmError):
                    parse_time(bad)

    def test_bare_hour_is_ambiguous(self):
        """A bare number without minutes or am/pm is rejected."""
        with self.assertRaises(AlarmError) as ctx:
            parse_time("7")
        self.assertIn("Ambiguous", str(ctx.exception))


class ParseDurationTests(unittest.TestCase):
    """parse_duration understands h/m/s combinations."""

    def test_single_units(self):
        """Seconds, minutes and hours alone."""
        self.assertEqual(parse_duration("90s"), timedelta(seconds=90))
        self.assertEqual(parse_duration("10m"), timedelta(minutes=10))
        self.assertEqual(parse_duration("2h"), timedelta(hours=2))

    def test_combined(self):
        """Units can be combined, with spaces and any case."""
        self.assertEqual(parse_duration("1h30m"), timedelta(hours=1, minutes=30))
        self.assertEqual(parse_duration("1H 30M 15S"), timedelta(hours=1, minutes=30, seconds=15))

    def test_bare_number_only_when_allowed(self):
        """A plain number is minutes only with bare_minutes=True."""
        self.assertEqual(parse_duration("10", bare_minutes=True), timedelta(minutes=10))
        with self.assertRaises(AlarmError):
            parse_duration("10")

    def test_invalid(self):
        """Garbage, wrong order, empty and zero durations are errors."""
        for bad in ["", "abc", "5x", "30m1h", "0m", "0s", "-5m", "1.5h"]:
            with self.subTest(bad=bad):
                with self.assertRaises(AlarmError):
                    parse_duration(bad)


class ParseDaysTests(unittest.TestCase):
    """parse_days / format_days handle keywords, lists and ranges."""

    def test_keywords(self):
        """once/daily/weekdays/weekends map to the right sets."""
        self.assertEqual(parse_days("once"), [])
        self.assertEqual(parse_days("daily"), [0, 1, 2, 3, 4, 5, 6])
        self.assertEqual(parse_days("weekdays"), [0, 1, 2, 3, 4])
        self.assertEqual(parse_days("WEEKENDS"), [5, 6])

    def test_day_lists(self):
        """Comma lists accept short and full names, sorted and de-duplicated."""
        self.assertEqual(parse_days("mon,wed,fri"), [0, 2, 4])
        self.assertEqual(parse_days("Friday, monday"), [0, 4])
        self.assertEqual(parse_days("sat,sat"), [5])

    def test_ranges(self):
        """Ranges expand, including wrap-around."""
        self.assertEqual(parse_days("mon-wed"), [0, 1, 2])
        self.assertEqual(parse_days("fri-mon"), [0, 4, 5, 6])

    def test_invalid(self):
        """Unknown day names are rejected."""
        for bad in ["funday", "mon,xyz", "mon-", "weekday"]:
            with self.subTest(bad=bad):
                with self.assertRaises(AlarmError):
                    parse_days(bad)

    def test_format_days(self):
        """format_days is the inverse used for display."""
        self.assertEqual(format_days([]), "once")
        self.assertEqual(format_days([0, 1, 2, 3, 4, 5, 6]), "daily")
        self.assertEqual(format_days([4, 3, 2, 1, 0]), "weekdays")
        self.assertEqual(format_days([5, 6]), "weekends")
        self.assertEqual(format_days([0, 2, 4]), "mon,wed,fri")


if __name__ == "__main__":
    unittest.main()
