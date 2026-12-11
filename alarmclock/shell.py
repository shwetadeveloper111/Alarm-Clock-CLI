"""The interactive ``alarm>`` prompt started by ``alarm run``.

A background *ticker* thread advances the :class:`~alarmclock.engine.Engine`
once per second and prints a banner when an alarm rings, while the main thread
waits for typed commands. A lock keeps the two from garbling each other's
output. When an alarm rings the screen looks like::

    alarm>
    *** ALARM #1 RINGING [2026-12-11 16:42:42] ***
        Label: (no label)
        Action: run 'snooze 1 [duration]' or 'dismiss 1'
    alarm>

Besides the commands shared with the one-shot CLI (add, list, help, ...), the
prompt understands ``snooze``, ``dismiss``, ``ringing`` and ``quit``.
"""

from __future__ import annotations

import shlex
import sys
import threading
from datetime import timedelta
from typing import Callable, List, Optional

from . import cli
from .cli import Context, ParserExit
from .engine import Engine, Event
from .errors import AlarmError, UsageError
from .schedule import format_delta
from .timeparse import parse_duration

PROMPT = "alarm> "


def _parse_id(token: str) -> int:
    """Parse ``"1"`` or ``"#1"`` into an alarm id."""
    try:
        return int(token.lstrip("#"))
    except ValueError:
        raise UsageError(f"Invalid alarm id {token!r}; expected a number like 1.")


def render_event(event: Event) -> str:
    """Return the multi-line banner text for an engine event.

    The text starts with a blank line and ends with a newline, so it can be
    written straight after the ``alarm> `` prompt.
    """
    kind = "TIMER" if event.is_timer else "ALARM"
    label = event.label or "(no label)"
    if event.kind == "ring":
        return (
            f"\n*** {kind} #{event.alarm_id} RINGING [{event.at:%Y-%m-%d %H:%M:%S}] ***\n"
            f"    Label: {label}\n"
            f"    Action: run 'snooze {event.alarm_id} [duration]' or 'dismiss {event.alarm_id}'\n"
        )
    late = format_delta(event.at - event.due)
    return (
        f"\n*** {kind} #{event.alarm_id} MISSED [due {event.due:%Y-%m-%d %H:%M:%S}, {late} ago] ***\n"
        f"    Label: {label}\n"
    )


