"""JSON persistence for alarms.

* One file in the OS-appropriate user config directory (override with the
  ``--file`` option or the ``ALARMCLOCK_FILE`` environment variable).
* Writes are atomic: data goes to a temp file in the same folder, is fsynced
  and then renamed over the target, so a crash never leaves half a file.
* A corrupt or invalid file is *moved aside* (``alarms.json.corrupt-<stamp>``)
  and the program carries on with an empty list instead of crashing.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple, TypeVar

from .errors import AlarmError
from .models import Alarm

SCHEMA_VERSION = 1
ENV_VAR = "ALARMCLOCK_FILE"

T = TypeVar("T")


def default_path(
    environ: Optional[Mapping[str, str]] = None,
    platform: Optional[str] = None,
    home: Optional[Path] = None,
) -> Path:
    """Return the default storage path for this OS.

    Order of precedence: ``ALARMCLOCK_FILE`` env var, then the per-OS config
    directory (``%APPDATA%`` on Windows, ``~/Library/Application Support`` on
    macOS, ``$XDG_CONFIG_HOME`` or ``~/.config`` elsewhere).
    All inputs are injectable to keep the function testable.
    """
    environ = os.environ if environ is None else environ
    platform = sys.platform if platform is None else platform
    if environ.get(ENV_VAR):
        return Path(environ[ENV_VAR]).expanduser()
    home = Path(home) if home else Path.home()
    if platform.startswith("win"):
        base = Path(environ.get("APPDATA") or home / "AppData" / "Roaming")
    elif platform == "darwin":
        base = home / "Library" / "Application Support"
    else:
        base = Path(environ.get("XDG_CONFIG_HOME") or home / ".config")
    return base / "alarmclock" / "alarms.json"


@dataclass
class Database:
    """In-memory image of the JSON file: the alarms plus the id counter."""

    alarms: List[Alarm] = field(default_factory=list)
    next_id: int = 1

    def allocate_id(self) -> int:
        """Hand out a fresh id. Ids are never reused, even after removal."""
        new_id = max([self.next_id] + [a.id + 1 for a in self.alarms])
        self.next_id = new_id + 1
        return new_id

    def get(self, alarm_id: int) -> Alarm:
        """Return the alarm with ``alarm_id`` or raise AlarmError."""
        for alarm in self.alarms:
            if alarm.id == alarm_id:
                return alarm
        raise AlarmError(f"No alarm with id {alarm_id}. Use 'list' to see ids.")

    def to_dict(self) -> Dict[str, Any]:
        """Serialise to the on-disk JSON structure."""
        return {
            "version": SCHEMA_VERSION,
            "next_id": self.next_id,
            "alarms": [a.to_dict() for a in self.alarms],
        }

    @classmethod
    def from_dict(cls, data: Any) -> "Database":
        """Validate and load the on-disk structure; raise AlarmError if bad."""
        if not isinstance(data, dict):
            raise AlarmError("Top-level JSON value must be an object.")
        if data.get("version") != SCHEMA_VERSION:
            raise AlarmError(f"Unsupported file version: {data.get('version')!r}")
        raw = data.get("alarms")
        if not isinstance(raw, list):
            raise AlarmError("'alarms' must be a list.")
        alarms = [Alarm.from_dict(item) for item in raw]
        ids = [a.id for a in alarms]
        if len(ids) != len(set(ids)):
            raise AlarmError("Duplicate alarm ids.")
        next_id = data.get("next_id", 1)
        if not isinstance(next_id, int) or isinstance(next_id, bool) or next_id < 1:
            raise AlarmError("'next_id' must be a positive integer.")
        return cls(alarms=alarms, next_id=max([next_id] + [i + 1 for i in ids]))


class Store:
    """Reads and writes a :class:`Database` at a given path."""

    def __init__(self, path: Path) -> None:
        """Create a store backed by ``path`` (the file need not exist yet)."""
        self.path = Path(path)
        self._warning: Optional[str] = None

    def read(self) -> Database:
        """Load the database; a missing file is empty, a corrupt one is backed up."""
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return Database()
        except OSError as exc:
            raise AlarmError(f"Cannot read {self.path}: {exc}")
        try:
            return Database.from_dict(json.loads(text))
        except (ValueError, AlarmError) as exc:
            backup = self._backup_corrupt()
            self._warning = (
                f"{self.path} was invalid ({exc}). "
                + (f"Moved it to {backup}" if backup else "Could not back it up")
                + " and started with an empty list."
            )
            return Database()

    def write(self, db: Database) -> None:
        """Atomically replace the file with ``db``."""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                dir=str(self.path.parent), prefix=self.path.name + ".", suffix=".tmp"
            )
        except OSError as exc:
            raise AlarmError(f"Cannot write {self.path}: {exc}")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(db.to_dict(), handle, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, self.path)
        except OSError as exc:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise AlarmError(f"Cannot write {self.path}: {exc}")

    def update(self, func: Callable[[Database], T]) -> T:
        """Read, apply ``func(db)``, write back, and return func's result.

        If ``func`` raises, nothing is written. There is no cross-process
        locking: the read-modify-write window is a few milliseconds.
        """
        db = self.read()
        result = func(db)
        self.write(db)
        return result

    def signature(self) -> Optional[Tuple[int, int]]:
        """Return ``(mtime_ns, size)`` of the file, or None if it is missing.

        The engine compares signatures to notice edits made by other processes.
        """
        try:
            stat = self.path.stat()
        except OSError:
            return None
        return (stat.st_mtime_ns, stat.st_size)

    def take_warning(self) -> Optional[str]:
        """Return (and clear) the pending corruption warning, if any."""
        warning, self._warning = self._warning, None
        return warning

    def _backup_corrupt(self) -> Optional[Path]:
        """Rename the bad file out of the way; return its new path or None."""
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S%f")
        backup = self.path.with_name(f"{self.path.name}.corrupt-{stamp}")
        try:
            os.replace(self.path, backup)
        except OSError:
            return None
        return backup
