"""opencode headless adapter — drives ``opencode run`` for the synthesis family (ADR-0013).

A second local agent beside :mod:`~mantis_research.interface.adapters.claude_cli`, behind the
same seam (:mod:`~mantis_research.interface.adapters.local_agent`): it takes the
:class:`ClaudeCliOptions` every stage already builds and maps each field to opencode 2.2.5, as
recorded against a local stub model:

- The command line is ``opencode run --standalone --auto --format json --model <provider/model>
  --agent <per-call agent>``, then ``--session <id>`` for a resume, ``--title <name>`` when the
  call is named, then ``extra_args``. ``--standalone`` gives each call a private server, which is
  what four concurrent calls in one data store were measured with, so the adapter takes no lock
  and no seat. ``effort`` is not passed: opencode has no effort flag.
- The prompt goes on standard input, never on the command line: after ``--`` opencode sends it
  twice, and as an argument a dash-led prompt prints the help text and a Windows command line
  caps at 32,766 characters. On standard input it arrived once and byte-exact.
- Every call runs under an agent of its own, carried in ``OPENCODE_CONFIG_CONTENT``: a primary
  agent that denies everything, then allows the mapped tools (:data:`TOOL_PERMISSIONS`) and one
  ``external_directory`` rule per ``add_dirs`` folder. opencode's default agent writes outside the
  working folder even without ``--auto``, so no call runs without one. ``append_system_prompt``
  becomes the agent's system text, which replaces opencode's harness prompt (opencode still adds
  its model, date and environment parts after it). Nothing is written to any configuration
  folder.
- opencode chooses its own session ids (``ses_…``). The adapter keeps, per instance, a map from
  the id a stage asked for to opencode's, returns the asked-for id (the one the stage records and
  resumes by), and refuses to resume an id it did not start, before anything spawns: opencode
  would otherwise create a fresh session for an unknown ``ses_`` id and the resume would silently
  lose the first turn.

The event stream is read by :func:`~mantis_research.core.opencode_stream.parse_opencode_stream`.
opencode writes one event per completed part, so its silences are the generation and run of one
part, and the silence watchdog applies as it does to Claude's ``stream-json``.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import uuid
from dataclasses import dataclass
from pathlib import PurePath
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final

import structlog

from mantis_research.core.cli_stream import OutputCadence
from mantis_research.core.errors import ForeignText, RefusedError
from mantis_research.core.opencode_stream import parse_opencode_stream
from mantis_research.core.paths import child_workdir
from mantis_research.core.retry import FailureKind
from mantis_research.core.settings import settings
from mantis_research.interface.adapters._subprocess import run_streaming
from mantis_research.interface.transcripts import TranscriptWriter

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from mantis_research.interface.adapters.claude_cli import ClaudeCliOptions

log = structlog.get_logger(__name__)

#: The opencode version the command line, the tool map and the folder rules were measured on.
MEASURED_VERSION: Final = '2.2.5'

#: Each stage tool name to the opencode permission actions that allow it. On opencode 2.2.5 the
#: write tool answers to ``edit``: allowing ``write`` offered no write tool, and allowing ``edit``
#: offered ``write``, ``edit`` and ``opencode_worktree_remove`` (``patch`` in their place for a
#: model with a gpt-like id). A tool outside this map raises when the call is built, so the set a
#: stage allows can never widen silently.
TOOL_PERMISSIONS: Final[Mapping[str, tuple[str, ...]]] = MappingProxyType(
    {
        'Read': ('read',),
        'Write': ('edit',),
        'WebSearch': ('websearch',),
        'WebFetch': ('webfetch',),
    }
)

#: Binaries ``cmd.exe`` would run, re-parsing their arguments: refused at preflight.
_BATCH_SUFFIXES: Final = frozenset({'.cmd', '.bat'})

#: The environment variable opencode reads one inline JSON configuration from.
_CONFIG_VARIABLE: Final = 'OPENCODE_CONFIG_CONTENT'

#: Stands in for opencode's session id after a dry-run turn, which started no session, so a
#: dry-run resume of it is not refused.
_DRY_RUN_SESSION: Final = 'ses_dry_run'

_VERSION_NUMBER: Final = re.compile(r'(\d+\.\d+\.\d+)')

#: ``exit_code`` of a result for a call that spawned nothing.
_NOT_SPAWNED: Final = -1


@dataclass(frozen=True, slots=True)
class OpencodeCliResult:
    """Return shape from ``OpencodeCliAdapter.run``: every ``ClaudeCliResult`` field, and two more.

    ``session_id`` is the id the stage asked for, or the one it resumed; ``native_session_id`` is
    opencode's own, recorded for the transcript and for a human. ``declared_failure_kind`` is set
    by the refusals that spawn nothing (an unknown resume id, a missing model): the same call would
    be refused again, which is what :attr:`FailureKind.PRECONDITION` tells the retry loop.
    """

    success: bool
    exit_code: int
    duration_s: float
    raw_output: str = ''
    error: str | None = None
    session_id: str | None = None
    timed_out: bool = False
    prose_output: str = ''
    cost_usd: float | None = None
    abandoned_pid: int | None = None
    native_session_id: str | None = None
    declared_failure_kind: FailureKind | None = None

    @property
    def failure_kind(self) -> FailureKind | None:
        """The failure's class, when this result knows it.

        A declared kind comes first. Then, as for the Claude adapter, a child killed for silence
        or one that could not be reaped is a precondition failure. Anything else declares nothing
        and lets the text classifier decide.
        """
        if self.declared_failure_kind is not None:
            return self.declared_failure_kind
        if self.timed_out or self.abandoned_pid is not None:
            return FailureKind.PRECONDITION
        return None


class OpencodeCliAdapter:
    """Adapter that drives ``opencode run`` for one headless turn per call.

    The binary is resolved once, at construction: ``binary``, then the ``MANTIS_OPENCODE_BINARY``
    setting, then ``opencode`` on the PATH. ``env`` is added to this process's environment for
    every child the adapter starts (the version probe included), which is how a caller points
    opencode at a home and configuration of its own; by default the child inherits this process's
    environment, as a Claude child does.
    """

    name: str = 'opencode_cli'

    def __init__(self, binary: str | None = None, *, env: Mapping[str, str] | None = None) -> None:
        self._binary = (
            binary or settings.MANTIS_OPENCODE_BINARY or shutil.which('opencode') or 'opencode'
        )
        self._env: dict[str, str] = dict(env) if env is not None else {}
        #: The id each stage asked for, to the opencode session it started.
        self._sessions: dict[str, str] = {}

    @property
    def binary(self) -> str:
        return self._binary

    # ── lifecycle ─────────────────────────────────────────────────

    def preflight(self) -> None:
        """Verify the binary is a native executable that answers ``--version``.

        Raises :class:`RefusedError` naming ``MANTIS_OPENCODE_BINARY`` when the binary is a
        ``.cmd`` or ``.bat`` file, which ``cmd.exe`` would run and re-parse the arguments of, or
        when it is not found; and when ``--version`` fails, whose output goes to the log. A version
        other than the measured one is logged as a warning, not refused. The model and the
        provider's credential are not checked: a stage's options carry the model, and opencode has
        no command that proves a credential.
        """
        if PurePath(self._binary).suffix.lower() in _BATCH_SUFFIXES:
            msg = (
                f'opencode binary {self._binary!r} is a batch file, which cmd.exe would run and '
                f're-parse the arguments of. Set MANTIS_OPENCODE_BINARY to the native opencode '
                f'executable (an npm install keeps it under node_modules).'
            )
            raise RefusedError(msg)
        if not shutil.which(self._binary):
            msg = (
                f'opencode CLI not found at {self._binary!r}. Install opencode, or set '
                f'MANTIS_OPENCODE_BINARY to its native executable.'
            )
            raise RefusedError(msg)
        try:
            done = subprocess.run(  # noqa: S603 — fixed args, no shell
                [self._binary, '--version'],
                capture_output=True,
                check=True,
                timeout=15,
                encoding='utf-8',
                errors='replace',
                env=self._child_env(),
            )
        except subprocess.CalledProcessError as e:
            log.error('opencode --version failed', output=e.stderr or e.stdout)
            msg = f'opencode --version exited {e.returncode}; what it printed is in the log'
            raise RefusedError(msg) from e
        except (OSError, subprocess.TimeoutExpired) as e:
            log.error('opencode --version could not run', error=str(e))
            msg = (
                f'opencode --version could not run ({type(e).__name__}); the details are in the log'
            )
            raise RefusedError(msg) from e
        found = _VERSION_NUMBER.search(done.stdout or '')
        version = found.group(1) if found else None
        if version != MEASURED_VERSION:
            log.warning(
                f"opencode reports version {version or 'unknown'}; the adapter's tool and "
                f'permission map was measured on {MEASURED_VERSION} only',
                binary=self._binary,
                printed=(done.stdout or '').strip()[:200],
            )

    # ── per-attempt call ──────────────────────────────────────────

    async def run(
        self,
        prompt: str,
        options: ClaudeCliOptions,
        transcript_path: Path,
        *,
        dry_run: bool = False,
    ) -> OpencodeCliResult:
        """Run one ``opencode run`` turn. Captures the transcript and the raw output.

        Refuses, before anything spawns, a model that is not a ``provider/model`` id when
        ``MANTIS_OPENCODE_MODEL`` is unset, and a resume of an id this adapter did not start; both
        return a precondition failure. A tool outside :data:`TOOL_PERMISSIONS` raises
        ``ValueError``. The child starts in :func:`child_workdir`, as a Claude child does, and is
        killed if it says nothing for ``options.idle_timeout_s``.
        """
        asked = options.resume_session_id or options.session_id or str(uuid.uuid4())
        model = _model_for(options.model)
        if model is None:
            return _refused(
                asked,
                f'opencode needs a provider/model id, and this call names {options.model!r}, a '
                f'Claude alias opencode cannot resolve. Set MANTIS_OPENCODE_MODEL to the opencode '
                f'model the synthesis family should use (for example provider/model).',
            )
        native_resume: str | None = None
        if options.resume_session_id:
            native_resume = self._sessions.get(options.resume_session_id)
            if native_resume is None:
                return _refused(
                    asked,
                    f'cannot resume session {options.resume_session_id!r}: this opencode adapter '
                    f'did not start it, so it has no opencode session to continue. A fresh '
                    f'session would lose the earlier turn, so the call is refused.',
                )

        agent = f'mantis-{uuid.uuid4().hex}'
        config = per_call_config(agent, options)
        cmd = self._build_cmd(model, agent, options, native_resume)

        if dry_run:
            async with TranscriptWriter(transcript_path, list(cmd)) as tx:
                tx.write_dry_run_marker()
            if native_resume is None:
                self._sessions[asked] = _DRY_RUN_SESSION
            return OpencodeCliResult(success=True, exit_code=0, duration_s=0.0, session_id=asked)

        workdir = child_workdir()
        workdir.mkdir(parents=True, exist_ok=True)
        env = {**self._child_env(), _CONFIG_VARIABLE: json.dumps(config)}
        start = time.monotonic()
        async with TranscriptWriter(transcript_path, list(cmd)) as tx:
            stream = await run_streaming(
                cmd,
                tx,
                cadence=OutputCadence.STREAMING,
                idle_timeout_s=options.idle_timeout_s,
                on_event=options.on_event,
                label=options.name or 'opencode',
                cwd=workdir,
                env=env,
                stdin_text=prompt,
            )
        duration = time.monotonic() - start
        summary = parse_opencode_stream(stream.output)
        native = summary.native_session_id or native_resume
        if native_resume is None and summary.native_session_id:
            self._sessions[asked] = summary.native_session_id

        success = not stream.timed_out and stream.exit_code == 0 and not summary.is_error
        error: str | None = None
        if stream.timed_out:
            error = (
                f'opencode produced no output for {options.idle_timeout_s:.0f}s '
                f'— killed by the watchdog'
            )
        elif summary.error_message:
            error = ForeignText(summary.error_message, 'opencode reported an error')
        elif stream.exit_code != 0:
            error = f'opencode exited {stream.exit_code}'
        elif not success:
            error = 'opencode exited 0, but its turn did not finish with a final answer'
        return OpencodeCliResult(
            success=success,
            exit_code=stream.exit_code,
            duration_s=duration,
            raw_output=stream.output,
            error=error,
            session_id=asked,
            timed_out=stream.timed_out,
            prose_output=summary.prose,
            cost_usd=summary.cost_usd,
            abandoned_pid=stream.abandoned_pid,
            native_session_id=native,
        )

    # ── cmd assembly ──────────────────────────────────────────────

    def _build_cmd(
        self,
        model: str,
        agent: str,
        options: ClaudeCliOptions,
        native_resume: str | None,
    ) -> list[str]:
        cmd = [self._binary, 'run', '--standalone', '--auto', '--format', 'json']
        cmd += ['--model', model, '--agent', agent]
        if native_resume is not None:
            cmd += ['--session', native_resume]
        if options.name:
            cmd += ['--title', options.name]
        cmd += list(options.extra_args)
        return cmd

    def _child_env(self) -> dict[str, str]:
        """This process's environment plus the constructor's, which every child here gets."""
        return {**os.environ, **self._env}


def per_call_config(agent: str, options: ClaudeCliOptions) -> dict[str, Any]:
    """The inline opencode configuration that defines this call's agent, and only it.

    Deny everything, then allow each mapped tool and each ``add_dirs`` folder with its subfolders
    (``<folder>/*``, forward slashes). Raises ``ValueError`` for a tool outside
    :data:`TOOL_PERMISSIONS`.
    """
    permissions: list[dict[str, str]] = [{'action': '*', 'resource': '*', 'effect': 'deny'}]
    actions: list[str] = []
    for tool in options.allowed_tools:
        mapped = TOOL_PERMISSIONS.get(tool)
        if mapped is None:
            msg = (
                f'tool {tool!r} has no opencode permission mapped; the adapter allows only '
                f'{sorted(TOOL_PERMISSIONS)}'
            )
            raise ValueError(msg)
        actions += [a for a in mapped if a not in actions]
    permissions += [{'action': a, 'resource': '*', 'effect': 'allow'} for a in actions]
    for folder in options.add_dirs:
        resource = f'{PurePath(folder).as_posix().rstrip("/")}/*'
        permissions.append(
            {'action': 'external_directory', 'resource': resource, 'effect': 'allow'}
        )
    definition: dict[str, Any] = {
        'description': 'mantis-research per-call agent',
        'mode': 'primary',
        'permissions': permissions,
    }
    if options.append_system_prompt:
        definition['system'] = options.append_system_prompt
    return {'agents': {agent: definition}}


def _model_for(requested: str) -> str | None:
    """A stage's model as opencode's: itself when it is ``provider/model``, else the setting."""
    if '/' in requested:
        return requested
    return settings.MANTIS_OPENCODE_MODEL or None


def _refused(asked: str, error: str) -> OpencodeCliResult:
    """A precondition failure for a call that spawned nothing."""
    return OpencodeCliResult(
        success=False,
        exit_code=_NOT_SPAWNED,
        duration_s=0.0,
        error=error,
        session_id=asked,
        declared_failure_kind=FailureKind.PRECONDITION,
    )
