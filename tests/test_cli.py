"""End-to-end tests of alarmclock.cli.main (one-shot commands and 'run')."""

import io
import unittest
from datetime import datetime

from alarmclock.cli import help_text, build_parser, main, render_list
from alarmclock.models import Alarm

from .helpers import START, FakeClock, FakePlayer, make_store


class CliTestCase(unittest.TestCase):
    """Base class: run main() against a temp file with a fake clock."""

    def setUp(self):
        """Pick a temp alarms file and a fake clock."""
        self.path = make_store(self).path
        self.clock = FakeClock()

    def run_cli(self, *argv, **kwargs):
        """Run main with captured streams; return (code, stdout, stderr)."""
        out, err = io.StringIO(), io.StringIO()
        code = main(["--file", str(self.path), *argv], clock=self.clock,
                    stdout=out, stderr=err, environ={}, **kwargs)
        return code, out.getvalue(), err.getvalue()


class HelpTests(CliTestCase):
    """The help command and friends."""

    def test_help_lists_every_command(self):
        """'help' mentions all commands, including prompt-only ones."""
        code, out, _ = self.run_cli("help")
        self.assertEqual(code, 0)
        for word in ["add", "list", "next", "edit", "remove", "enable", "disable",
                     "timer", "run", "help", "snooze", "dismiss", "quit"]:
            self.assertIn(word, out)
        self.assertIn("Examples", out)

    def test_no_command_shows_overview(self):
        """Running with no command prints the overview and succeeds."""
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0)
        self.assertIn("Available commands:", out)

    def test_help_topic(self):
        """'help add' shows that command's options."""
        code, out, _ = self.run_cli("help", "add")
        self.assertEqual(code, 0)
        self.assertIn("--repeat", out)

    def test_help_prompt_only_topic(self):
        """'help snooze' explains the prompt-only command."""
        code, out, _ = self.run_cli("help", "snooze")
        self.assertEqual(code, 0)
        self.assertIn("snooze ID [DURATION]", out)
        self.assertIn("alarm run", out)

    def test_help_unknown_topic(self):
        """Unknown topics are a user error (exit 1)."""
        code, _, err = self.run_cli("help", "bogus")
        self.assertEqual(code, 1)
        self.assertIn("Unknown command", err)

    def test_dash_h_and_version(self):
        """--help / --version exit with 0."""
        import contextlib
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            code, _, _ = self.run_cli("--help")
        self.assertEqual(code, 0)
        self.assertIn("usage", buf.getvalue().lower())
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            code, _, _ = self.run_cli("--version")
        self.assertEqual(code, 0)
        self.assertIn("alarm 1.", buf.getvalue())

    def test_help_text_in_shell_mode_hides_run(self):
        """The in-prompt overview has no 'run' row but has snooze."""
        text = help_text(None, build_parser(shell=True), in_shell=True)
        self.assertNotIn("  run ", text)
        self.assertIn("dismiss ID|all", text)


class ManagementTests(CliTestCase):
    """add / list / next / edit / enable / disable / remove / timer."""

    def test_add_and_list(self):
        """An added alarm appears in the table with its next ring."""
        code, out, _ = self.run_cli("add", "7:30pm", "--label", "Gym", "--repeat", "weekdays")
        self.assertEqual(code, 0)
        self.assertIn("Added alarm #1 at 19:30 (weekdays) 'Gym'.", out)
        self.assertIn("Next ring: Fri 2026-12-11 19:30 (in 2h 50m)", out)
        self.assertIn("alarm run", out)
        code, out, _ = self.run_cli("list")
        self.assertEqual(code, 0)
        self.assertIn("Gym", out)
        self.assertIn("weekdays", out)
        self.assertIn("enabled", out)
        self.assertIn("in 2h 50m", out)

    def test_list_empty(self):
        """An empty list suggests how to add one."""
        code, out, _ = self.run_cli("list")
        self.assertEqual(code, 0)
        self.assertIn("No alarms yet", out)

    def test_next(self):
        """'next' shows the soonest alarm, or says there is none."""
        self.assertIn("No upcoming alarms.", self.run_cli("next")[1])
        self.run_cli("add", "20:00", "-l", "late")
        self.run_cli("add", "17:00", "-l", "soon")
        out = self.run_cli("next")[1]
        self.assertIn("#2 'soon'", out)
        self.assertIn("in 20m", out)

    def test_edit_disable_enable_remove(self):
        """The management commands change stored state."""
        self.run_cli("add", "18:00")
        self.assertIn("Updated alarm #1 at 19:00", self.run_cli("edit", "1", "--time", "19:00", "-l", "X")[1])
        self.assertIn("Disabled alarm #1.", self.run_cli("disable", "1")[1])
        self.assertIn("disabled", self.run_cli("list")[1])
        self.assertIn("Enabled alarm #1.", self.run_cli("enable", "1")[1])
        self.assertIn("Removed alarm #1", self.run_cli("remove", "1")[1])
        self.assertIn("No alarms yet", self.run_cli("list")[1])

    def test_timer(self):
        """'timer' reports when it will ring and shows in the list as a timer."""
        code, out, _ = self.run_cli("timer", "10m", "--label", "Tea")
        self.assertEqual(code, 0)
        self.assertIn("Timer #1 'Tea' set for 10m (rings at 16:50:00).", out)
        self.assertIn("timer", self.run_cli("list")[1])

    def test_edit_without_options_is_error(self):
        """'edit 1' with nothing to change fails with a hint."""
        self.run_cli("add", "18:00")
        code, _, err = self.run_cli("edit", "1")
        self.assertEqual(code, 1)
        self.assertIn("Nothing to change", err)

    def test_persistence_between_invocations(self):
        """Separate main() calls share the file."""
        self.run_cli("add", "18:00")
        self.run_cli("add", "19:00")
        lines = self.run_cli("list")[1].splitlines()
        self.assertEqual(len(lines), 3)  # header + two alarms
        self.assertTrue(lines[2].startswith("2"))


