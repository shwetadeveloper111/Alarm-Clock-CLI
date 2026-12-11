"""Command-line interface: argument parsing, output formatting, dispatch.

The same parser and :func:`dispatch` are used in two places:

* one-shot use from the OS shell: ``alarm add 7:30``
* inside the interactive prompt started by ``alarm run`` (``alarm> add 7:30``),
  where the extra commands ``snooze``, ``dismiss``, ``ringing`` and ``quit``
  are handled by :mod:`alarmclock.shell`.

Exit codes: 0 success, 1 user error, 2 usage error, 130 interrupted.
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional, TextIO

from . import __version__, service
from .errors import AlarmError, UsageError
from .models import STATUS_ACTIVE, Alarm
from .schedule import format_delta, next_fire
from .storage import Store, default_path
from .timeparse import format_days

# (name, synopsis, one-line summary) shown by the `help` command.
COMMANDS = (
    ("add", "add TIME [-l LABEL] [-r REPEAT] [-s SNOOZE]",
     "Create an alarm, e.g.  add 7:30pm -l Gym -r weekdays"),
    ("list", "list", "Show all alarms with status and time until the next ring"),
    ("next", "next", "Show only the next alarm that will ring"),
    ("edit", "edit ID [-t TIME] [-r REPEAT] [-l LABEL] [-s SNOOZE]",
     "Change an existing alarm"),
    ("remove", "remove ID", "Delete an alarm"),
    ("enable", "enable ID", "Turn an alarm back on"),
    ("disable", "disable ID", "Turn an alarm off without deleting it"),
    ("timer", "timer DURATION [-l LABEL]", "Countdown that rings later, e.g.  timer 1h30m"),
    ("run", "run", "Start the live clock; alarms only ring while it is open"),
    ("help", "help [COMMAND]", "Show this overview, or details for one command"),
)

# Commands that exist only inside the interactive `alarm run` prompt.
SHELL_COMMANDS = (
    ("snooze", "snooze ID [DURATION]",
     "Silence a ringing alarm; it rings again after DURATION (default: its snooze, 5m)"),
    ("dismiss", "dismiss ID|all", "Stop a ringing alarm"),
    ("ringing", "ringing", "Show alarms that are ringing or snoozed right now"),
    ("quit", "quit", "Stop the clock and leave (also: exit, Ctrl-D)"),
)

HELP_FOOTER = """\
Time formats    07:30   19:30   7:30pm   7pm
Durations       90s   10m   1h30m   (snooze also accepts a bare number = minutes)
Repeat rules    once (default), daily, weekdays, weekends, mon,wed,fri, mon-fri

