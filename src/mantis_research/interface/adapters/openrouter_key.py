"""The OpenRouter key: checked before it is sent, and kept out of what comes back.

Errors are logged and recorded, and one can quote the key in two ways. The HTTP
client quotes the whole ``Authorization`` value when a character in it cannot go
in a header; and a provider, or a proxy before it, can send back what it was
sent. So both callers of OpenRouter take the key from here, make their calls
inside :func:`errors_without`; and what is read from a brief goes through :func:`without`.
"""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING

from mantis_research.core.errors import RefusedError
from mantis_research.core.settings import settings

if TYPE_CHECKING:
    from collections.abc import Generator

#: What stands where the key was.
_MARK = '[OPENROUTER_API_KEY]'


def openrouter_key(explicit: str | None = None) -> str | None:
    """Return the key to send, or ``None`` when there is none.

    Spaces and line breaks around it, which pasting leaves, are dropped. One in
    the middle, or any character that is not printable ASCII, is refused, in a
    message that gives away neither the value nor its length.
    """
    held = settings.OPENROUTER_API_KEY
    key = (explicit or (held.get_secret_value() if held is not None else '')).strip()
    if any(not '!' <= char <= '~' for char in key):
        msg = (
            'OPENROUTER_API_KEY has a space, a line break or another character that no key has. '
            'Copy the key again into .env or the environment.'
        )
        raise RefusedError(msg)
    return key or None


def without(key: str | None, text: str) -> str:
    """``text`` with every copy of the key taken out."""
    return text.replace(key, _MARK) if key else text


@contextlib.contextmanager
def errors_without(key: str | None) -> Generator[None]:
    """Take the key out of any error raised inside, and of those it came from.

    The errors are changed rather than replaced, so their type and their
    traceback say what they said.
    """
    try:
        yield
    except Exception as exc:
        chain: list[BaseException] = [exc]
        for error in chain:
            if key:
                error.args = tuple(_clean(key, arg) for arg in error.args)
            behind = (error.__cause__, error.__context__)
            chain += [e for e in behind if e is not None and not any(e is c for c in chain)]
        raise


def _clean(key: str, value: object) -> object:
    if isinstance(value, str):
        return without(key, value)
    if isinstance(value, bytes):
        return value.replace(key.encode(), _MARK.encode())
    return value
