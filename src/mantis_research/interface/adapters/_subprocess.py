"""Shared streaming-subprocess runner used by all CLI-based adapters.

Pattern: spawn a subprocess (stdout+stderr merged), read line-by-line into
the transcript writer, collect everything into a string for rate-limit
detection at the end.

The function is internal — adapters should depend on it but external code
should not.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

import structlog

from mantis_research.core.progress import RunEvent, emit

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from mantis_research.core.cli_stream import OutputCadence
    from mantis_research.core.progress import ProgressCallback
    from mantis_research.interface.transcripts import TranscriptWriter

log = structlog.get_logger(__name__)

#: How long a spawned child may produce nothing before the watchdog kills it.
#: Ten minutes: long enough for a max-effort Claude turn to think between lines,
#: short enough that a silent child is a failed attempt rather than a stalled
#: run. Three synthesis children once produced zero bytes for 75+ minutes and
#: had to be killed by hand, and the falsification children that spawned against
#: their never-written artifact hung the same way.
DEFAULT_CHILD_IDLE_TIMEOUT_S = 600.0

#: Seconds between the progress events a talking child generates. A streaming
#: child emits many lines a second; forwarding each one would flood the MCP
#: channel to say one thing — that the stage is still alive.
ANNOUNCE_EVERY_S = 20.0

#: The longest single line the runner will read off a child's stdout.
#: ``asyncio.StreamReader`` defaults to 64 KiB and ``readline()`` *raises* past
#: it, so the ceiling was inherited from a stream default chosen for interactive
#: terminals — and a Claude turn that echoes its own synthesis onto one line
#: blew straight through it, killing the turn after three research briefs and a
#: full synthesis were already paid for (7 of 7 runs in one wave). 16 MiB is
#: past any line this pipeline has produced while still bounding the buffer a
#: hostile child could make the runner hold.
STREAM_LINE_LIMIT_BYTES = 16 * 1024 * 1024

#: How long to wait for a killed child to be reaped before giving up on it.
#: The wait after the kill used to be unbounded, and the seat lock is released
#: only when this function returns — so a child that resisted termination held
#: the machine's single Claude seat, and the next run queued behind a process
#: nobody was waiting for. Returning without the corpse is worse bookkeeping and
#: better behaviour: the pid is reported so the caller can say what was left.
REAP_TIMEOUT_S = 10.0


@dataclass(frozen=True, slots=True)
class StreamResult:
    """Outcome of one streamed subprocess run."""

    exit_code: int
    output: str  # merged stdout+stderr, for rate-limit classification
    timed_out: bool = False  # the watchdog killed a child that produced nothing
    #: Set when the child could not be reaped within :data:`REAP_TIMEOUT_S`.
    #: A process was left running; the seat was released anyway.
    abandoned_pid: int | None = None


async def run_streaming(
    cmd: Sequence[str],
    transcript: TranscriptWriter,
    *,
    cadence: OutputCadence,
    idle_timeout_s: float | None = DEFAULT_CHILD_IDLE_TIMEOUT_S,
    on_event: ProgressCallback | None = None,
    label: str = 'child',
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    stdin_text: str | None = None,
) -> StreamResult:
    """Run ``cmd``, stream stdout+stderr to transcript, return the outcome.

    The transcript already has its headers written (caller used
    ``async with TranscriptWriter(...)``). This function appends every line
    as it arrives, and finalizes the transcript with the exit code.

    ``idle_timeout_s`` is a watchdog on **silence**, not on total runtime: the
    clock resets on every line, so a long-but-talking child runs as long as it
    likes while one that has said nothing for that long is killed and reported
    as a failed attempt. ``None`` disables it. Without this a child producing
    zero output left its topic ``in_flight`` with ``last_error: null``
    indefinitely — a run that never ends and never says why.

    ``cadence`` is required, and is the fact that claim depends on: a child
    that only speaks when it finishes has no silence to measure, so pairing it
    with a watchdog produces a cap on total runtime instead. That pairing is
    refused here rather than trusted to the caller, because it is exactly what
    happened — the format said `text`, the timeout said 600 s, and between them
    they killed 28% of the local-seat stages this tool had been completing.

    Every line also becomes a ``thinking`` event, rate-limited to one per
    :data:`ANNOUNCE_EVERY_S`. A stage that reports nothing between its start and
    its end is indistinguishable from a hang for however long it runs, which is
    the whole reason the caller gives up.

    ``cwd`` is where the child starts. ``None`` inherits this process's working
    directory, which for a local-seat child is the caller's project: see
    :func:`mantis_research.core.paths.child_workdir`.

    ``env``, when given, is the child's whole environment; ``None`` inherits this
    process's, as every Claude child does. ``stdin_text``, when given, is written to
    the child's standard input encoded as UTF-8, and the pipe is closed after it;
    ``None`` keeps standard input closed. The text is written by a task running beside
    the reader below, never before it, so a child that writes a lot before it reads its
    input cannot block on a full output pipe while this function blocks on its input.
    """
    cadence.validate_watchdog(idle_timeout_s)
    # Encoded before the spawn: a text that cannot be encoded fails here, with no child.
    stdin_bytes = stdin_text.encode('utf-8') if stdin_text is not None else None
    process = await asyncio.create_subprocess_exec(
        *cmd,
        # Closed, not inherited: the CLI otherwise waits three seconds for
        # input on every turn and prints a non-JSON warning into the envelope.
        # A pipe only when there is text to give it.
        stdin=asyncio.subprocess.DEVNULL if stdin_bytes is None else asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        # Declared, not inherited: see STREAM_LINE_LIMIT_BYTES. Without it the
        # reader below raises on the first line past 64 KiB.
        limit=STREAM_LINE_LIMIT_BYTES,
        cwd=cwd,
        env=dict(env) if env is not None else None,
    )
    if process.stdout is None:
        msg = 'subprocess stdout pipe missing — should never happen with PIPE config'
        raise RuntimeError(msg)

    feeder: asyncio.Task[None] | None = None
    if stdin_bytes is not None:
        if process.stdin is None:
            msg = 'subprocess stdin pipe missing — should never happen with PIPE config'
            raise RuntimeError(msg)
        feeder = asyncio.create_task(_feed(process.stdin, stdin_bytes))

    captured: list[str] = []
    timed_out = False
    last_announced = 0.0
    started = time.monotonic()
    try:
        while True:
            try:
                line_bytes = await asyncio.wait_for(
                    process.stdout.readline(), timeout=idle_timeout_s
                )
            except TimeoutError:
                timed_out = True
                log.warning(
                    'child produced no output within the idle timeout — killing',
                    pid=process.pid,
                    idle_timeout_s=idle_timeout_s,
                )
                await _terminate(process)
                break
            if not line_bytes:
                break
            line = line_bytes.decode('utf-8', errors='replace')
            transcript.append_line(line)
            captured.append(line)
            now = time.monotonic()
            if on_event is not None and now - last_announced >= ANNOUNCE_EVERY_S:
                last_announced = now
                emit(
                    on_event,
                    RunEvent(
                        kind='thinking',
                        message=f'{label} is working ({now - started:.0f}s, {len(captured)} lines)',
                        data={'label': label, 'elapsed_s': round(now - started, 1)},
                    ),
                )

        abandoned_pid: int | None = None
        try:
            await asyncio.wait_for(process.wait(), timeout=REAP_TIMEOUT_S)
        except TimeoutError:
            abandoned_pid = process.pid
            log.error(
                'child could not be reaped — releasing the seat and leaving it running',
                pid=process.pid,
                reap_timeout_s=REAP_TIMEOUT_S,
            )
    finally:
        if feeder is not None:
            await _stop_feeding(feeder)

    # `returncode or 0` would read None — a child that is still running — as a
    # clean exit. That is the one value this must never invent.
    exit_code = -1 if process.returncode is None else process.returncode
    transcript.finalize(exit_code=exit_code)
    return StreamResult(
        exit_code=exit_code,
        output=''.join(captured),
        timed_out=timed_out,
        abandoned_pid=abandoned_pid,
    )


async def _feed(stdin: asyncio.StreamWriter, data: bytes) -> None:
    """Write ``data`` to the child's standard input, then close it.

    Never raises, except to pass on its own cancellation. A child that exits, or is
    killed, before it has read everything breaks the pipe; what it did read is its
    business, and the runner reports how it ended.
    """
    try:
        stdin.write(data)
        await stdin.drain()
    except OSError:  # BrokenPipeError, ConnectionResetError: the child stopped reading
        pass
    except asyncio.CancelledError:
        # Cancelled with a write still pending: drop it. Closing keeps the buffer, and
        # waiting for it to close would wait for the child to read it or die.
        stdin.transport.abort()
        raise
    finally:
        with contextlib.suppress(OSError):
            stdin.close()
            await stdin.wait_closed()


async def _stop_feeding(feeder: asyncio.Task[None]) -> None:
    """End the stdin task once the runner is done with the child. Never raises.

    By now the child has closed its output or been abandoned, so a write still pending is
    one it may never read. Cancelling the task aborts the pipe and drops that write; a
    plain close would keep the buffer and wait for a reader, and an abandoned child that
    never reads would hold the call until it died.
    """
    if not feeder.done():
        feeder.cancel()
    await asyncio.wait({feeder})


async def _terminate(process: asyncio.subprocess.Process) -> None:
    """Ask the child to stop, then insist. Never raises."""
    with contextlib.suppress(ProcessLookupError, OSError):
        process.terminate()
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(process.wait(), timeout=10)
        return
    with contextlib.suppress(ProcessLookupError, OSError):
        process.kill()
