"""The refusals mantis foresaw, whose text may leave the process.

The MCP server sends its caller the text of a :class:`RefusedError` and of no
other exception. So the message of one is written here, by mantis, for that
caller. It never quotes another exception, a process's output or a provider's
answer: any of them can hold a key, a request header or a response body. Those
go to the log, and the message says so.
"""

from __future__ import annotations


class RefusedError(RuntimeError):
    """Mantis will not go on, and the message says why in its own words."""


class InvalidRequestError(RefusedError, ValueError):
    """The caller asked for something that cannot be done as asked."""
