"""Tests for alarmclock.shell: banner format, snooze/dismiss commands, loop."""

import unittest
from datetime import datetime

from alarmclock import service
from alarmclock.cli import Context
from alarmclock.engine import Engine
from alarmclock.shell import PROMPT, Shell, render_event

from .helpers import START, FakeClock, FakePlayer, make_store


class ShellTestCase(unittest.TestCase):
    """Base class: a shell wired to fakes, with captured output."""

    def setUp(self):
        """Build store, clock, player, engine and a shell writing to a list."""
        self.store = make_store(self)
        self.clock = FakeClock()
        self.player = FakePlayer()
        self.engine = Engine(self.store, self.clock, self.player)
        self.chunks = []
        ctx = Context(self.store, self.clock, print, print)
        self.shell = Shell(self.engine, ctx, input_fn=None, write=self.chunks.append,
                           tick_interval=0.01)

    @property
    def text(self):
        """Everything written so far, joined."""
        return "".join(self.chunks)

    def ring_alarm_one(self):
        """Create alarm #1 for 16:42 and tick at 16:42:42 so it rings."""
        service.add_alarm(self.store, self.clock(), "16:42")
        self.clock.set(datetime(2026, 12, 11, 16, 42, 42))
        return self.shell.poll()


class BannerTests(ShellTestCase):
    """The ringing banner matches the agreed format."""

    def test_exact_banner_and_prompt(self):
        """Banner text, action hint and re-printed prompt are exact."""
        self.ring_alarm_one()
        self.assertEqual(
            self.text,
            "\n*** ALARM #1 RINGING [2026-12-11 16:42:42] ***\n"
            "    Label: (no label)\n"
            "    Action: run 'snooze 1 [duration]' or 'dismiss 1'\n"
            "alarm> ",
        )

    def test_banner_shows_label(self):
        """A label is shown instead of '(no label)'."""
        service.add_alarm(self.store, self.clock(), "16:42", label="Gym")
        self.clock.set(datetime(2026, 12, 11, 16, 42))
        self.shell.poll()
        self.assertIn("    Label: Gym\n", self.text)

    def test_timer_banner_says_timer(self):
        """Timers are announced as TIMER."""
        service.add_timer(self.store, self.clock(), "1m")
        self.clock.advance(minutes=1)
        self.shell.poll()
        self.assertIn("*** TIMER #1 RINGING", self.text)

    def test_missed_banner(self):
        """Missed alarms are announced without snooze instructions."""
        service.add_alarm(self.store, self.clock(), "16:42")
        self.clock.set(datetime(2026, 12, 11, 20, 0))
        self.shell.poll()
        self.assertIn("*** ALARM #1 MISSED", self.text)
        self.assertNotIn("snooze", self.text)

    def test_quiet_poll_prints_nothing(self):
        """No event means no output (the prompt is not spammed)."""
        self.shell.poll()
        self.assertEqual(self.text, "")

    def test_render_event_pure(self):
        """render_event is a pure function of the event."""
        self.ring_alarm_one()
        self.engine.dismiss(1)
        service.add_alarm(self.store, self.clock(), "17:00")
        self.clock.set(datetime(2026, 12, 11, 17, 0))
        event = self.engine.tick()[0]
        self.assertTrue(render_event(event).startswith("\n*** ALARM #2 RINGING"))