Examples
  alarm add 07:30 --label "Gym" --repeat weekdays
  alarm timer 10m --label "Tea"
  alarm list
  alarm run          (then type 'snooze 1' or 'dismiss 1' when an alarm rings)"""


class ParserExit(Exception):
    """Raised instead of ``sys.exit`` when argparse wants to stop (e.g. -h)."""

    def __init__(self, status: int, message: Optional[str] = None) -> None:
        """Store the exit status and an optional message for stderr."""
        super().__init__(message or "")
        self.status = status
        self.message = message


class ArgumentParser(argparse.ArgumentParser):
    """argparse parser that raises exceptions instead of exiting the process."""

    def error(self, message: str):  # type: ignore[override]
        """Raise a UsageError (with usage text) instead of printing and exiting."""
        raise UsageError(f"{message}\n\n{self.format_usage().strip()}")

    def exit(self, status: int = 0, message: Optional[str] = None):  # type: ignore[override]
        """Raise ParserExit instead of terminating the interpreter."""
        raise ParserExit(status, message)


@dataclass
class Context:
    """Everything a command needs: storage, clock and output channels."""

    store: Store
    clock: Callable[[], datetime]
    out: Callable[[str], None]
    err: Callable[[str], None]
    color: bool = False
    in_shell: bool = False


def build_parser(shell: bool = False) -> ArgumentParser:
    """Build the argparse parser.

    Args:
        shell: True for the in-prompt variant (no ``--file``, no ``run``).
    """
    parser = ArgumentParser(
        prog="alarm",
        description="A small alarm clock for the terminal. Type 'alarm help' for a command overview.",
        add_help=True,
    )
    if not shell:
        parser.add_argument("--file", help="alarms JSON file (default: per-user config dir; env ALARMCLOCK_FILE)")
        parser.add_argument("--no-color", action="store_true", help="disable coloured output")
        parser.add_argument("--version", action="version", version=f"alarm {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    p = sub.add_parser("add", help="create an alarm", description="Create an alarm.")
    p.add_argument("time", help="07:30, 19:30, 7:30pm or 7pm")
    p.add_argument("-l", "--label", default="", help="text shown when ringing")
    p.add_argument("-r", "--repeat", default="once",
                   help="once (default), daily, weekdays, weekends, mon,wed,fri or mon-fri")
    p.add_argument("-s", "--snooze", help="snooze length, e.g. 10 or 10m (default 5m)")

    sub.add_parser("list", help="show all alarms", description="Show all alarms.")
    sub.add_parser("next", help="show the next alarm", description="Show the next alarm to ring.")

    p = sub.add_parser("edit", help="change an alarm", description="Change an alarm; only given options change.")
    p.add_argument("id", type=int)
    p.add_argument("-t", "--time", help="new time of day")
    p.add_argument("-r", "--repeat", help="new repeat rule")
    p.add_argument("-l", "--label", help="new label (use '' to clear)")
    p.add_argument("-s", "--snooze", help="new snooze length")

    for name, text in (("remove", "delete an alarm"), ("enable", "enable an alarm"),
                       ("disable", "disable an alarm")):
        p = sub.add_parser(name, help=text, description=text.capitalize() + ".")
        p.add_argument("id", type=int)

    p = sub.add_parser("timer", help="set a countdown timer", description="Set a countdown timer.")
    p.add_argument("duration", help="90s, 10m or 1h30m")
    p.add_argument("-l", "--label", default="", help="text shown when ringing")
    p.add_argument("-s", "--snooze", help="snooze length, e.g. 2m")

    p = sub.add_parser("help", help="show available commands", description="Show available commands.")
    p.add_argument("topic", nargs="?", help="command to describe")

    if not shell:
        sub.add_parser("run", help="start the live clock",
                       description="Start the live clock with an interactive prompt. "
                                   "Alarms ring only while this is running in an open terminal.")
    parser.subcommands = sub.choices  # type: ignore[attr-defined]
    return parser


def paint(text: str, code: str, enabled: bool) -> str:
    """Wrap ``text`` in an ANSI colour ``code`` when ``enabled``."""
    return f"\033[{code}m{text}\033[0m" if enabled else text


def help_text(topic: Optional[str], parser: ArgumentParser, in_shell: bool = False) -> str:
    """Return the help overview, or details for one command.

    Args:
        topic: Command name, or None for the overview.
        parser: The parser whose sub-commands are described.
        in_shell: Show the prompt flavour (no ``run``; includes shell commands).
    """
    shell_map = {name: (syn, text) for name, syn, text in SHELL_COMMANDS}
    if topic:
        topic = topic.lower()
        if topic in parser.subcommands:  # type: ignore[attr-defined]
            return parser.subcommands[topic].format_help().rstrip()  # type: ignore[attr-defined]
        if topic in shell_map:
            syn, text = shell_map[topic]
            extra = "" if in_shell else "\n(Only available inside the prompt started by 'alarm run'.)"
            return f"usage: {syn}\n\n{text}{extra}"
        if topic == "run":
            return "usage: alarm run\n\nStart the live clock; alarms only ring while it is open."
        raise AlarmError(f"Unknown command {topic!r}. Type 'help' to list commands.")
    rows = [c for c in COMMANDS if not (in_shell and c[0] == "run")]
    if in_shell:
        rows += list(SHELL_COMMANDS)
    width = max(len(syn) for _, syn, _ in rows)
    lines = ["Available commands:"]
    lines += [f"  {syn.ljust(width)}  {text}" for _, syn, text in rows]
    if not in_shell:
        lines += ["", "Inside 'alarm run' you can also use:"]
        lines += [f"  {syn.ljust(width)}  {text}" for _, syn, text in SHELL_COMMANDS]
    lines += ["", "Use 'help COMMAND' for details on one command.", "", HELP_FOOTER]
    return "\n".join(lines)


def _ring_line(alarm: Alarm, now: datetime) -> str:
    """Describe when ``alarm`` rings next, e.g. ``Fri 2026-12-11 16:42 (in 2m)``."""
    moment = next_fire(alarm, now)
    if moment is None:
        return "-"
    return f"{moment:%a %Y-%m-%d %H:%M} (in {format_delta(moment - now)})"


def _status(alarm: Alarm, now: datetime) -> str:
    """Return the status word for the list table."""
    if alarm.status != STATUS_ACTIVE:
        return alarm.status
    if not alarm.enabled:
        return "disabled"
    moment = alarm.fire_datetime
    if moment is not None and moment <= now:
        return "overdue"
    return "enabled"


def render_list(alarms: List[Alarm], now: datetime, color: bool = False) -> List[str]:
    """Format alarms as an aligned table; return the lines."""
    if not alarms:
        return ['No alarms yet. Create one with: add 7:30 --label "Gym"']
    headers = ("ID", "TIME", "REPEAT", "TYPE", "STATUS", "LABEL", "NEXT RING")
    rows = []
    for a in alarms:
        rows.append((str(a.id), a.time, format_days(a.days), a.kind, _status(a, now),
                     a.label or "(no label)", _ring_line(a, now)))
    widths = [max(len(h), *(len(r[i]) for r in rows)) for i, h in enumerate(headers)]
    colors = {"enabled": "32", "disabled": "90", "done": "90", "missed": "31", "overdue": "33"}
    lines = ["  ".join(h.ljust(w) for h, w in zip(headers, widths)).rstrip()]
    for row in rows:
        cells = []
        for i, (value, width) in enumerate(zip(row, widths)):
            cell = value.ljust(width)
            if i == 4:
                cell = paint(cell, colors.get(value, "0"), color)
            cells.append(cell)
        lines.append("  ".join(cells).rstrip())
    return lines


def _describe(alarm: Alarm) -> str:
    """Short description such as ``alarm #1 at 07:30 (weekdays) 'Gym'``."""
    label = f" '{alarm.label}'" if alarm.label else ""
    return f"{alarm.kind} #{alarm.id} at {alarm.time} ({format_days(alarm.days)}){label}"


