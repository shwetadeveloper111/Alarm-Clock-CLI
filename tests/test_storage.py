"""Tests for alarmclock.storage (round-trip, atomicity, corruption, paths)."""

import json
import os
import unittest
from pathlib import Path
from unittest import mock

from alarmclock.errors import AlarmError
from alarmclock.models import Alarm
from alarmclock.storage import ENV_VAR, Database, Store, default_path

from .helpers import make_store


def sample(alarm_id=1, **kw):
    """Build a recurring sample alarm."""
    return Alarm(id=alarm_id, time="07:30", days=[0, 1], **kw)


class DatabaseTests(unittest.TestCase):
    """Database id handling and validation."""

    def test_ids_are_never_reused(self):
        """After removing the highest id, the next id is still new."""
        db = Database()
        first = db.allocate_id()
        db.alarms.append(sample(first))
        second = db.allocate_id()
        db.alarms.append(sample(second))
        db.alarms.pop()
        self.assertEqual(db.allocate_id(), second + 1)

    def test_allocate_skips_existing_ids(self):
        """allocate_id never collides with an existing alarm id."""
        db = Database(alarms=[sample(7)], next_id=1)
        self.assertEqual(db.allocate_id(), 8)

    def test_get_unknown(self):
        """Unknown ids raise a friendly AlarmError."""
        with self.assertRaises(AlarmError):
            Database().get(3)

    def test_from_dict_validation(self):
        """Wrong version, shapes and duplicate ids are rejected."""
        bad = [
            [], {"version": 99, "alarms": []}, {"version": 1, "alarms": "x"},
            {"version": 1, "alarms": [], "next_id": 0},
            {"version": 1, "alarms": [sample(1).to_dict(), sample(1).to_dict()]},
        ]
        for data in bad:
            with self.subTest(data=data):
                with self.assertRaises(AlarmError):
                    Database.from_dict(data)


class StoreTests(unittest.TestCase):
    """Store reads/writes JSON safely."""

    def test_missing_file_is_empty(self):
        """No file yet means an empty database."""
        store = make_store(self)
        self.assertEqual(store.read().alarms, [])
        self.assertIsNone(store.signature())

    def test_round_trip(self):
        """What is written can be read back identically."""
        store = make_store(self)
        db = Database(alarms=[sample(1, label="Gym")], next_id=2)
        store.write(db)
        loaded = store.read()
        self.assertEqual(loaded.alarms, db.alarms)
        self.assertEqual(loaded.next_id, 2)

    def test_write_creates_parent_dirs_and_leaves_no_temp_files(self):
        """Nested folders are created and temp files are cleaned up."""
        store = make_store(self)
        nested = Store(store.path.parent / "a" / "b" / "alarms.json")
        nested.write(Database())
        self.assertEqual([p.name for p in nested.path.parent.iterdir()], ["alarms.json"])

    def test_atomic_write_keeps_old_file_on_failure(self):
        """If the rename step fails, the original file is untouched."""
        store = make_store(self)
        store.write(Database(alarms=[sample(1)], next_id=2))
        before = store.path.read_text()
        with mock.patch("alarmclock.storage.os.replace", side_effect=OSError("boom")):
            with self.assertRaises(AlarmError):
                store.write(Database())
        self.assertEqual(store.path.read_text(), before)
        self.assertEqual([p.name for p in store.path.parent.iterdir()], ["alarms.json"])

    def test_corrupt_json_is_backed_up(self):
        """Invalid JSON is renamed aside and an empty list returned with a warning."""
        store = make_store(self)
        store.path.write_text("{not json", encoding="utf-8")
        self.assertEqual(store.read().alarms, [])
        files = sorted(p.name for p in store.path.parent.iterdir())
        self.assertEqual(len(files), 1)
        self.assertIn(".corrupt-", files[0])
        self.assertIn("invalid", store.take_warning())
        self.assertIsNone(store.take_warning())

    def test_structurally_invalid_file_is_backed_up(self):
        """Valid JSON with invalid alarm data is treated as corrupt too."""
        store = make_store(self)
        store.path.write_text(json.dumps({"version": 1, "alarms": [{"id": 1}]}))
        self.assertEqual(store.read().alarms, [])
        self.assertFalse(store.path.exists())

    def test_update_is_transactional(self):
        """If the callback raises, nothing is written."""
        store = make_store(self)
        store.write(Database(alarms=[sample(1)], next_id=2))
        before = store.path.read_text()

        def boom(db):
            """Mutate then fail."""
            db.alarms.clear()
            raise AlarmError("nope")

        with self.assertRaises(AlarmError):
            store.update(boom)
        self.assertEqual(store.path.read_text(), before)

    def test_signature_changes_on_write(self):
        """The signature differs after the content changes."""
        store = make_store(self)
        store.write(Database())
        first = store.signature()
        store.write(Database(alarms=[sample(1)], next_id=2))
        self.assertNotEqual(store.signature(), first)


class DefaultPathTests(unittest.TestCase):
    """default_path chooses the right directory per OS."""

    def test_env_var_wins(self):
        """ALARMCLOCK_FILE overrides everything."""
        self.assertEqual(default_path({ENV_VAR: "/tmp/x.json"}, "linux", Path("/h")), Path("/tmp/x.json"))

    def test_linux_xdg_and_fallback(self):
        """XDG_CONFIG_HOME is used when set, else ~/.config."""
        self.assertEqual(default_path({"XDG_CONFIG_HOME": "/cfg"}, "linux", Path("/h")),
                         Path("/cfg/alarmclock/alarms.json"))
        self.assertEqual(default_path({}, "linux", Path("/h")), Path("/h/.config/alarmclock/alarms.json"))

    def test_macos(self):
        """macOS uses Application Support."""
        self.assertEqual(default_path({}, "darwin", Path("/Users/me")),
                         Path("/Users/me/Library/Application Support/alarmclock/alarms.json"))

    def test_windows(self):
        """Windows uses %APPDATA%, falling back to AppData/Roaming."""
        self.assertEqual(default_path({"APPDATA": "C:/Roam"}, "win32", Path("C:/u")),
                         Path("C:/Roam/alarmclock/alarms.json"))
        self.assertEqual(default_path({}, "win32", Path("/u")),
                         Path("/u/AppData/Roaming/alarmclock/alarms.json"))


if __name__ == "__main__":
    unittest.main()
