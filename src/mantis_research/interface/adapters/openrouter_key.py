"""The OpenRouter key, checked before it goes into a header.

An HTTP client that meets a character no header can carry quotes the whole
``Authorization`` value in its error, and errors are logged and recorded. So both
callers of OpenRouter take the key from here.
"""

from __future__ import annotations

from mantis_research.core.errors import RefusedError
from mantis_research.core.settings import settings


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