class Shell:
    """Interactive command loop plus the background ticker."""

    def __init__(
        self,
        engine: Engine,
        ctx: Context,
        input_fn: Optional[Callable[[str], str]] = None,
        write: Optional[Callable[[str], None]] = None,
        tick_interval: float = 1.0,
    ) -> None:
        """Create the shell.

        Args:
            engine: The engine to drive.
            ctx: Command context; its ``out``/``err`` are replaced with
                lock-protected versions that write through ``write``.
            input_fn: Callable like :func:`input` (injectable for tests).
            write: Raw text writer (default: stdout with flush).
            tick_interval: Seconds between engine ticks.
        """
        self.engine = engine
        self._input = input_fn or input
        self._raw_write = write or self._stdout_write
        self._interval = tick_interval
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._parser = cli.build_parser(shell=True)
        self.ctx = Context(
            ctx.store, ctx.clock, self._say, self._say, color=ctx.color, in_shell=True
        )

    @staticmethod
    def _stdout_write(text: str) -> None:
        """Write to stdout and flush so banners appear immediately."""
        sys.stdout.write(text)
        sys.stdout.flush()

    def _say(self, line: str) -> None:
        """Write one line (adds the newline) under the output lock."""
        with self._lock:
            self._raw_write(line + "\n")

    def poll(self) -> List[Event]:
        """Tick the engine once and print banners (and a fresh prompt)."""
        with self._lock:
            events = self.engine.tick()
            warning = self.engine.store.take_warning()
            if warning:
                self._say(f"warning: {warning}")
            if events:
                self._raw_write("".join(render_event(e) for e in events) + PROMPT)
            return events

    def handle_line(self, line: str) -> bool:
        """Execute one typed command; return False when the user wants to quit."""
        with self._lock:
            line = line.strip()
            if not line:
                return True
            try:
                tokens = shlex.split(line)
            except ValueError as exc:
                self._say(f"error: {exc}")
                return True
            command = tokens[0].lower()
            try:
                if command in ("quit", "exit"):
                    return False
                if command == "snooze":
                    self._cmd_snooze(tokens[1:])
                elif command == "dismiss":
                    self._cmd_dismiss(tokens[1:])
                elif command == "ringing":
                    self._cmd_ringing()
                elif command == "run":
                    self._say("The clock is already running in this terminal.")
                else:
                    args = self._parser.parse_args([command] + tokens[1:])
                    if args.command is None:
                        raise UsageError("Type 'help' to see available commands.")
                    cli.dispatch(args, self.ctx, self._parser)
            except ParserExit:
                pass  # argparse already printed -h output
            except AlarmError as exc:
                self._say(f"error: {exc}")
            return True

    def run(self) -> int:
        """Run the prompt until the user quits; returns the exit code."""
        self._say("Alarm clock running. Alarms ring only while this terminal is open.")
        self._say("Type 'help' for commands, 'quit' to exit.")
        ticker = threading.Thread(target=self._ticker, daemon=True)
        ticker.start()
        try:
            while True:
                try:
                    line = self._input(PROMPT)
                except EOFError:
                    break
                if not self.handle_line(line):
                    break
        except KeyboardInterrupt:
            pass
        finally:
            self._stop.set()
            ticker.join(timeout=2)
            self.engine.shutdown()
            self._say("\nBye.")
        return 0

    def _ticker(self) -> None:
        """Background thread: poll the engine until asked to stop."""
        while not self._stop.wait(self._interval):
            try:
                self.poll()
            except AlarmError as exc:
                self._say(f"error: {exc}")

    def _cmd_snooze(self, rest: List[str]) -> None:
        """Handle ``snooze ID [DURATION]``."""
        if not 1 <= len(rest) <= 2:
            raise UsageError("usage: snooze ID [DURATION]   e.g. snooze 1 10m")
        alarm_id = _parse_id(rest[0])
        duration: Optional[timedelta] = (
            parse_duration(rest[1], bare_minutes=True) if len(rest) == 2 else None
        )
        if duration is None:
            default = [r.snooze_minutes for r in self.engine.ringing() if r.alarm_id == alarm_id]
            length = timedelta(minutes=default[0]) if default else None
        else:
            length = duration
        until = self.engine.snooze(alarm_id, duration)
        shown = format_delta(length) if length else format_delta(until - self.ctx.clock())
        self._say(f"Alarm #{alarm_id} snoozed for {shown} (rings again at {until:%H:%M:%S}).")

    def _cmd_dismiss(self, rest: List[str]) -> None:
        """Handle ``dismiss ID|all``."""
        if len(rest) != 1:
            raise UsageError("usage: dismiss ID|all")
        if rest[0].lower() == "all":
            ids = self.engine.dismiss_all()
            self._say(
                "Dismissed " + ", ".join(f"#{i}" for i in ids) + "." if ids else "Nothing is ringing."
            )
            return
        alarm_id = _parse_id(rest[0])
        self.engine.dismiss(alarm_id)
        self._say(f"Alarm #{alarm_id} dismissed.")

    def _cmd_ringing(self) -> None:
        """Handle ``ringing``: list ringing and snoozed alarms."""
        ringing, snoozed = self.engine.ringing(), self.engine.snoozed()
        if not ringing and not snoozed:
            self._say("Nothing is ringing.")
        for state in ringing:
            self._say(f"#{state.alarm_id} RINGING  {state.label or '(no label)'}")
        for state, until in snoozed:
            self._say(f"#{state.alarm_id} snoozed until {until:%H:%M:%S}  {state.label or '(no label)'}")


def run_interactive(
    ctx: Context,
    input_fn: Optional[Callable[[str], str]] = None,
    player=None,
    tick_interval: float = 1.0,
) -> int:
    """Create the engine, player and shell for ``alarm run`` and start them."""
    from .player import Player

    engine = Engine(ctx.store, ctx.clock, player if player is not None else Player())
    return Shell(engine, ctx, input_fn=input_fn, tick_interval=tick_interval).run()
