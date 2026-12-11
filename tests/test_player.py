"""Tests for alarmclock.player (WAV generation, backend choice, looping)."""

import io
import os
import tempfile
import threading
import time
import unittest
import wave

from alarmclock.player import (
    BackendError,
    BellBackend,
    Player,
    SubprocessBackend,
    WinsoundBackend,
    detect_backend,
    make_beep_wav,
)


class FakeBackend:
    """Counts plays; can be told to fail."""

    needs_file = False

    def __init__(self, fail=False):
        """Configure whether play_once raises BackendError."""
        self.fail = fail
        self.plays = 0
        self.stopped = 0
        self.played = threading.Event()

    def play_once(self, wav_path):
        """Record a play, or fail on demand."""
        if self.fail:
            raise BackendError("no sound")
        self.plays += 1
        self.played.set()

    def stop(self):
        """Record a stop."""
        self.stopped += 1


class WavTests(unittest.TestCase):
    """make_beep_wav writes a valid file."""

    def test_valid_wav(self):
        """The file is mono 16-bit PCM of plausible length."""
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "a.wav")
            make_beep_wav(path)
            with wave.open(path, "rb") as w:
                self.assertEqual((w.getnchannels(), w.getsampwidth()), (1, 2))
                seconds = w.getnframes() / w.getframerate()
            self.assertGreater(seconds, 1.0)
            self.assertLess(seconds, 3.0)


class DetectTests(unittest.TestCase):
    """detect_backend picks per OS and falls back to the bell."""

    def test_macos(self):
        """macOS with afplay uses a subprocess backend."""
        b = detect_backend("Darwin", which=lambda n: "/usr/bin/afplay" if n == "afplay" else None)
        self.assertIsInstance(b, SubprocessBackend)

    def test_linux_prefers_paplay_then_aplay(self):
        """Linux tries paplay first, then aplay, then the bell."""
        both = detect_backend("Linux", which=lambda n: "/x/" + n)
        self.assertEqual(both._command, ["paplay"])
        only_aplay = detect_backend("Linux", which=lambda n: "/x/aplay" if n == "aplay" else None)
        self.assertEqual(only_aplay._command, ["aplay", "-q"])
        self.assertIsInstance(detect_backend("Linux", which=lambda n: None), BellBackend)

    def test_windows_uses_winsound_module(self):
        """Windows wraps the supplied winsound module."""
        self.assertIsInstance(detect_backend("Windows", winsound_module=object()), WinsoundBackend)

    def test_unknown_system_falls_back(self):
        """Unknown platforms use the bell."""
        self.assertIsInstance(detect_backend("Plan9", which=lambda n: "/x"), BellBackend)


class BackendTests(unittest.TestCase):
    """Individual backends behave sensibly."""

    def test_bell_writes_bell_char(self):
        """The bell backend writes BEL to its stream."""
        stream = io.StringIO()
        BellBackend(stream).play_once(None)
        self.assertEqual(stream.getvalue(), "\a")

    def test_subprocess_missing_binary_raises(self):
        """A missing executable becomes BackendError."""
        with self.assertRaises(BackendError):
            SubprocessBackend(["definitely-not-a-real-binary-xyz"]).play_once("a.wav")

    def test_subprocess_nonzero_exit_raises(self):
        """A failing command becomes BackendError."""
        import sys
        with self.assertRaises(BackendError):
            SubprocessBackend([sys.executable, "-c", "import sys; sys.exit(3)", "--"]).play_once("x")

    def test_winsound_wrapper(self):
        """WinsoundBackend calls PlaySound with the file, and purge on stop."""
        calls = []

        class Module:
            """Minimal fake winsound."""

            SND_FILENAME = 1
            SND_PURGE = 2

            @staticmethod
            def PlaySound(arg, flags):
                """Record the call."""
                calls.append((arg, flags))

        backend = WinsoundBackend(Module)
        backend.play_once("a.wav")
        backend.stop()
        self.assertEqual(calls, [("a.wav", 1), (None, 2)])


class PlayerTests(unittest.TestCase):
    """Player loops, stops, and degrades gracefully."""

    def test_loops_until_stopped(self):
        """The backend is played repeatedly and stops on stop()."""
        backend = FakeBackend()
        player = Player(backend, gap=0.001)
        player.start()
        self.assertTrue(backend.played.wait(2))
        time.sleep(0.05)
        self.assertTrue(player.is_playing)
        player.stop()
        self.assertFalse(player.is_playing)
        self.assertGreaterEqual(backend.plays, 2)
        self.assertGreaterEqual(backend.stopped, 1)
        count = backend.plays
        time.sleep(0.05)
        self.assertEqual(backend.plays, count)

    def test_start_is_idempotent(self):
        """Calling start twice does not create two loops."""
        player = Player(FakeBackend(), gap=0.001)
        player.start()
        thread = player._thread
        player.start()
        self.assertIs(player._thread, thread)
        player.stop()

    def test_stop_without_start_is_safe(self):
        """stop() before start() does nothing bad."""
        Player(FakeBackend()).stop()

    def test_failing_backend_falls_back_to_bell(self):
        """After a BackendError the player switches to the bell backend."""
        player = Player(FakeBackend(fail=True), gap=0.001)
        player.start()
        deadline = time.time() + 2
        while not isinstance(player._backend, BellBackend) and time.time() < deadline:
            time.sleep(0.01)
        player.stop()
        self.assertIsInstance(player._backend, BellBackend)

    def test_wav_created_for_file_backends_and_removed_on_close(self):
        """File-based backends get a temp WAV that close() deletes."""
        backend = FakeBackend()
        backend.needs_file = True
        player = Player(backend, gap=0.001)
        player.start()
        self.assertTrue(backend.played.wait(2))
        wav = player._wav
        self.assertTrue(os.path.exists(wav))
        player.close()
        self.assertFalse(os.path.exists(wav))


if __name__ == "__main__":
    unittest.main()