def _next_ring_note(alarm: Alarm, now: datetime) -> str:
    """Return ``Next ring: ...`` or an empty string if it will not ring."""
    moment = next_fire(alarm, now)
    if moment is None:
        return ""
    return f"Next ring: {moment:%a %Y-%m-%d %H:%M} (in {format_delta(moment - now)})"


def dispatch(args: argparse.Namespace, ctx: Context, parser: ArgumentParser) -> int:
    """Execute a parsed (non-``run``) command and return an exit code."""
    now = ctx.clock()
    store, out, cmd = ctx.store, ctx.out, args.command

    if cmd == "add":
        alarm = service.add_alarm(store, now, args.time, args.label, args.repeat, args.snooze)
        out(f"Added {_describe(alarm)}.")
        out(_next_ring_note(alarm, now))
        if not ctx.in_shell:
            out("Tip: alarms only ring while 'alarm run' is open in a terminal.")
    elif cmd == "list":
        for line in render_list(service.list_alarms(store), now, ctx.color):
            out(line)
    elif cmd == "next":
        best = service.upcoming(store, now)
        if best is None:
            out("No upcoming alarms.")
        else:
            alarm, moment = best
            label = f" '{alarm.label}'" if alarm.label else ""
            out(f"Next: {alarm.kind} #{alarm.id}{label} - "
                f"{moment:%a %Y-%m-%d %H:%M} (in {format_delta(moment - now)})")
    elif cmd == "edit":
        alarm = service.edit_alarm(store, now, args.id, args.time, args.label, args.repeat, args.snooze)
        out(f"Updated {_describe(alarm)}.")
        note = _next_ring_note(alarm, now)
        if note:
            out(note)
    elif cmd == "remove":
        alarm = service.remove_alarm(store, args.id)
        out(f"Removed {_describe(alarm)}.")
    elif cmd in ("enable", "disable"):
        alarm = service.set_enabled(store, now, args.id, cmd == "enable")
        out(f"{cmd.capitalize()}d {alarm.kind} #{alarm.id}.")
        note = _next_ring_note(alarm, now) if cmd == "enable" else ""
        if note:
            out(note)
    elif cmd == "timer":
        alarm = service.add_timer(store, now, args.duration, args.label, args.snooze)
        label = f" '{alarm.label}'" if alarm.label else ""
        out(f"Timer #{alarm.id}{label} set for {args.duration} "
            f"(rings at {alarm.fire_datetime:%H:%M:%S}).")
        if not ctx.in_shell:
            out("Tip: timers only ring while 'alarm run' is open in a terminal.")
    elif cmd == "help":
        out(help_text(args.topic, parser, ctx.in_shell))
    else:  # pragma: no cover - argparse guarantees a known command
        raise UsageError(f"Unknown command {cmd!r}")
    return 0


