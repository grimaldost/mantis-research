"""The no-output watchdog on spawned children (backlog MANT-B08).

The only timeouts in the codebase were `timeout=15` on two short version probes;
the main CLI spawn had no timeout, kill or wait-for at all. A child producing
zero output therefore left its topic `in_flight` with `last_error: null`
indefinitely — three synthesis children ran mute for 75+ minutes and were killed
by hand.

The clock is on silence, not on runtime: a child that keeps talking runs as long
as it likes.

This module is the home for every contract of the shared streaming runner that
needs a real spawn to exercise — the watchdog, the cadence pairing, the audible
child, the stdin close, the bounded reap, and the stdout line ceiling. Keeping
them together is what keeps the hermetic floor's spawn opt-in list at three
entries instead of one per contract.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import os
import signal
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from mantis_research.core.cli_stream import OutputCadence
from mantis_research.core.retry import FailureKind, classify_failure
from mantis_research.interface.adapters._subprocess import (
    STREAM_LINE_LIMIT_BYTES,
    run_streaming,
)
from mantis_research.interface.adapters.claude_cli import (
    ClaudeCliAdapter,
    ClaudeCliOptions,
    ClaudeCliResult,
)
from mantis_research.interface.transcripts import TranscriptWriter

if TYPE_CHECKING:
    from mantis_research.core.progress import RunEvent

_MUTE_CHILD = 'import time; time.sleep(30)'
#: Comfortably past asyncio's 64 KiB default, and in the size class the field
#: incident produced — a whole synthesis document echoed onto one stream line.
_LONG_LINE_BYTES = 200_000
_LONG_LINE_CHILD = (
    'import sys\n'
    f"sys.stdout.write('x' * {_LONG_LINE_BYTES})\n"
    "sys.stdout.write('\\n')\n"
    "sys.stdout.write('done\\n')\n"
)
_TALKING_CHILD = (
    'import sys, time\n'
    'for i in range(6):\n'
    "    print(f'line {i}', flush=True)\n"
    '    time.sleep(0.05)\n'
)
#: Talks at a steady pace, long enough in total to outlast an idle window that
#: is still wider than a slow interpreter start.
_PACED_CHILD = (
    'import sys, time\n'
    'for i in range(6):\n'
    "    print(f'line {i}', flush=True)\n"
    '    time.sleep(0.4)\n'
)


async def _run(script: str, tmp_path: Path, idle_timeout_s: float | None, **kw):
    cmd = [sys.executable, '-c', script]
    async with TranscriptWriter(tmp_path / 'tx.log', list(cmd)) as tx:
        return await run_streaming(
            cmd,
            tx,
            cadence=OutputCadence.STREAMING,
            idle_timeout_s=idle_timeout_s,
            **kw,
        )


@pytest.fixture(autouse=True)
def _spawn_allowed(allow_child_spawn: None) -> None:
    """This whole module is about the spawn, so it opts out of that ring."""
    return


class TestWatchdog:
    async def test_a_mute_child_is_killed_and_reported(self, tmp_path: Path) -> None:
        result = await _run(_MUTE_CHILD, tmp_path, 0.3)
        assert result.timed_out is True
        assert result.exit_code != 0

    async def test_the_child_is_killed_rather_than_waited_out(self, tmp_path: Path) -> None:
        # Reporting a timeout while leaving the process running would be worse
        # than the original bug: a leaked child still holding the seat. The mute
        # child would run for 30 s; returning in a fraction of that proves it
        # was killed and reaped, not outlived.
        start = time.monotonic()
        result = await _run(_MUTE_CHILD, tmp_path, 0.3)
        assert result.timed_out is True
        assert time.monotonic() - start < 15.0

    async def test_a_talking_child_runs_past_the_idle_window(self, tmp_path: Path) -> None:
        # Total runtime (startup + ~2.4 s) exceeds the idle timeout (1.5 s), but
        # no single gap does — the clock resets on every line. The clock starts
        # at spawn, so the first gap is the interpreter's own startup; the window
        # leaves room for that, which a 0.2 s window did not on a machine where
        # starting Python takes longer than that.
        result = await _run(_PACED_CHILD, tmp_path, 1.5)
        assert result.timed_out is False
        assert result.exit_code == 0
        assert 'line 5' in result.output

    async def test_disabled_watchdog_lets_a_child_finish(self, tmp_path: Path) -> None:
        result = await _run(_TALKING_CHILD, tmp_path, None)
        assert result.timed_out is False
        assert result.exit_code == 0


class TestTheTripPathThroughTheAdapter:
    """What the *stage* sees when the watchdog fires.

    0.2.0 tested the watchdog at ``run_streaming`` and stopped there, so the
    translation into a ``ClaudeCliResult`` — the thing every stage actually reads
    — had no test at all. That translation is where a trip either becomes a
    retryable failed attempt with a reason, or becomes a silent success.

    Only the argv is substituted — a stalling Python child stands in for a
    ``claude`` binary that goes mute. Everything else is real: the spawn, the
    watchdog, the kill, the transcript finalize and the adapter's translation of
    the result. Substituting the argv rather than the binary is what keeps the
    adapter's own ``-p``-first cmdline out of the test's way.
    """

    @staticmethod
    async def _trip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        async def mute_instead(cmd, transcript, **kwargs):
            return await run_streaming([sys.executable, '-c', _MUTE_CHILD], transcript, **kwargs)

        monkeypatch.setattr(
            'mantis_research.interface.adapters.claude_cli.run_streaming', mute_instead
        )
        adapter = ClaudeCliAdapter(binary='/fake/claude')
        options = ClaudeCliOptions(model='irrelevant', session_id='s', idle_timeout_s=0.3)
        return await adapter.run('prompt', options, tmp_path / 'tx.log')

    async def test_a_tripped_watchdog_is_a_failed_attempt_not_a_success(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        result = await self._trip(tmp_path, monkeypatch)
        assert result.success is False
        assert result.timed_out is True

    async def test_the_reason_names_the_watchdog_and_the_window(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A stage surfaces this string as the topic's `last_error`. "no output
        # for 0s — killed by the watchdog" is the difference between a diagnosis
        # and the `last_error: null` that made the original bug unreadable.
        result = await self._trip(tmp_path, monkeypatch)
        assert result.error is not None
        assert 'watchdog' in result.error
        assert 'no output' in result.error

    async def test_the_trip_declares_a_precondition_failure(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # This assertion used to read the other way: a mute child produced no
        # output, so the text classifier could only call it GENERIC, and GENERIC
        # buys a backoff and two more attempts. That is the loop that spent 2.5
        # hours on twelve identical silences. The adapter knows the child was
        # killed for saying nothing, and now says so (MANT-B59).
        result = await self._trip(tmp_path, monkeypatch)
        assert result.failure_kind is FailureKind.PRECONDITION
        assert classify_failure(result.prose_output) is FailureKind.GENERIC

    async def test_an_abandoned_child_is_also_a_precondition_failure(self) -> None:
        # A child that could not be reaped is not a retry candidate either:
        # retrying spawns a second live tree beside the one still running.
        left_behind = ClaudeCliResult(
            success=False, exit_code=-1, duration_s=1.0, abandoned_pid=4242
        )
        assert left_behind.failure_kind is FailureKind.PRECONDITION

    async def test_an_ordinary_failure_declares_nothing(self) -> None:
        # Silence about the kind means "use the text" — the fallback is intact.
        ordinary = ClaudeCliResult(success=False, exit_code=1, duration_s=1.0)
        assert ordinary.failure_kind is None

    async def test_the_session_id_survives_the_trip(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The stage writes this back to state; losing it on the trip path would
        # strand the killed session as unresumable.
        result = await self._trip(tmp_path, monkeypatch)
        assert result.session_id == 's'


class TestTheStdoutLineCeilingIsDeclared:
    """One long line must not kill a turn that already did its work.

    `asyncio.StreamReader` caps a line at 64 KiB by default and `readline()`
    *raises* past it, so the ceiling was inherited from a stream default chosen
    for interactive terminals. A Claude turn that echoes its own synthesis onto
    one line blew through it — 2 of 2 runs in one report, 7 of 7 in a later
    wave, always after three research briefs and a full synthesis were already
    on disk. These drive the real spawn: the failure lives in the reader, and no
    fake adapter can produce it.
    """

    def test_the_ceiling_is_declared_rather_than_inherited(self) -> None:
        # 64 KiB is asyncio's default and is the number the field exception
        # named. The runner says what it accepts rather than inheriting it.
        assert STREAM_LINE_LIMIT_BYTES > 64 * 1024

    async def test_a_single_line_past_the_default_is_read_not_fatal(self, tmp_path: Path) -> None:
        result = await _run(_LONG_LINE_CHILD, tmp_path, 30.0)
        assert result.exit_code == 0
        assert result.timed_out is False
        assert 'done' in result.output

    async def test_the_long_line_survives_whole_into_the_transcript(self, tmp_path: Path) -> None:
        # Truncating instead of raising would be the other way to lose the turn:
        # the rate-limit classifier and the cost parser both read this text.
        await _run(_LONG_LINE_CHILD, tmp_path, 30.0)
        assert 'x' * _LONG_LINE_BYTES in (tmp_path / 'tx.log').read_text(encoding='utf-8')


class TestTheCadenceContract:
    """`run_streaming` refuses a watchdog it cannot honour (MANT-B58).

    The caller declares whether the child speaks while it works. That is the
    fact the watchdog depends on and the fact nobody was tracking — so the
    runner now requires it rather than assuming it.
    """

    async def test_a_watchdog_over_a_mute_cadence_is_refused(self, tmp_path: Path) -> None:
        cmd = [sys.executable, '-c', _TALKING_CHILD]
        async with TranscriptWriter(tmp_path / 'tx.log', list(cmd)) as tx:
            with pytest.raises(ValueError, match='silence'):
                await run_streaming(cmd, tx, cadence=OutputCadence.TERMINAL, idle_timeout_s=5.0)

    async def test_a_mute_cadence_without_a_watchdog_still_runs(self, tmp_path: Path) -> None:
        cmd = [sys.executable, '-c', _TALKING_CHILD]
        async with TranscriptWriter(tmp_path / 'tx.log', list(cmd)) as tx:
            result = await run_streaming(
                cmd, tx, cadence=OutputCadence.TERMINAL, idle_timeout_s=None
            )
        assert result.exit_code == 0


class TestTheChildIsAudibleWhileItWorks:
    """The events that make a long run legible (MANT-B58/B64).

    Progress bridging shipped in 0.2.0 and reached the MCP path, but no event
    was emitted between a stage starting and finishing — so the longest part of
    the run was still silence, and the caller still gave up.
    """

    async def test_a_line_from_the_child_becomes_an_event(self, tmp_path: Path) -> None:
        seen: list[RunEvent] = []
        result = await _run(_TALKING_CHILD, tmp_path, 5.0, on_event=seen.append, label='synthesis')
        assert result.exit_code == 0
        assert seen, 'a talking child produced no events'
        assert all(e.kind == 'thinking' for e in seen)

    async def test_the_event_names_the_stage_that_is_working(self, tmp_path: Path) -> None:
        seen: list[RunEvent] = []
        await _run(_TALKING_CHILD, tmp_path, 5.0, on_event=seen.append, label='synthesis')
        assert 'synthesis' in seen[0].message

    async def test_a_broken_listener_does_not_fail_the_run(self, tmp_path: Path) -> None:
        def explode(_event: RunEvent) -> None:
            raise RuntimeError('the audience left')

        result = await _run(_TALKING_CHILD, tmp_path, 5.0, on_event=explode)
        assert result.exit_code == 0


class TestTheChildGetsNoStdin:
    async def test_the_child_sees_end_of_input_immediately(self, tmp_path: Path) -> None:
        # Without this the CLI waits 3 s for stdin on every single turn and
        # prints a warning that is not JSON into the middle of the envelope.
        script = 'import sys; print(repr(sys.stdin.read()), flush=True)'
        result = await _run(script, tmp_path, 5.0)
        assert result.exit_code == 0
        assert "''" in result.output


class TestTheChildCanBeGivenInput:
    """``stdin_text``: a prompt on standard input instead of the command line.

    opencode reads its prompt from standard input when no message argument is given, and that
    is the only route that delivers it once and byte-exact: after ``--`` it arrives twice, and as
    an argument a dash-led prompt prints the help text and the command line caps at 32,766
    characters on Windows. The text is written from a task beside the reader, so a child that
    writes before it has read everything never blocks the runner.
    """

    #: Non-ASCII letters, an emoji, quotes, backslashes, a newline and a leading dash.
    _SPECIAL = (
        '-leading dash, "double" and \'single\' quotes, C:\\back\\slashes,\nação, 日本語, 🦐 end'
    )

    async def test_the_child_reads_the_texts_utf8_bytes(self, tmp_path: Path) -> None:
        script = 'import sys; sys.stdout.write(sys.stdin.buffer.read().hex()); sys.stdout.flush()'
        result = await _run(script, tmp_path, 30.0, stdin_text=self._SPECIAL)
        assert result.exit_code == 0
        assert result.output.strip() == self._SPECIAL.encode('utf-8').hex()

    async def test_a_child_that_writes_before_it_reads_does_not_block(self, tmp_path: Path) -> None:
        # One megabyte out before one megabyte in: a runner that wrote the whole input before
        # it started reading would wait on a child that waits on it.
        size = 1024 * 1024
        script = (
            'import hashlib, sys\n'
            f"sys.stdout.write(('y' * 1023 + '\\n') * ({size} // 1024))\n"
            'sys.stdout.flush()\n'
            'data = sys.stdin.buffer.read()\n'
            "sys.stdout.write('digest ' + hashlib.sha256(data).hexdigest() + '\\n')\n"
        )
        text = 'z' * size
        result = await _run(script, tmp_path, 60.0, stdin_text=text)
        assert result.exit_code == 0
        assert result.timed_out is False
        expected = hashlib.sha256(text.encode('utf-8')).hexdigest()
        assert f'digest {expected}' in result.output

    async def test_an_empty_text_is_an_empty_input(self, tmp_path: Path) -> None:
        script = 'import sys; print(repr(sys.stdin.read()), flush=True)'
        result = await _run(script, tmp_path, 30.0, stdin_text='')
        assert result.exit_code == 0
        assert "''" in result.output


class TestTheChildsEnvironment:
    """``env``: the child's whole environment when given, inheritance when not."""

    _REPORT = (
        'import os\n'
        "print('parent-only' in os.environ.get('MANTIS_TEST_PARENT_ONLY', ''), flush=True)\n"
        "print(os.environ.get('MANTIS_TEST_CHILD_ONLY', 'absent'), flush=True)\n"
    )

    async def test_a_given_environment_is_the_whole_environment(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv('MANTIS_TEST_PARENT_ONLY', 'parent-only')
        # A small environment of the test's own, not a copy of this process's: a failure
        # report prints the arguments, and this process's environment is not the test's to print.
        env = {'MANTIS_TEST_CHILD_ONLY': 'child-only'}
        if 'SYSTEMROOT' in os.environ:  # Windows: the interpreter needs it to start
            env['SYSTEMROOT'] = os.environ['SYSTEMROOT']
        result = await _run(self._REPORT, tmp_path, 30.0, env=env)
        assert result.exit_code == 0
        assert result.output.split() == ['False', 'child-only']

    async def test_no_environment_inherits_this_processs(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv('MANTIS_TEST_PARENT_ONLY', 'parent-only')
        result = await _run(self._REPORT, tmp_path, 30.0)
        assert result.exit_code == 0
        assert result.output.split() == ['True', 'absent']


class TestTheSeatIsNotHeldByAChildThatWillNotDie:
    """The kill must bound the wait, not just ask nicely (MANT-B63).

    After the watchdog fired, the runner asked the child to stop and then
    awaited it with no bound at all — while the seat lock sat on the enclosing
    exit stack, so it was released only when that await returned. One field
    attempt recorded `turn_1_duration_s: 4502` against a 600 s watchdog, and
    four runs serialised across two and a half hours behind each other.
    """

    #: Mute, but short-lived: `_terminate` is stubbed out here, so this child
    #: really is left running — it must clean up after itself rather than
    #: outlive the test session.
    _BRIEFLY_MUTE = 'import time; time.sleep(2)'

    #: Mute and never reads its input, for longer than the call may take: what is left of
    #: the input it was given can only be dropped, never delivered.
    _MUTE_NON_READER = 'import time; time.sleep(15)'

    @staticmethod
    async def _unreapable(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, script: str = _BRIEFLY_MUTE, **kw
    ):
        async def dont_actually_kill(_process) -> None:
            return

        monkeypatch.setattr(
            'mantis_research.interface.adapters._subprocess._terminate', dont_actually_kill
        )
        monkeypatch.setattr('mantis_research.interface.adapters._subprocess.REAP_TIMEOUT_S', 0.4)
        result = await _run(script, tmp_path, 0.3, **kw)
        # The runner deliberately walked away from this child; the test is
        # responsible for it, or the pipe outlives the event loop.
        if result.abandoned_pid is not None:
            with contextlib.suppress(OSError):
                os.kill(result.abandoned_pid, signal.SIGTERM)
            await asyncio.sleep(0.2)
        return result

    async def test_the_runner_returns_rather_than_waiting_forever(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        start = time.monotonic()
        result = await self._unreapable(tmp_path, monkeypatch)
        assert time.monotonic() - start < 10.0
        assert result.timed_out is True

    async def test_an_abandoned_child_is_named_not_silently_dropped(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        result = await self._unreapable(tmp_path, monkeypatch)
        assert result.abandoned_pid is not None

    async def test_an_unreaped_child_is_never_reported_as_exit_zero(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # `process.returncode or 0` reads None — a child still running — as a
        # clean exit, which is the one value that must never be invented here.
        result = await self._unreapable(tmp_path, monkeypatch)
        assert result.exit_code != 0

    async def test_input_the_child_never_read_does_not_hold_the_call(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Megabytes of input to a child that never reads them and cannot be reaped: the
        # pending write must be dropped when the runner gives up on the child, not waited
        # out until the child dies (15 s here). The bound is far above the 0.3 s watchdog
        # plus the 0.4 s reap window, so a loaded machine does not trip it.
        start = time.monotonic()
        result = await self._unreapable(
            tmp_path,
            monkeypatch,
            script=self._MUTE_NON_READER,
            stdin_text='x' * (4 * 1024 * 1024),
        )
        elapsed = time.monotonic() - start
        assert result.abandoned_pid is not None
        assert elapsed < 8.0, f'the call took {elapsed:.1f}s, waiting on unread input'


class TestWorkingDirectory:
    async def test_the_child_starts_in_the_directory_it_is_given(self, tmp_path: Path) -> None:
        # MANT-02: the runner used to leave the working directory unset, so the
        # child started wherever the caller did.
        neutral = tmp_path / 'neutral'
        neutral.mkdir()
        result = await _run('import os; print(os.getcwd())', tmp_path, None, cwd=neutral)
        assert result.exit_code == 0
        assert _same_directory(result.output.strip(), neutral)


def _same_directory(reported: str, expected: Path) -> bool:
    return Path(reported).resolve() == expected.resolve()
