"""Sound playback with zero third-party dependencies.

A short beep pattern is synthesised into a WAV file (standard ``wave`` module)
and looped by the first backend that works on this machine:

========  ==========================================
Windows   ``winsound`` (standard library)
macOS     ``afplay``
Linux     ``paplay`` then ``aplay``
fallback  the terminal bell character (``\\a``)
========  ==========================================

The bell fallback guarantees there is *always* some audible/visible alert. If a
backend fails while playing, the player silently drops down to the bell.
"""

from __future__ import annotations

import math
import os
import platform as _platform
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import wave
from typing import Callable, List, Optional, TextIO


class BackendError(Exception):
    """Raised by a backend when it cannot play sound."""


def make_beep_wav(path: str, sample_rate: int = 22050) -> None:
    """Write a ~1.5 s alarm pattern (three beeps and a pause) to ``path``."""
    frames = bytearray()

    def tone(freq: float, seconds: float) -> None:
        """Append a sine tone with a short fade to avoid clicks."""
        count = int(sample_rate * seconds)
        fade = max(1, int(sample_rate * 0.01))
        for i in range(count):
            envelope = min(1.0, i / fade, (count - i) / fade)
            value = int(20000 * envelope * math.sin(2 * math.pi * freq * i / sample_rate))
            frames.extend(struct.pack("<h", value))

    def silence(seconds: float) -> None:
        """Append silence."""
        frames.extend(b"\x00\x00" * int(sample_rate * seconds))

    for _ in range(3):
        tone(880.0, 0.15)
        silence(0.1)
    silence(0.7)
    with wave.open(path, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(sample_rate)
        out.writeframes(bytes(frames))


class BellBackend:
    """Fallback backend: write the terminal bell character."""

    needs_file = False

    def __init__(self, stream: Optional[TextIO] = None) -> None:
        """Use ``stream`` (default: stdout) for the bell."""
        self._stream = stream

    def play_once(self, wav_path: Optional[str]) -> None:
        """Emit one bell."""
        stream = self._stream or sys.stdout
        try:
            stream.write("\a")
            stream.flush()
        except (OSError, ValueError):
            pass

    def stop(self) -> None:
        """Nothing to interrupt."""


class SubprocessBackend:
    """Play the WAV by running an external command (afplay, paplay, aplay)."""

    needs_file = True

    def __init__(self, command: List[str]) -> None:
        """Remember the command prefix; the WAV path is appended per play."""
        self._command = command
        self._proc: Optional["subprocess.Popen[bytes]"] = None
        self._stopped = False

    def play_once(self, wav_path: Optional[str]) -> None:
        """Play the file once, blocking until it ends or :meth:`stop`."""
        self._stopped = False
        try:
            self._proc = subprocess.Popen(
                self._command + [str(wav_path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            code = self._proc.wait()
        except OSError as exc:
            raise BackendError(str(exc))
        if code != 0 and not self._stopped:
            raise BackendError(f"{self._command[0]} exited with status {code}")

    def stop(self) -> None:
        """Terminate the running player process, if any."""
        self._stopped = True
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass


class WinsoundBackend:
    """Windows backend using the standard-library ``winsound`` module."""

    needs_file = True

    def __init__(self, module) -> None:
        """Wrap a ``winsound``-like module (injectable for tests)."""
        self._winsound = module

    def play_once(self, wav_path: Optional[str]) -> None:
        """Play the WAV synchronously."""
        try:
            self._winsound.PlaySound(wav_path, self._winsound.SND_FILENAME)
        except (RuntimeError, OSError) as exc:
            raise BackendError(str(exc))

    def stop(self) -> None:
        """Purge any sound that is currently playing."""
        try:
            self._winsound.PlaySound(None, self._winsound.SND_PURGE)
        except (RuntimeError, OSError):
            pass


def detect_backend(
    system: Optional[str] = None,
    which: Optional[Callable[[str], Optional[str]]] = None,
    winsound_module=None,
    stream: Optional[TextIO] = None,
):
    """Pick the best available backend for this machine.

    Args:
        system: ``platform.system()`` value (injectable for tests).
        which: Function like :func:`shutil.which`.
        winsound_module: Module to use instead of importing ``winsound``.
        stream: Stream for the bell fallback.
    """
    system = system or _platform.system()
    which = which or shutil.which
    if system == "Windows":
        module = winsound_module
        if module is None:
            try:
                import winsound as module  # type: ignore
            except ImportError:
                module = None
        if module is not None:
            return WinsoundBackend(module)
    elif system == "Darwin":
        if which("afplay"):
            return SubprocessBackend(["afplay"])
    elif system == "Linux":
        if which("paplay"):
            return SubprocessBackend(["paplay"])
        if which("aplay"):
            return SubprocessBackend(["aplay", "-q"])
    return BellBackend(stream)


class Player:
    """Loops an alert sound on a background thread until stopped."""

    def __init__(self, backend=None, gap: float = 0.3) -> None:
        """Create a player.

        Args:
            backend: Object with ``play_once``/``stop``/``needs_file``; if None
                one is detected on first :meth:`start`.
            gap: Pause in seconds between repetitions.
        """
        self._backend = backend
        self._gap = gap
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._tmpdir: Optional[str] = None
        self._wav: Optional[str] = None

    @property
    def is_playing(self) -> bool:
        """Return True while the loop thread is running."""
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        """Begin looping the alert (no-op if already playing)."""
        with self._lock:
            if self.is_playing:
                return
            if self._backend is None:
                self._backend = detect_backend()
            self._ensure_wav()
            self._stop_event.clear()
            self._thread = threading.Thread(target=self._loop, daemon=True)
            self._thread.start()

    def stop(self) -> None:
        """Stop the loop and silence the backend (no-op if not playing)."""
        with self._lock:
            thread = self._thread
            self._stop_event.set()
            if self._backend is not None:
                self._backend.stop()
        if thread is not None:
            thread.join(timeout=2)
        self._thread = None

    def close(self) -> None:
        """Stop playback and delete the temporary WAV file."""
        self.stop()
        if self._tmpdir:
            shutil.rmtree(self._tmpdir, ignore_errors=True)
            self._tmpdir = None
            self._wav = None

    def _ensure_wav(self) -> None:
        """Create the temp WAV if the backend needs a file and none exists."""
        if getattr(self._backend, "needs_file", False) and self._wav is None:
            try:
                self._tmpdir = tempfile.mkdtemp(prefix="alarmclock-")
                self._wav = os.path.join(self._tmpdir, "alarm.wav")
                make_beep_wav(self._wav)
            except OSError:
                self._backend = BellBackend()

    def _loop(self) -> None:
        """Thread body: play, pause, repeat; fall back to the bell on failure."""
        while not self._stop_event.is_set():
            try:
                self._backend.play_once(self._wav)
            except BackendError:
                self._backend = BellBackend()
            self._stop_event.wait(self._gap)
