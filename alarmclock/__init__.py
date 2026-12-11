"""alarmclock - a small, dependency-free alarm clock for the terminal.

The package is split into small modules so that the logic that is easy to get
wrong (time parsing, scheduling, persistence) is pure and unit-testable:

* ``errors``    - exception types shown to the user without a traceback
* ``models``    - the :class:`~alarmclock.models.Alarm` data model
* ``timeparse`` - parsing of times, durations and repeat rules
* ``schedule``  - pure "when does this alarm ring next?" logic
* ``storage``   - JSON persistence with atomic writes
* ``service``   - create/edit/remove operations on stored alarms
* ``player``    - sound backends with a terminal-bell fallback
* ``engine``    - the clock loop: ringing, snoozing, missed alarms
* ``shell``     - the interactive ``alarm>`` prompt used by ``alarm run``
* ``cli``       - argument parsing and command dispatch
"""

__version__ = "1.0.0"