def main(
    argv: Optional[List[str]] = None,
    *,
    clock: Optional[Callable[[], datetime]] = None,
    stdout: Optional[TextIO] = None,
    stderr: Optional[TextIO] = None,
    input_fn: Optional[Callable[[str], str]] = None,
    player=None,
    tick_interval: float = 1.0,
    environ: Optional[Mapping[str, str]] = None,
) -> int:
    """Program entry point; returns the process exit code.

    All collaborators (clock, streams, input, sound player, environment) can be
    injected, which is how the test-suite drives the whole application.
    """
    stdout = stdout or sys.stdout
    stderr = stderr or sys.stderr
    environ = os.environ if environ is None else environ
    clock = clock or datetime.now

    def out(text: str) -> None:
        """Print a line to the chosen stdout."""
        print(text, file=stdout)

    def err(text: str) -> None:
        """Print a line to the chosen stderr."""
        print(text, file=stderr)

    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except UsageError as exc:
        err(f"alarm: error: {exc}")
        return 2
    except ParserExit as exc:
        if exc.message:
            stream = stdout if exc.status == 0 else stderr
            stream.write(exc.message)
        return exc.status

    path = Path(args.file).expanduser() if args.file else default_path(environ)
    color = (
        not args.no_color
        and "NO_COLOR" not in environ
        and getattr(stdout, "isatty", lambda: False)()
    )
    ctx = Context(Store(path), clock, out, err, color=color)
    try:
        if args.command is None:
            out(help_text(None, parser))
            return 0
        if args.command == "run":
            from .shell import run_interactive

            return run_interactive(ctx, input_fn=input_fn, player=player, tick_interval=tick_interval)
        return dispatch(args, ctx, parser)
    except ParserExit as exc:
        return exc.status
    except AlarmError as exc:
        err(f"alarm: error: {exc}")
        return 1
    except KeyboardInterrupt:
        err("")
        return 130
    except BrokenPipeError:
        # Output was piped to something that closed early (e.g. `| head`).
        try:
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        except (OSError, ValueError, AttributeError):
            pass
        return 1
    finally:
        warning = ctx.store.take_warning()
        if warning:
            err(f"alarm: warning: {warning}")


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