class ErrorTests(CliTestCase):
    """User errors give messages, not tracebacks, and the right exit codes."""

    def test_bad_time(self):
        """An invalid time exits 1 with a hint on formats."""
        code, out, err = self.run_cli("add", "25:99")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("Invalid time", err)
        self.assertNotIn("Traceback", err)

    def test_unknown_id(self):
        """An unknown id exits 1."""
        code, _, err = self.run_cli("remove", "42")
        self.assertEqual(code, 1)
        self.assertIn("No alarm with id 42", err)

    def test_usage_errors_exit_2(self):
        """Argparse problems exit 2 with usage text."""
        for argv in (["bogus"], ["add"], ["remove", "abc"], ["list", "--nope"]):
            with self.subTest(argv=argv):
                code, _, err = self.run_cli(*argv)
                self.assertEqual(code, 2)
                self.assertIn("usage", err.lower())

    def test_run_is_not_a_prompt_command(self):
        """The in-prompt parser does not offer 'run'."""
        self.assertNotIn("run", build_parser(shell=True).subcommands)

    def test_corrupt_file_warns_and_continues(self):
        """A corrupt file is backed up with a warning, then work continues."""
        self.path.write_text("garbage")
        code, out, err = self.run_cli("list")
        self.assertEqual(code, 0)
        self.assertIn("No alarms yet", out)
        self.assertIn("warning", err)
        self.assertIn(".corrupt-", err)


class BrokenPipeTests(CliTestCase):
    """Piping output into a program that exits early must not traceback."""

    def test_broken_pipe_is_quiet(self):
        """A BrokenPipeError while printing gives exit 1 and no traceback."""

        class ClosedPipe(io.StringIO):
            """A stdout whose reader has gone away."""

            def write(self, text):
                """Fail like a closed pipe."""
                raise BrokenPipeError

        err = io.StringIO()
        code = main(["--file", str(self.path), "help"], clock=self.clock,
                    stdout=ClosedPipe(), stderr=err, environ={})
        self.assertEqual(code, 1)
        self.assertEqual(err.getvalue(), "")


class RenderTests(unittest.TestCase):
    """Table rendering."""

    def test_colour_only_when_requested(self):
        """ANSI codes appear only with color=True."""
        a = Alarm(id=1, time="07:00", days=[0])
        plain = "\n".join(render_list([a], START, color=False))
        coloured = "\n".join(render_list([a], START, color=True))
        self.assertNotIn("\033[", plain)
        self.assertIn("\033[32m", coloured)

    def test_overdue_status(self):
        """A past, still-active one-off is labelled overdue."""
        a = Alarm(id=1, time="07:00", fire_at="2026-12-11T07:00:00")
        self.assertIn("overdue", "\n".join(render_list([a], START)))


class RunCommandTests(CliTestCase):
    """'alarm run' end to end with scripted input."""

    def test_run_rings_and_snoozes(self):
        """Add an alarm, let it ring via the ticker, snooze it, then quit."""
        import threading
        self.run_cli("add", "16:41", "-l", "Wake")
        self.clock.set(datetime(2026, 12, 11, 16, 41, 3))
        player = FakePlayer()
        rang = threading.Event()
        original_start = player.start

        def start():
            """Signal that sound began."""
            original_start()
            rang.set()

        player.start = start
        sent = iter(["list", "snooze 1 2m"])

        def scripted(prompt):
            """Feed commands; wait for the ring before snoozing."""
            try:
                line = next(sent)
            except StopIteration:
                raise EOFError
            if line.startswith("snooze"):
                rang.wait(3)
            return line

        import contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            out, err = io.StringIO(), io.StringIO()
            code = main(["--file", str(self.path), "run"], clock=self.clock, stdout=out,
                        stderr=err, input_fn=scripted, player=player, tick_interval=0.01, environ={})
        self.assertEqual(code, 0)
        shown = buf.getvalue()
        self.assertIn("*** ALARM #1 RINGING [2026-12-11 16:41:03] ***", shown)
        self.assertIn("Label: Wake", shown)
        self.assertIn("Alarm #1 snoozed for 2m", shown)
        self.assertTrue(player.closed)


if __name__ == "__main__":
    unittest.main()