class CommandTests(ShellTestCase):
    """Typed commands."""

    def test_snooze_default(self):
        """'snooze 1' uses the alarm's snooze length and reports it."""
        self.ring_alarm_one()
        self.chunks.clear()
        self.assertTrue(self.shell.handle_line("snooze 1"))
        self.assertIn("Alarm #1 snoozed for 5m (rings again at 16:47:42).", self.text)
        self.assertFalse(self.player.playing)

    def test_snooze_with_duration_forms(self):
        """Durations like 10m and bare 10 both mean ten minutes."""
        self.ring_alarm_one()
        self.shell.handle_line("snooze 1 10m")
        self.assertIn("rings again at 16:52:42", self.text)
        self.clock.set(datetime(2026, 12, 11, 16, 52, 42))
        self.shell.poll()
        self.chunks.clear()
        self.shell.handle_line("snooze #1 3")
        self.assertIn("rings again at 16:55:42", self.text)

    def test_dismiss(self):
        """'dismiss 1' stops the alarm."""
        self.ring_alarm_one()
        self.chunks.clear()
        self.shell.handle_line("dismiss 1")
        self.assertIn("Alarm #1 dismissed.", self.text)
        self.assertFalse(self.player.playing)

    def test_dismiss_all(self):
        """'dismiss all' clears everything; with nothing ringing it says so."""
        self.ring_alarm_one()
        self.chunks.clear()
        self.shell.handle_line("dismiss all")
        self.assertIn("Dismissed #1.", self.text)
        self.chunks.clear()
        self.shell.handle_line("dismiss all")
        self.assertIn("Nothing is ringing.", self.text)

    def test_errors_are_friendly(self):
        """Bad input prints 'error:' and keeps the shell alive."""
        for line in ["snooze", "snooze x", "snooze 1 zzz", "snooze 9", "dismiss 9",
                     "dismiss", "frobnicate", "add", "remove 99", "'unterminated"]:
            with self.subTest(line=line):
                self.chunks.clear()
                self.assertTrue(self.shell.handle_line(line))
                self.assertIn("error:", self.text)
                self.assertNotIn("Traceback", self.text)

    def test_ringing_command(self):
        """'ringing' lists ringing and snoozed alarms."""
        self.shell.handle_line("ringing")
        self.assertIn("Nothing is ringing.", self.text)
        self.ring_alarm_one()
        self.chunks.clear()
        self.shell.handle_line("ringing")
        self.assertIn("#1 RINGING", self.text)
        self.shell.handle_line("snooze 1")
        self.chunks.clear()
        self.shell.handle_line("ringing")
        self.assertIn("#1 snoozed until 16:47:42", self.text)

    def test_shared_commands_work_in_shell(self):
        """add/list/help are available inside the prompt."""
        self.shell.handle_line("add 18:00 --label Dinner")
        self.shell.handle_line("list")
        self.assertIn("Dinner", self.text)
        self.assertNotIn("Tip:", self.text)  # tips are CLI-only
        self.chunks.clear()
        self.shell.handle_line("help")
        self.assertIn("snooze ID [DURATION]", self.text)
        self.assertNotIn("\n  run ", self.text)

    def test_run_inside_shell(self):
        """'run' inside the prompt explains it is already running."""
        self.shell.handle_line("run")
        self.assertIn("already running", self.text)

    def test_blank_line_and_quit(self):
        """Blank lines are ignored; quit/exit end the loop."""
        self.assertTrue(self.shell.handle_line("   "))
        self.assertFalse(self.shell.handle_line("quit"))
        self.assertFalse(self.shell.handle_line("EXIT"))

    def test_help_flag_does_not_kill_shell(self):
        """'add -h' prints usage and the shell continues."""
        import contextlib, io
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            self.assertTrue(self.shell.handle_line("add -h"))
        self.assertIn("usage", buf.getvalue().lower())


class RunLoopTests(ShellTestCase):
    """The full run() loop with scripted input."""

    def test_run_until_quit(self):
        """run() processes lines, then exits 0 and shuts the player down."""
        lines = iter(["add 18:00", "list", "quit"])
        self.shell._input = lambda prompt: next(lines)
        self.assertEqual(self.shell.run(), 0)
        self.assertIn("Alarm clock running", self.text)
        self.assertIn("Bye.", self.text)
        self.assertTrue(self.player.closed)

    def test_run_ends_on_eof(self):
        """Ctrl-D (EOF) exits cleanly."""
        def eof(prompt):
            """Simulate end of input."""
            raise EOFError
        self.shell._input = eof
        self.assertEqual(self.shell.run(), 0)

    def test_run_ends_on_ctrl_c(self):
        """Ctrl-C exits cleanly."""
        def interrupt(prompt):
            """Simulate Ctrl-C."""
            raise KeyboardInterrupt
        self.shell._input = interrupt
        self.assertEqual(self.shell.run(), 0)

    def test_ticker_thread_rings_alarm(self):
        """While waiting for input, the background ticker prints the banner."""
        import threading
        service.add_alarm(self.store, self.clock(), "16:42")
        self.clock.set(datetime(2026, 12, 11, 16, 42, 5))
        rang = threading.Event()
        original = self.shell._raw_write

        def watch(text):
            """Capture output and signal when the banner appears."""
            original(text)
            if "RINGING" in text:
                rang.set()

        self.shell._raw_write = watch
        lines = iter(["ringing"])

        def scripted(prompt):
            """Wait for the banner, then dismiss it and quit."""
            try:
                return next(lines)
            except StopIteration:
                rang.wait(3)
                raise EOFError

        self.shell._input = scripted
        self.shell.run()
        self.assertTrue(rang.is_set())
        self.assertIn("*** ALARM #1 RINGING", self.text)


if __name__ == "__main__":
    unittest.main()
