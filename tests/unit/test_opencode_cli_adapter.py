"""The opencode headless adapter: its command line, its per-call agent, its sessions, its result.

Every field mapping here was decided from recordings of opencode 2.2.5 against a local stub model
(the streams under ``tests/data/opencode/`` are some of them). The adapter is driven for real:
``run_streaming`` spawns, but the binary is replaced by this interpreter running a small replay
script that records what it was given (its arguments, its standard input, its working folder, its
per-call configuration) and writes a recorded stream back. Windows cannot run a script as a
binary, so the replay wraps ``run_streaming`` and swaps the first argument, the pattern of
``test_child_watchdog.py``. No test here reaches a real opencode: each passes a binary path of its
own, and the one that exercises the PATH fallback puts its own sentinel first on PATH.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
import structlog

from mantis_research.core.cli_stream import ClaudeOutputFormat, OutputCadence
from mantis_research.core.retry import FailureKind
from mantis_research.interface.adapters import _subprocess, opencode_cli
from mantis_research.interface.adapters.claude_cli import ClaudeCliOptions
from mantis_research.interface.adapters.opencode_cli import (
    TOOL_PERMISSIONS,
    OpencodeCliAdapter,
    OpencodeCliResult,
)

DATA = Path(__file__).resolve().parent.parent / 'data' / 'opencode'
#: The session id the recorded text-only stream carries.
TEXT_ONLY_SESSION = 'ses_d6f53e01cffee81hk4MrcRNpIj'
MODEL = 'stub/stub-model'
FAKE_BINARY = str(Path('/fake/bin/opencode'))

_REPLAY = """\
import json, os, sys
data = sys.stdin.buffer.read()
record = os.environ.get('MANTIS_TEST_REPLAY_RECORD')
if record:
    with open(record, 'a', encoding='utf-8') as fh:
        fh.write(json.dumps({
            'argv': sys.argv[1:],
            'stdin': data.decode('utf-8'),
            'cwd': os.getcwd(),
            'config': os.environ.get('OPENCODE_CONFIG_CONTENT'),
            'marker': os.environ.get('MANTIS_TEST_MARKER'),
        }) + '\\n')
stream = os.environ.get('MANTIS_TEST_REPLAY_STREAM')
if stream:
    with open(stream, 'rb') as fh:
        sys.stdout.buffer.write(fh.read())
    sys.stdout.flush()
if os.environ.get('MANTIS_TEST_REPLAY_MUTE'):
    import time
    time.sleep(30)
sys.exit(int(os.environ.get('MANTIS_TEST_REPLAY_EXIT', '0')))
"""


@dataclass
class Spawns:
    """What ``run_streaming`` was asked to spawn, and what the replayed child saw."""

    record: Path
    calls: list[dict[str, Any]] = field(default_factory=list)

    def seen(self) -> list[dict[str, Any]]:
        if not self.record.exists():
            return []
        lines = self.record.read_text(encoding='utf-8').splitlines()
        return [json.loads(line) for line in lines]


@pytest.fixture
def spawns(allow_child_spawn: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Spawns:
    script = tmp_path / 'replay_opencode.py'
    script.write_text(_REPLAY, encoding='utf-8')
    record = tmp_path / 'replay-record.jsonl'
    monkeypatch.setenv('MANTIS_TEST_REPLAY_RECORD', str(record))
    monkeypatch.setenv('MANTIS_TEST_REPLAY_STREAM', str(DATA / 'text-only.jsonl'))
    monkeypatch.delenv('MANTIS_TEST_REPLAY_EXIT', raising=False)
    monkeypatch.delenv('MANTIS_TEST_REPLAY_MUTE', raising=False)
    found = Spawns(record=record)

    async def replay_instead(cmd: list[str], transcript: Any, **kwargs: Any) -> Any:
        found.calls.append({'cmd': list(cmd), **kwargs})
        return await _subprocess.run_streaming(
            [sys.executable, str(script), *cmd[1:]], transcript, **kwargs
        )

    monkeypatch.setattr(
        'mantis_research.interface.adapters.opencode_cli.run_streaming', replay_instead
    )
    return found


@pytest.fixture
def no_model_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(opencode_cli.settings, 'MANTIS_OPENCODE_MODEL', None)


def _options(**overrides: Any) -> ClaudeCliOptions:
    values: dict[str, Any] = {'model': MODEL, 'session_id': 'mantis-1', 'allowed_tools': ('Read',)}
    values.update(overrides)
    return ClaudeCliOptions(**values)


async def _run(
    adapter: OpencodeCliAdapter, tmp_path: Path, prompt: str = 'the prompt', **overrides: Any
) -> OpencodeCliResult:
    return await adapter.run(prompt, _options(**overrides), tmp_path / 'tx.log')


def _agent(call: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """The one per-call agent a spawn's configuration carries, by name."""
    config = json.loads(call['env']['OPENCODE_CONFIG_CONTENT'])
    ((name, agent),) = config['agents'].items()
    return name, agent


