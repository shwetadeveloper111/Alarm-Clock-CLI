"""Shared test doubles and helpers (fake clock, fake player, temp store)."""

import shutil
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from alarmclock.storage import Store

# 2026-12-11 is a Friday.
START = datetime(2026, 12, 11, 16, 40, 0)


class FakeClock:
    """A controllable replacement for ``datetime.now``."""

    def __init__(self, start=START):
        """Start the clock at ``start``."""
        self.now = start

    def __call__(self):
        """Return the current fake time."""
        return self.now

    def advance(self, **kwargs):
        """Move the clock forward by ``timedelta(**kwargs)`` and return it."""
        self.now += timedelta(**kwargs)
        return self.now

    def set(self, moment):
        """Jump to an exact moment."""
        self.now = moment


class FakePlayer:
    """Records start/stop calls instead of making sound."""

    def __init__(self):
        """Begin silent with empty call counters."""
        self.playing = False
        self.starts = 0
        self.stops = 0
        self.closed = False

    def start(self):
        """Pretend to start playing."""
        if not self.playing:
            self.starts += 1
        self.playing = True

    def stop(self):
        """Pretend to stop playing."""
        if self.playing:
            self.stops += 1
        self.playing = False

    def close(self):
        """Pretend to release resources."""
        self.stop()
        self.closed = True


def make_store(testcase):
    """Return a Store in a temp dir that is deleted when the test finishes."""
    folder = tempfile.mkdtemp(prefix="alarmtest-")
    testcase.addCleanup(shutil.rmtree, folder, ignore_errors=True)
    return Store(Path(folder) / "alarms.json")
