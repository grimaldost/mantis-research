"""Whose words an error is in, which decides whether they may leave the process.

The MCP server sends its caller the text of a :class:`RefusedError` and of no
other exception. So the message of one is written here, by mantis, for that
caller. It never quotes another exception, a process's output or a provider's
answer: any of them can hold a key, a request header or a response body. Those
go to the log, and the message says so.

The error of a stage is kept in the run's record and also reaches the caller. It
is a plain string where mantis wrote it, and a :class:`ForeignText` where it came
from elsewhere: marked where it is caught, and told apart by :func:`told`.
"""

from __future__ import annotations

from typing import Self


class RefusedError(RuntimeError):
    """Mantis will not go on, and the message says why in its own words."""


class InvalidRequestError(RefusedError, ValueError):
    """The caller asked for something that cannot be done as asked."""


class ForeignText(str):
    """Text of another exception, a process, a provider or a model's draft.

    ``instead`` is what mantis says happened, for a reader who may not have the
    text. Putting one inside another string loses the mark: use :meth:`after`.
    """

    instead: str

    def __new__(cls, text: str, instead: str) -> Self:
        made = super().__new__(cls, text)
        made.instead = instead
        return made

    def after(self, prefix: str) -> Self:
        """This text behind words of mantis, which a caller is told too."""
        return type(self)(f'{prefix}{self}', f'{prefix}{self.instead}')


def unexpected(kind: str) -> str:
    """What a caller is told of an error nobody foresaw: its type."""
    return f'unexpected error ({kind})'


def told(error: str) -> str:
    """What a caller may read of ``error``: all of it, if mantis wrote it."""
    return error.instead if isinstance(error, ForeignText) else error