def _same_directory(reported: str, expected: Path) -> bool:
    return Path(reported).resolve() == expected.resolve()


def _allowed(agent: dict[str, Any], action: str | None = None) -> list[str]:
    rules = [r for r in agent['permissions'] if r['effect'] == 'allow']
    if action is None:
        return [r['action'] for r in rules]
    return [r['resource'] for r in rules if r['action'] == action]


# ── construction and preflight ─────────────────────────────────────────


class TestTheBinary:
    def test_a_given_binary_is_used(self) -> None:
        assert OpencodeCliAdapter(binary=FAKE_BINARY).binary == FAKE_BINARY

    def test_the_setting_names_it_when_none_is_given(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(opencode_cli.settings, 'MANTIS_OPENCODE_BINARY', FAKE_BINARY)
        assert OpencodeCliAdapter().binary == FAKE_BINARY

    def test_the_path_is_the_last_resort(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        # A sentinel of the test's own, first on PATH, so the lookup never reaches a real one.
        sentinel = tmp_path / ('opencode.exe' if os.name == 'nt' else 'opencode')
        sentinel.write_bytes(b'')
        sentinel.chmod(0o755)
        monkeypatch.setattr(opencode_cli.settings, 'MANTIS_OPENCODE_BINARY', None)
        monkeypatch.setenv('PATH', f'{tmp_path}{os.pathsep}{os.environ.get("PATH", "")}')
        assert Path(OpencodeCliAdapter().binary).resolve() == sentinel.resolve()


class TestPreflight:
    @pytest.mark.parametrize('name', ['opencode.cmd', 'opencode.bat', 'OPENCODE.CMD'])
    def test_a_batch_file_is_refused_naming_the_setting(self, name: str, tmp_path: Path) -> None:
        shim = tmp_path / name
        shim.write_text('@echo off\n', encoding='utf-8')
        with pytest.raises(RuntimeError, match='MANTIS_OPENCODE_BINARY'):
            OpencodeCliAdapter(binary=str(shim)).preflight()

    def test_a_missing_binary_is_refused_naming_the_setting(self, tmp_path: Path) -> None:
        with pytest.raises(RuntimeError, match='MANTIS_OPENCODE_BINARY'):
            OpencodeCliAdapter(binary=str(tmp_path / 'no-such-opencode')).preflight()

    def test_a_failing_version_is_refused(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def failing(cmd: list[str], **_kwargs: Any) -> Any:
            raise subprocess.CalledProcessError(1, cmd, output='', stderr='broken install')

        monkeypatch.setattr(opencode_cli.subprocess, 'run', failing)
        with (
            structlog.testing.capture_logs() as logs,
            pytest.raises(RuntimeError, match='--version exited 1') as refused,
        ):
            OpencodeCliAdapter(binary=sys.executable).preflight()
        # What a process printed is for the log; the message reaches an MCP caller.
        assert 'broken install' not in str(refused.value)
        assert [e['output'] for e in logs] == ['broken install']

    @staticmethod
    def _version(monkeypatch: pytest.MonkeyPatch, printed: str) -> list[dict[str, Any]]:
        seen: list[dict[str, Any]] = []

        def version(cmd: list[str], **kwargs: Any) -> Any:
            seen.append({'cmd': cmd, **kwargs})
            return subprocess.CompletedProcess(cmd, 0, stdout=printed, stderr='')

        monkeypatch.setattr(opencode_cli.subprocess, 'run', version)
        return seen

    def test_the_measured_version_passes_quietly(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._version(monkeypatch, 'opencode v2.2.5\n')
        with structlog.testing.capture_logs() as logs:
            OpencodeCliAdapter(binary=sys.executable).preflight()
        assert not [e for e in logs if e['log_level'] == 'warning']

    @pytest.mark.parametrize('printed', ['opencode v2.3.0\n', 'opencode v2.2.50\n', 'no number\n'])
    def test_another_version_warns_and_does_not_refuse(
        self, monkeypatch: pytest.MonkeyPatch, printed: str
    ) -> None:
        self._version(monkeypatch, printed)
        with structlog.testing.capture_logs() as logs:
            OpencodeCliAdapter(binary=sys.executable).preflight()
        warnings = [e for e in logs if e['log_level'] == 'warning']
        assert len(warnings) == 1
        assert '2.2.5' in warnings[0]['event']

    def test_the_version_runs_in_the_environment_the_runs_get(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # So a preflight inside a test home writes nothing to a real opencode log.
        seen = self._version(monkeypatch, 'opencode v2.2.5\n')
        monkeypatch.setenv('MANTIS_TEST_PARENT', 'parent')
        adapter = OpencodeCliAdapter(binary=sys.executable, env={'MANTIS_TEST_HOME': 'home'})
        adapter.preflight()
        (call,) = seen
        assert call['cmd'] == [sys.executable, '--version']
        assert call['env']['MANTIS_TEST_HOME'] == 'home'
        assert call['env']['MANTIS_TEST_PARENT'] == 'parent'

    def test_a_real_version_probe_runs(self, allow_child_spawn: None) -> None:
        # This interpreter stands in for the binary: it prints a version that is not 2.2.5,
        # which warns, and exits 0, which passes.
        OpencodeCliAdapter(binary=sys.executable).preflight()


# ── the command line ───────────────────────────────────────────────────


class TestTheCommandLine:
    async def test_a_fresh_call(self, spawns: Spawns, tmp_path: Path) -> None:
        result = await _run(OpencodeCliAdapter(binary=FAKE_BINARY), tmp_path)
        assert result.success is True
        (call,) = spawns.calls
        name, _agent_config = _agent(call)
        assert call['cmd'] == [
            FAKE_BINARY,
            'run',
            '--standalone',
            '--auto',
            '--format',
            'json',
            '--model',
            MODEL,
            '--agent',
            name,
        ]

    async def test_the_prompt_goes_on_standard_input_only(
        self, spawns: Spawns, tmp_path: Path
    ) -> None:
        prompt = '-a prompt that starts with a dash, "quoted", C:\\path, ação 🦐\nsecond line'
        await _run(OpencodeCliAdapter(binary=FAKE_BINARY), tmp_path, prompt=prompt)
        (call,) = spawns.calls
        assert call['stdin_text'] == prompt
        assert prompt not in call['cmd']
        (child,) = spawns.seen()
        assert child['stdin'] == prompt

    async def test_a_name_becomes_the_title(self, spawns: Spawns, tmp_path: Path) -> None:
        await _run(OpencodeCliAdapter(binary=FAKE_BINARY), tmp_path, name='synthesis-topic-1')
        (call,) = spawns.calls
        assert call['cmd'][-2:] == ['--title', 'synthesis-topic-1']

    async def test_extra_args_come_last(self, spawns: Spawns, tmp_path: Path) -> None:
        await _run(
            OpencodeCliAdapter(binary=FAKE_BINARY),
            tmp_path,
            name='n',
            extra_args=('--print-logs',),
        )
        (call,) = spawns.calls
        assert call['cmd'][-3:] == ['--title', 'n', '--print-logs']

    async def test_effort_is_not_passed(self, spawns: Spawns, tmp_path: Path) -> None:
        await _run(OpencodeCliAdapter(binary=FAKE_BINARY), tmp_path, effort='max')
        (call,) = spawns.calls
        assert 'max' not in call['cmd']
        assert not [a for a in call['cmd'] if 'effort' in a or 'variant' in a]

    async def test_a_variant_suffix_on_the_model_travels_unchanged(
        self, spawns: Spawns, tmp_path: Path
    ) -> None:
        await _run(OpencodeCliAdapter(binary=FAKE_BINARY), tmp_path, model='stub/stub-model#high')
        (call,) = spawns.calls
        assert call['cmd'][call['cmd'].index('--model') + 1] == 'stub/stub-model#high'

    async def test_the_child_starts_in_the_fixed_folder(
        self, spawns: Spawns, tmp_path: Path
    ) -> None:
        # The suite points the fixed folder at the test's own (tests/conftest.py).
        fixed = tmp_path / 'child-cwd'
        await _run(OpencodeCliAdapter(binary=FAKE_BINARY), tmp_path)
        (call,) = spawns.calls
        assert call['cwd'] == fixed
        (child,) = spawns.seen()
        assert _same_directory(child['cwd'], fixed)

    async def test_the_stream_is_watched_for_silence(self, spawns: Spawns, tmp_path: Path) -> None:
        # The requested format is a Claude notion; opencode always streams JSON events.
        await _run(
            OpencodeCliAdapter(binary=FAKE_BINARY),
            tmp_path,
            output_format=ClaudeOutputFormat.TEXT,
            idle_timeout_s=None,
        )
        await _run(OpencodeCliAdapter(binary=FAKE_BINARY), tmp_path, idle_timeout_s=42.0)
        first, second = spawns.calls
        assert first['cadence'] is OutputCadence.STREAMING
        assert first['idle_timeout_s'] is None
        assert second['idle_timeout_s'] == 42.0

    async def test_the_seat_is_not_taken(
        self, spawns: Spawns, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def no_seat(*_args: Any, **_kwargs: Any) -> Any:
            raise AssertionError('the opencode adapter took the Claude seat')

        monkeypatch.setattr('mantis_research.interface.seat.async_seat_lock', no_seat)
        result = await _run(OpencodeCliAdapter(binary=FAKE_BINARY), tmp_path, seat_owner='b/t')
        assert result.success is True


class TestTheEnvironment:
    async def test_the_child_gets_this_process_plus_the_constructor_plus_the_agent(
        self, spawns: Spawns, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv('MANTIS_TEST_PARENT', 'parent')
        adapter = OpencodeCliAdapter(binary=FAKE_BINARY, env={'MANTIS_TEST_MARKER': 'home'})
        await _run(adapter, tmp_path)
        (call,) = spawns.calls
        env = call['env']
        assert env['MANTIS_TEST_PARENT'] == 'parent'
        assert env['MANTIS_TEST_MARKER'] == 'home'
        assert 'OPENCODE_CONFIG_CONTENT' in env
        (child,) = spawns.seen()
        assert child['marker'] == 'home'
        assert child['config'] == env['OPENCODE_CONFIG_CONTENT']

    async def test_the_constructor_environment_outranks_this_processs(
        self, spawns: Spawns, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv('MANTIS_TEST_MARKER', 'parent')
        adapter = OpencodeCliAdapter(binary=FAKE_BINARY, env={'MANTIS_TEST_MARKER': 'home'})
        await _run(adapter, tmp_path)
        (child,) = spawns.seen()
        assert child['marker'] == 'home'


# ── the per-call agent ─────────────────────────────────────────────────


class TestThePerCallAgent:
    async def test_it_is_a_primary_agent_that_denies_everything_first(
        self, spawns: Spawns, tmp_path: Path
    ) -> None:
        await _run(OpencodeCliAdapter(binary=FAKE_BINARY), tmp_path)
        (call,) = spawns.calls
        _name, agent = _agent(call)
        assert agent['mode'] == 'primary'
        assert agent['permissions'][0] == {'action': '*', 'resource': '*', 'effect': 'deny'}
        assert 'system' not in agent

    async def test_each_call_gets_its_own_agent(self, spawns: Spawns, tmp_path: Path) -> None:
        adapter = OpencodeCliAdapter(binary=FAKE_BINARY)
        await _run(adapter, tmp_path, session_id='a')
        await _run(adapter, tmp_path, session_id='b')
        first, second = spawns.calls
        assert _agent(first)[0] != _agent(second)[0]

    @pytest.mark.parametrize(
        ('tools', 'actions'),
        [
            (('Read', 'Write'), ['read', 'edit']),
            (('WebSearch', 'WebFetch', 'Read', 'Write'), ['websearch', 'webfetch', 'read', 'edit']),
            ((), []),
        ],
    )
    async def test_the_tools_become_allowed_permissions(
        self, spawns: Spawns, tmp_path: Path, tools: tuple[str, ...], actions: list[str]
    ) -> None:
        await _run(OpencodeCliAdapter(binary=FAKE_BINARY), tmp_path, allowed_tools=tools)
        (call,) = spawns.calls
        _name, agent = _agent(call)
        assert _allowed(agent) == actions
        assert all(r['resource'] == '*' for r in agent['permissions'] if r['effect'] == 'allow')

    def test_write_maps_to_the_edit_permission(self) -> None:
        # On opencode 2.2.5 the write tool answers to the `edit` permission: allowing `write`
        # offered no write tool, allowing `edit` offered write and edit.
        assert TOOL_PERMISSIONS['Write'] == ('edit',)

    async def test_an_unmapped_tool_raises_before_anything_spawns(
        self, spawns: Spawns, tmp_path: Path
    ) -> None:
        with pytest.raises(ValueError, match='Bash'):
            await _run(OpencodeCliAdapter(binary=FAKE_BINARY), tmp_path, allowed_tools=('Bash',))
        assert spawns.calls == []

    async def test_add_dirs_allow_those_folders_and_no_others(
        self, spawns: Spawns, tmp_path: Path
    ) -> None:
        first, second = tmp_path / 'synthesis', tmp_path / 'context' / 'docs'
        await _run(OpencodeCliAdapter(binary=FAKE_BINARY), tmp_path, add_dirs=(first, second))
        (call,) = spawns.calls
        _name, agent = _agent(call)
        assert _allowed(agent, 'external_directory') == [
            f'{first.as_posix()}/*',
            f'{second.as_posix()}/*',
        ]
        assert all('\\' not in r for r in _allowed(agent, 'external_directory'))

    async def test_a_system_addition_becomes_the_agents_system_text(
        self, spawns: Spawns, tmp_path: Path
    ) -> None:
        await _run(
            OpencodeCliAdapter(binary=FAKE_BINARY), tmp_path, append_system_prompt='be brief'
        )
        (call,) = spawns.calls
        assert _agent(call)[1]['system'] == 'be brief'


# ── the model ──────────────────────────────────────────────────────────


class TestTheModel:
    async def test_a_provider_model_id_is_used_as_given(
        self, spawns: Spawns, tmp_path: Path, no_model_setting: None
    ) -> None:
        await _run(OpencodeCliAdapter(binary=FAKE_BINARY), tmp_path, model='other/model-x')
        (call,) = spawns.calls
        assert call['cmd'][call['cmd'].index('--model') + 1] == 'other/model-x'

    async def test_an_alias_takes_the_setting(
        self, spawns: Spawns, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(opencode_cli.settings, 'MANTIS_OPENCODE_MODEL', 'stub/from-setting')
        await _run(OpencodeCliAdapter(binary=FAKE_BINARY), tmp_path, model='opus')
        (call,) = spawns.calls
        assert call['cmd'][call['cmd'].index('--model') + 1] == 'stub/from-setting'
        assert 'opus' not in call['cmd']

    async def test_an_alias_with_no_setting_is_a_precondition_failure(
        self, spawns: Spawns, tmp_path: Path, no_model_setting: None
    ) -> None:
        result = await _run(OpencodeCliAdapter(binary=FAKE_BINARY), tmp_path, model='opus')
        assert result.success is False
        assert result.failure_kind is FailureKind.PRECONDITION
        assert result.timed_out is False
        assert result.error is not None
        assert 'MANTIS_OPENCODE_MODEL' in result.error
        assert spawns.calls == []


# ── sessions ───────────────────────────────────────────────────────────


class TestSessions:
    async def test_a_fresh_call_returns_the_asked_id_and_records_opencodes(
        self, spawns: Spawns, tmp_path: Path
    ) -> None:
        result = await _run(OpencodeCliAdapter(binary=FAKE_BINARY), tmp_path, session_id='asked')
        assert result.session_id == 'asked'
        assert result.native_session_id == TEXT_ONLY_SESSION
        (call,) = spawns.calls
        assert '--session' not in call['cmd']

    async def test_a_resume_goes_through_the_map(
        self, spawns: Spawns, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        adapter = OpencodeCliAdapter(binary=FAKE_BINARY)
        monkeypatch.setenv('MANTIS_TEST_REPLAY_STREAM', str(DATA / 'resume-first-turn.jsonl'))
        first = await _run(adapter, tmp_path, session_id='asked')
        monkeypatch.setenv('MANTIS_TEST_REPLAY_STREAM', str(DATA / 'resume-second-turn.jsonl'))
        second = await _run(adapter, tmp_path, session_id=None, resume_session_id='asked')
        assert first.native_session_id is not None
        _, resume = spawns.calls
        at = resume['cmd'].index('--session')
        assert resume['cmd'][at + 1] == first.native_session_id
        assert second.session_id == 'asked'
        assert second.native_session_id == first.native_session_id
        assert second.success is True

    async def test_a_fresh_call_never_resumes_even_with_a_known_id(
        self, spawns: Spawns, tmp_path: Path
    ) -> None:
        adapter = OpencodeCliAdapter(binary=FAKE_BINARY)
        await _run(adapter, tmp_path, session_id='asked')
        await _run(adapter, tmp_path, session_id='asked')
        assert all('--session' not in call['cmd'] for call in spawns.calls)

    async def test_an_unknown_resume_id_fails_loudly_and_spawns_nothing(
        self, spawns: Spawns, tmp_path: Path
    ) -> None:
        result = await _run(
            OpencodeCliAdapter(binary=FAKE_BINARY),
            tmp_path,
            session_id=None,
            resume_session_id='never-started',
        )
        assert result.success is False
        assert result.failure_kind is FailureKind.PRECONDITION
        assert result.timed_out is False
        assert result.error is not None
        assert 'never-started' in result.error
        assert spawns.calls == []

    async def test_the_map_is_per_adapter(self, spawns: Spawns, tmp_path: Path) -> None:
        await _run(OpencodeCliAdapter(binary=FAKE_BINARY), tmp_path, session_id='asked')
        other = await _run(
            OpencodeCliAdapter(binary=FAKE_BINARY),
            tmp_path,
            session_id=None,
            resume_session_id='asked',
        )
        assert other.failure_kind is FailureKind.PRECONDITION
        assert len(spawns.calls) == 1


# ── the result ─────────────────────────────────────────────────────────


class TestTheResult:
    async def test_a_finished_turn_succeeds(self, spawns: Spawns, tmp_path: Path) -> None:
        result = await _run(OpencodeCliAdapter(binary=FAKE_BINARY), tmp_path)
        assert result.success is True
        assert result.exit_code == 0
        assert result.error is None
        assert result.failure_kind is None
        assert result.cost_usd == 0.0
        assert result.prose_output
        assert '"type"' not in result.prose_output
        assert '"type"' in result.raw_output

    async def test_an_error_event_fails_with_its_message(
        self, spawns: Spawns, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        stream = DATA / 'stub-error.jsonl'
        monkeypatch.setenv('MANTIS_TEST_REPLAY_STREAM', str(stream))
        monkeypatch.setenv('MANTIS_TEST_REPLAY_EXIT', '1')
        result = await _run(OpencodeCliAdapter(binary=FAKE_BINARY), tmp_path)
        assert result.success is False
        assert result.exit_code == 1
        error = opencode_cli.parse_opencode_stream(stream.read_text(encoding='utf-8'))
        assert result.error == error.error_message
        assert result.failure_kind is None

    async def test_a_turn_cut_off_fails_even_at_exit_zero(
        self, spawns: Spawns, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv('MANTIS_TEST_REPLAY_STREAM', str(DATA / 'truncated-mid-object.jsonl'))
        result = await _run(OpencodeCliAdapter(binary=FAKE_BINARY), tmp_path)
        assert result.success is False
        assert result.error

    async def test_a_silent_exit_names_its_code(
        self, spawns: Spawns, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv('MANTIS_TEST_REPLAY_STREAM')
        monkeypatch.setenv('MANTIS_TEST_REPLAY_EXIT', '3')
        result = await _run(OpencodeCliAdapter(binary=FAKE_BINARY), tmp_path)
        assert result.success is False
        assert result.error is not None
        assert '3' in result.error

    async def test_a_silent_child_is_killed_as_a_precondition_failure(
        self, spawns: Spawns, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv('MANTIS_TEST_REPLAY_STREAM')
        monkeypatch.setenv('MANTIS_TEST_REPLAY_MUTE', '1')
        result = await _run(
            OpencodeCliAdapter(binary=FAKE_BINARY), tmp_path, session_id='asked', idle_timeout_s=1.5
        )
        assert result.success is False
        assert result.timed_out is True
        assert result.failure_kind is FailureKind.PRECONDITION
        assert result.error is not None
        assert 'watchdog' in result.error
        assert result.session_id == 'asked'

    def test_a_declared_kind_comes_first(self) -> None:
        declared = OpencodeCliResult(
            success=False,
            exit_code=-1,
            duration_s=0.0,
            declared_failure_kind=FailureKind.PRECONDITION,
        )
        assert declared.failure_kind is FailureKind.PRECONDITION

    def test_an_abandoned_child_is_a_precondition_failure(self) -> None:
        left = OpencodeCliResult(success=False, exit_code=-1, duration_s=1.0, abandoned_pid=4242)
        assert left.failure_kind is FailureKind.PRECONDITION

    def test_an_ordinary_failure_declares_nothing(self) -> None:
        assert OpencodeCliResult(success=False, exit_code=1, duration_s=1.0).failure_kind is None

    async def test_the_transcript_is_written(self, spawns: Spawns, tmp_path: Path) -> None:
        await _run(OpencodeCliAdapter(binary=FAKE_BINARY), tmp_path)
        text = (tmp_path / 'tx.log').read_text(encoding='utf-8')
        assert '# Command:' in text
        assert 'step_finish' in text
        assert '# Exit code: 0' in text


class TestDryRun:
    async def test_a_dry_run_writes_the_marker_and_spawns_nothing(
        self, spawns: Spawns, tmp_path: Path
    ) -> None:
        adapter = OpencodeCliAdapter(binary=FAKE_BINARY)
        result = await adapter.run(
            'p', _options(session_id='asked'), tmp_path / 'tx.log', dry_run=True
        )
        assert result.success is True
        assert result.session_id == 'asked'
        assert 'DRY RUN' in (tmp_path / 'tx.log').read_text(encoding='utf-8')
        assert spawns.calls == []

    async def test_a_dry_run_resume_of_a_dry_run_turn_is_not_refused(
        self, spawns: Spawns, tmp_path: Path
    ) -> None:
        # The journal turn resumes the synthesis turn; in a dry run neither spawns, and the
        # dry run must still walk the whole stage.
        adapter = OpencodeCliAdapter(binary=FAKE_BINARY)
        await adapter.run('p', _options(session_id='asked'), tmp_path / 'a.log', dry_run=True)
        second = await adapter.run(
            'p',
            _options(session_id=None, resume_session_id='asked'),
            tmp_path / 'b.log',
            dry_run=True,
        )
        assert second.success is True
        assert second.session_id == 'asked'
        assert spawns.calls == []
