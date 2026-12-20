"""Parse opencode's ``run --format json`` event stream — pure, no I/O (I1).

``opencode run --format json`` (measured on opencode 2.2.5) writes one JSON object per line, each
with ``type``, ``timestamp`` and ``sessionID``. A turn is a series of steps: ``step_start`` opens
one, ``text`` and ``tool_use`` events carry its parts in a ``part`` object, and ``step_finish``
closes it with ``part.reason`` (``tool-calls`` when the model asked for a tool, ``stop`` when it
answered), ``part.cost`` and ``part.tokens``. A failure is an ``error`` event whose ``error`` object
carries a ``message``. The session id is opencode's own (``ses_`` followed by letters and
digits).

This module does for that stream what :mod:`mantis_research.core.cli_stream` does for the Claude
CLI's: it separates what the model said from how the harness said it. Only text parts, error
messages and lines that are not JSON reach :attr:`OpencodeStreamSummary.prose`; a tool's output
does not, so the failure classifier never reads a tool result as the turn's own words.

Lines are split on ``\\n`` alone: JavaScript's ``JSON.stringify`` leaves U+2028 and U+2029
unescaped inside strings, and :meth:`str.splitlines` would cut an event there. A trailing ``\\r``
(opencode ends its lines with CRLF on Windows) is stripped with the line's surrounding whitespace.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any

#: Event types the summary reads; any other type is skipped.
_STEP_START = 'step_start'
_STEP_FINISH = 'step_finish'
_TEXT = 'text'
_ERROR = 'error'
#: The ``step_finish`` reason of a step in which the model answered rather than called a tool.
_STOP = 'stop'


@dataclass(frozen=True, slots=True)
class OpencodeStreamSummary:
    """What one opencode turn reported.

    ``prose`` is what a human, or the failure classifier, should read: every text part and every
    error message in stream order, and every line that is not a JSON object. ``result_text`` is the
    text of the last step, its text parts joined by newlines, or ``None`` when that step wrote none.
    ``is_error`` is true when the stream holds an ``error`` event, or when its last step did not
    finish with reason ``stop`` (no step at all, a step cut off, or a last step that called a
    tool), which is what a killed child leaves. ``cost_usd`` sums the numeric ``step_finish``
    costs and is ``None`` when none is a finite number. ``native_session_id`` is the first
    non-empty ``sessionID``; ``session_id_conflict`` says the events named more than one.
    ``step_count`` counts ``step_start`` events. ``error_message`` is the first error's message.
    """

    prose: str
    result_text: str | None = None
    is_error: bool = False
    cost_usd: float | None = None
    native_session_id: str | None = None
    session_id_conflict: bool = False
    step_count: int = 0
    error_message: str | None = None


def parse_opencode_stream(output: str) -> OpencodeStreamSummary:
    """Summarise a merged stdout+stderr opencode event stream.

    Never raises: a killed child leaves a truncated object on the pipe, and a parser that failed
    on it would turn a diagnosable stage failure into an exception from the reporting path.
    """
    prose: list[str] = []
    step_texts: list[str] = []
    costs: list[float] = []
    session_ids: list[str] = []
    errors: list[str] = []
    step_count = 0
    # The last step boundary seen: 'started', or the reason of the step_finish that closed it.
    last_boundary: str | None = None

    for raw in output.split('\n'):
        line = raw.strip()
        if not line:
            continue
        event = _as_event(line)
        if event is None:
            # Not an event: something the harness or its runtime printed. The classifier reads it.
            prose.append(line)
            continue
        session_id = event.get('sessionID')
        if isinstance(session_id, str) and session_id:
            session_ids.append(session_id)
        kind = event.get('type')
        part = event.get('part')
        part = part if isinstance(part, dict) else {}
        if kind == _STEP_START:
            step_count += 1
            step_texts = []
            last_boundary = 'started'
        elif kind == _STEP_FINISH:
            cost = _finite_number(part.get('cost'))
            if cost is not None:
                costs.append(cost)
            reason = part.get('reason')
            last_boundary = reason if isinstance(reason, str) else 'finished'
        elif kind == _TEXT:
            text = part.get('text')
            if isinstance(text, str) and text:
                prose.append(text)
                step_texts.append(text)
        elif kind == _ERROR:
            message = _error_message(event.get('error'))
            prose.append(message)
            errors.append(message)

    total = sum(costs) if costs else None
    return OpencodeStreamSummary(
        prose='\n'.join(prose),
        result_text='\n'.join(step_texts) if step_texts else None,
        is_error=bool(errors) or last_boundary != _STOP,
        cost_usd=total if total is not None and math.isfinite(total) else None,
        native_session_id=session_ids[0] if session_ids else None,
        session_id_conflict=len(set(session_ids)) > 1,
        step_count=step_count,
        error_message=errors[0] if errors else None,
    )


def _as_event(line: str) -> dict[str, Any] | None:
    """Return the line's JSON object, or None if it is not one.

    A bare JSON scalar (``42``) parses but is not an event; it is something a process printed, so
    it belongs in the prose. A line nested past the recursion limit is not an event either.
    """
    try:
        obj = json.loads(line)
    except (ValueError, RecursionError):
        return None
    return obj if isinstance(obj, dict) else None


def _finite_number(value: object) -> float | None:
    """``value`` as a float when it is a finite JSON number (not a bool), else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def _error_message(error: object) -> str:
    """The message of an ``error`` event's ``error`` value, never empty.

    opencode puts it at ``error.message``; a nested ``error.data.message`` is read too. An error
    with no message is kept as its JSON text, so whatever it carries still reaches the classifier.
    """
    if isinstance(error, str) and error:
        return error
    if isinstance(error, dict):
        message = error.get('message')
        if isinstance(message, str) and message:
            return message
        data = error.get('data')
        if isinstance(data, dict):
            nested = data.get('message')
            if isinstance(nested, str) and nested:
                return nested
    try:
        return json.dumps(error, ensure_ascii=False)
    except (ValueError, TypeError, RecursionError):
        return 'an error event without a readable message'
