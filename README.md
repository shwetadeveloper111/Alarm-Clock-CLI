# alarmclock-cli

A small alarm clock for the terminal. Python standard library only: no
`pip install`, no web UI, no database. Works on macOS, Linux and Windows
(Python 3.8+).

Alarms ring **only while `alarm run` is open in a terminal**. Close the terminal
and nothing rings (see [Design decisions](#2-design-decisions)).

---

## Quick start

```bash
# from the project folder (no installation needed)
python -m alarmclock help
python -m alarmclock add 07:30 --label "Gym" --repeat weekdays
python -m alarmclock timer 10m --label "Tea"
python -m alarmclock list
python -m alarmclock run          # starts the live clock and the alarm> prompt
```

Optional: `pip install .` gives you a plain `alarm` command (`alarm add 7:30`, ...).
The examples below use `alarm`; substitute `python -m alarmclock` if you did not install.

## Commands

Type `alarm help` any time (or `help` inside the prompt, or `help add` for one command).

| Command | What it does |
|---|---|
| `add TIME [-l LABEL] [-r REPEAT] [-s SNOOZE]` | Create an alarm |
| `list` | Show all alarms, their status and time until the next ring |
| `next` | Show only the next alarm that will ring |
| `edit ID [-t TIME] [-r REPEAT] [-l LABEL] [-s SNOOZE]` | Change an alarm (only the given options change) |
| `remove ID` | Delete an alarm |
| `enable ID` / `disable ID` | Turn an alarm on/off without deleting it |
| `timer DURATION [-l LABEL] [-s SNOOZE]` | One-off countdown, e.g. `timer 1h30m` |
| `run` | Start the live clock and interactive prompt |
| `help [COMMAND]` | List commands, or describe one |

Extra commands that exist **inside the `alarm run` prompt**:

| Command | What it does |
|---|---|
| `snooze ID [DURATION]` | Silence a ringing alarm; it rings again after DURATION (default: the alarm's snooze, 5m) |
| `dismiss ID` / `dismiss all` | Stop a ringing alarm |
| `ringing` | Show alarms that are ringing or snoozed |
| `quit` (or `exit`, Ctrl-D) | Stop the clock and leave |

All the normal commands (`add`, `list`, `edit`, `timer`, ...) also work inside the prompt, so you
do not need a second terminal.

**Time:** `07:30`, `19:30`, `7:30pm`, `7pm` (a bare `7` is rejected as ambiguous).
**Durations:** `90s`, `10m`, `1h30m`; for snooze a bare number means minutes (`snooze 1 10`).
**Repeat:** `once` (default), `daily`, `weekdays`, `weekends`, `mon,wed,fri`, `mon-fri`.

## What it looks like when an alarm rings

```
alarm>
*** ALARM #1 RINGING [2026-12-11 16:42:42] ***
    Label: (no label)
    Action: run 'snooze 1 [duration]' or 'dismiss 1'
alarm>
```

A looping beep plays until you `snooze` or `dismiss` it. Timers show `TIMER` instead of `ALARM`.
If an alarm was missed (for example the laptop was asleep) you get a `MISSED` banner instead of a late ring.

## Storage

One JSON file, in the per-user config folder:

| OS | Path |
|---|---|
| Linux | `$XDG_CONFIG_HOME/alarmclock/alarms.json` (default `~/.config/...`) |
| macOS | `~/Library/Application Support/alarmclock/alarms.json` |
| Windows | `%APPDATA%\alarmclock\alarms.json` |

Override with `--file PATH` or the `ALARMCLOCK_FILE` environment variable.
`NO_COLOR` or `--no-color` disables colours (they are also off when output is not a terminal).

## Running the tests

```bash
python -m unittest discover -v
```

161 tests, no third-party packages, about a third of a second. See [Testing](#5-testing).

## Project layout

```
alarmclock/
  errors.py     user-facing exception types
  models.py     Alarm dataclass + validation
  timeparse.py  "7:30pm", "1h30m", "mon-fri" -> values        (pure)
  schedule.py   next_fire(), grace window, duration format     (pure)
  storage.py    JSON load/save, atomic writes, corruption backup
  service.py    add/edit/remove/enable/timer business rules
  player.py     sound backends + terminal-bell fallback
  engine.py     tick(): ringing, snooze, dismiss, missed, live reload
  shell.py      the interactive alarm> prompt and ticker thread
  cli.py        argparse parser, help text, command dispatch
tests/          one test module per source module + helpers
```

---

# Design write-up

## 1. How the requirements were finalised

The brief was open ("decide what to build"), so the requirements were refined in three steps
before any code was written:

1. **Fix the boundaries first.** CLI only, standard library only, no database, three operating
   systems. These constraints removed a lot of choices at once (for example: no `playsound`
   package, so sound had to come from OS tools; no SQLite, so JSON).
2. **Ask "what does a person actually do with an alarm clock?"** Set one, set a repeating one,
   see what is set, change or delete it, get woken up, snooze, and set a quick countdown. That
   produced the command list (`add`, `list`, `edit`, `remove`, `enable/disable`, `timer`, `next`,
   `run`) and the repeat rules (`once`, `daily`, `weekdays`, `weekends`, specific days).
3. **Identify the one decision that changes the architecture** and ask the user. Here that was:
   *must alarms survive closing the terminal?* A background daemon would need cron/launchd/
   systemd/Task Scheduler integration on each OS and is much harder to make reliable. The
   answer was **foreground only**, which let the design stay small and testable.

Two refinements came from review of the proposal:

* A **`help` command** so users can discover what is available.
* The **ringing experience**: an `alarm>` prompt where the banner appears and the user types
  `snooze` / `dismiss`. This replaced the original idea of single-key input (`Enter`/`s`), and
  it simplified the code: no raw terminal handling (`termios`/`msvcrt`) is needed, so it behaves
  the same on all three operating systems.

Non-goals, kept out on purpose: GUI/web, database, cloud sync, calendar integration, background
service.

## 2. Design decisions

| # | Decision | Why |
|---|---|---|
| 1 | **Foreground only** (`alarm run`) | Reliable and debuggable; background operation is a different problem per OS. Listed under future work. |
| 2 | **Standard library only** | Nothing to install; the app works anywhere Python does. |
| 3 | **Pure core, injected clock.** `next_fire(alarm, now)` and friends take the time as a parameter. The engine takes a `clock` callable. | Scheduling is where bugs live. With a fake clock the tests cover weekends, month/year rollover, leap day, grace windows and snooze without ever sleeping. |
| 4 | **One-off alarms store an exact `fire_at`** | "Once at 07:30" is resolved when you create it. Otherwise an alarm made tonight and checked after 07:30 would silently slide to the next day. If `run` was closed when it came due, it is reported as *missed*. |
| 5 | **Naive local wall-clock time** | An alarm for 07:30 rings at 07:30 on the wall clock, also on DST-change days. Trade-off: a *timer* that spans the exact DST switch can be off by one hour (documented limitation). |
| 6 | **Grace window (2 minutes) and "missed" status** | If the laptop wakes 90 s after an alarm, ringing is still useful; if it wakes 3 h later, ringing is noise. Late alarms are announced as `MISSED` instead of being silently dropped. One-offs get status `missed`. |
| 7 | **Interactive `alarm>` prompt with a ticker thread** | Matches the requested UX. The main thread blocks in `input()`; a background thread ticks the engine once a second and prints the banner (under a lock) then re-prints the prompt. |
| 8 | **Engine is separate from I/O.** `Engine.tick()` returns `Event` objects; `shell.render_event()` formats them. | Engine logic is testable without threads or terminals. |
| 9 | **Same parser for CLI and prompt** | `add`, `list`, `edit`, ... behave identically in both places; only `run` (CLI) and `snooze/dismiss/ringing/quit` (prompt) differ. |
| 10 | **Live reload by file signature** | `run` checks the file's mtime/size every tick, so `alarm add` from a second terminal takes effect immediately. |
| 11 | **Atomic writes + corruption backup** | Temp file in the same folder, `fsync`, then `os.replace`. A bad file is renamed to `alarms.json.corrupt-<stamp>`, a warning is printed, and the program continues. |
| 12 | **Sound: generated WAV + OS player, bell fallback** | A beep pattern is synthesised with the `wave` module (no bundled assets). Played via `winsound` / `afplay` / `paplay` / `aplay`. If none works, or one fails mid-play, it falls back to the terminal bell so there is always an alert. |
| 13 | **Friendly errors, meaningful exit codes** | `AlarmError` is shown as `alarm: error: ...` with no traceback. 0 = ok, 1 = user error, 2 = usage error, 130 = Ctrl-C. |
| 14 | **IDs are never reused** | `next_id` is stored in the file; deleting alarm 3 never makes a later alarm "3" again, so `dismiss 3` can't hit the wrong alarm. |
| 15 | **Recurring alarms that ring while another is ringing are not re-triggered** | Keeps the prompt readable; the occurrence is skipped, not queued. |

## 3. How the features were planned

Features were ordered by risk and dependency, **core logic first** because everything else sits on it:

1. `models` + `timeparse` + `schedule` (pure, test-first). This is where off-by-one and
   rollover bugs live.
2. `storage` (round trip, atomic write, corruption).
3. `service` + management commands (`add/list/next/edit/remove/enable/disable`).
4. `engine` (the clock loop, grace window, snooze/dismiss, live reload).
5. `player` (backends and fallback).
6. `shell` (prompt, banner, ticker thread) and `run`.
7. `timer`, colour output, `help`, README, final end-to-end pass.

Each step was only started once the previous layer's tests passed, so failures could be pinned
on the newest code.

## 4. How it was implemented

* **Data flow for `alarm add 7:30pm -r weekdays`:** `cli.main` parses arguments -> `dispatch`
  -> `service.add_alarm` -> `timeparse` validates input -> `Store.update` does a
  read-modify-write -> a confirmation with the next ring time is printed.
* **Data flow while running:** `Shell.run` starts the ticker thread -> every second
  `Engine.tick()` reloads the file if changed, wakes snoozed alarms, rings or marks missed what is
  due, and starts/stops the sound -> `Shell.poll` prints banners -> the user types `snooze 1 10m`
  -> `Engine.snooze` -> sound stops, alarm re-rings in 10 minutes.
* **Due detection:** one-offs/timers are due when `fire_at <= now`. Recurring alarms are due when
  `next_fire(alarm, last_check) <= now`, where `last_check` is the previous tick. Using the
  previous tick (not "this minute") is what makes sleep/wake and slow ticks correct. An engine
  starting up does **not** replay old recurring occurrences.
* **Thread safety:** the engine and shell each hold an `RLock`; the ticker and the main thread
  never interleave output or touch engine state at the same time.

## 5. Testing

`python -m unittest discover -v` runs **161 tests**:

| File | Covers |
|---|---|
| `test_timeparse.py` | 12h/24h formats, noon/midnight, invalid input, durations, repeat rules and ranges |
| `test_models.py` | Alarm invariants, validation, (de)serialisation |
| `test_schedule.py` | next occurrence, weekday skipping, month/year/leap-day rollover, DST-date wall-clock, grace window, delta formatting |
| `test_storage.py` | round trip, atomic write failure, corruption backup, id allocation, per-OS paths |
| `test_service.py` | add/edit/remove/enable rules, re-arming, timers, upcoming |
| `test_engine.py` | ringing, recurring, grace/missed, startup behaviour, snooze, dismiss, live reload |
| `test_player.py` | WAV generation, backend detection per OS, looping, fallback to bell |
| `test_shell.py` | exact banner text, snooze/dismiss/ringing commands, error handling, threaded run loop |
| `test_cli.py` | help, all management commands end to end, exit codes, corrupt file, `run` with scripted input |

Tests use a fake clock, fake player and temp directories, so they are fast and deterministic.
Beyond the unit tests, the `run` prompt was exercised once manually with the real clock
(a 3-second timer was added, rang, was snoozed and dismissed).

**Not covered by automated tests:** actual audio output (the sandbox this was built in has no
sound device, so it was verified through the bell fallback and fake backends), and Windows/macOS
specifics, which are tested only through injected fakes. Please try `run` once on your own machine.

## 6. Known limitations and future work

* Alarms do not ring when `run` is not open (by design).
* Two processes writing at the same instant could overwrite each other (no file locking);
  the read-modify-write window is a few milliseconds.
* A timer spanning an exact DST switch can be off by an hour.
* Characters typed while a banner prints may look jumbled on screen (they are not lost).
* Ideas: `run --detach` / generating a cron, launchd or systemd entry; custom sound files;
  per-alarm sounds; a global config file for default snooze and grace window.
