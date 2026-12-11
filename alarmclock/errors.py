"""Exception types used across the application.

Anything derived from :class:`AlarmError` is considered a *user* error: the CLI
prints its message (no traceback) and exits with a non-zero status code.
"""


class AlarmError(Exception):
    """A problem the user can fix (bad input, unknown id, unreadable file)."""


class UsageError(AlarmError):
    """The command line / shell input could not be parsed."""
