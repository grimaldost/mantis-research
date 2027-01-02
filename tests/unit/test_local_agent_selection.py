"""Which local agent the synthesis family drives, and what stays on the Claude CLI.

The synthesis family (synthesis with its sidecar and journal turns, journal passes, falsification,
evaluation) runs through the local agent the ``MANTIS_LOCAL_AGENT`` setting names: the Claude CLI
by default, opencode when it says so. The ``claude`` research stage and the ``claude-prior``
baseline stay on the Claude CLI whatever it says, since each is named for its substrate.

The first class pins the default before anything else is said: with the setting unset, every
Claude-backed stage is built with the Claude adapter and builds the same command line as before
the setting existed.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from pydantic import ValidationError

from mantis_research.core.cli_stream import ClaudeOutputFormat
from mantis_research.core.errors import RefusedError
from mantis_research.core.settings import Settings
from mantis_research.interface import research_service
from mantis_research.interface.adapters import opencode_cli
from mantis_research.interface.adapters.claude_cli import (
    ClaudeCliAdapter,
    ClaudeCliOptions,
    ClaudeCliResult,
)
from mantis_research.interface.adapters.gemini_cli import GeminiCliAdapter
from mantis_research.interface.adapters.local_agent import AgentTurnResult, LocalAgentAdapter
from mantis_research.interface.adapters.opencode_cli import OpencodeCliAdapter, OpencodeCliResult
from mantis_research.interface.adapters.openrouter_http import OpenRouterHttpAdapter
from mantis_research.interface.cli import dispatch as dispatch_mod

# Bound at import, before the suite's autouse fixture replaces the module attribute with a no-op
# for every test that is not about the precondition.
from mantis_research.interface.research_service import (
    LocalSeatUnavailableError,
    require_local_claude_seat,
)

if TYPE_CHECKING:
    from pathlib import Path

#: Every stage whose adapter is the Claude CLI at the default setting.
CLAUDE_BACKED = (
    'claude',
    'synthesis',
    'journal-passes',
    'falsification',
    'evaluation',
    'claude-prior',
)
#: The stages the setting moves.
FAMILY = ('synthesis', 'journal-passes', 'falsification', 'evaluation')


@pytest.fixture(autouse=True)
def _fake_opencode_binary(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every opencode adapter built here names a binary of the test's own, never one on PATH."""
    monkeypatch.setattr(opencode_cli.settings, 'MANTIS_OPENCODE_BINARY', '/fake/opencode')


@pytest.fixture
def default_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """The dispatch module's settings as an unset environment builds them."""
    monkeypatch.delenv('MANTIS_LOCAL_AGENT', raising=False)
    monkeypatch.setattr(dispatch_mod, 'settings', Settings(_env_file=None))


def _build(name: str) -> object:
    return dispatch_mod.STAGE_REGISTRY[name].stage_factory()


def _options(tmp_path: Path) -> ClaudeCliOptions:
    """Options that exercise every branch of the Claude command line."""
    return ClaudeCliOptions(
        model='claude-opus-4-7',
        effort='high',
        add_dirs=(tmp_path / 'synthesis', tmp_path / 'journals'),
        allowed_tools=('Read', 'Write'),
        append_system_prompt='an addition',
        session_id='sess-1',
        name='synthesis-topic-1',
        output_format=ClaudeOutputFormat.STREAM_JSON,
        extra_args=('--extra', 'value'),
    )


def _claude_line(binary: str, tmp_path: Path) -> list[str]:
    """The Claude command line for :func:`_options`, as the adapter has always built it."""
    return [
        binary,
        '-p',
        '--session-id',
        'sess-1',
        '--name',
        'synthesis-topic-1',
        '--model',
        'claude-opus-4-7',
        '--effort',
        'high',
        '--output-format',
        'stream-json',
        '--verbose',
        '--add-dir',
        str(tmp_path / 'synthesis'),
        '--add-dir',
        str(tmp_path / 'journals'),
        '--allowedTools',
        'Read,Write',
        '--append-system-prompt',
        'an addition',
        '--extra',
        'value',
        '--',
        'the prompt',
    ]


@pytest.mark.usefixtures('default_settings')
class TestTheClaudePathIsUnchanged:
    @pytest.mark.parametrize('name', CLAUDE_BACKED)
    def test_every_claude_backed_stage_is_built_with_the_claude_adapter(self, name: str) -> None:
        stage = _build(name)
        assert type(stage._adapter) is ClaudeCliAdapter  # type: ignore[attr-defined]

    def test_the_other_research_stages_keep_their_adapters(self) -> None:
        assert type(_build('gemini')._adapter) is GeminiCliAdapter  # type: ignore[attr-defined]
        assert type(_build('openrouter')._adapter) is OpenRouterHttpAdapter  # type: ignore[attr-defined]

    @pytest.mark.parametrize('name', CLAUDE_BACKED)
    def test_each_stage_builds_the_same_claude_command_line(
        self, name: str, tmp_path: Path
    ) -> None:
        adapter = _build(name)._adapter  # type: ignore[attr-defined]
        cmd = adapter._build_cmd('the prompt', _options(tmp_path), 'sess-1')
        assert cmd == _claude_line(adapter.binary, tmp_path)

    @pytest.mark.parametrize('name', CLAUDE_BACKED)
    def test_a_resume_builds_the_same_claude_command_line(self, name: str, tmp_path: Path) -> None:
        adapter = _build(name)._adapter  # type: ignore[attr-defined]
        options = ClaudeCliOptions(model='claude-opus-4-7', resume_session_id='sess-1')
        cmd = adapter._build_cmd('the prompt', options, 'unused')
        assert cmd == [
            adapter.binary,
            '-p',
            '--resume',
            'sess-1',
            '--model',
            'claude-opus-4-7',
            '--effort',
            'max',
            '--output-format',
            'stream-json',
            '--verbose',
            '--allowedTools',
            'WebSearch,WebFetch,Write,Read',
            '--',
            'the prompt',
        ]


class TestTheSettings:
    def test_all_three_are_optional_with_the_claude_cli_as_the_default(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for name in ('MANTIS_LOCAL_AGENT', 'MANTIS_OPENCODE_BINARY', 'MANTIS_OPENCODE_MODEL'):
            monkeypatch.delenv(name, raising=False)
        built = Settings(_env_file=None)
        assert built.MANTIS_LOCAL_AGENT == 'claude'
        assert built.MANTIS_OPENCODE_BINARY is None
        assert built.MANTIS_OPENCODE_MODEL is None

    def test_they_are_read_from_the_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv('MANTIS_LOCAL_AGENT', 'opencode')
        monkeypatch.setenv('MANTIS_OPENCODE_BINARY', '/opt/opencode/bin/opencode')
        monkeypatch.setenv('MANTIS_OPENCODE_MODEL', 'provider/model')
        built = Settings(_env_file=None)
        assert built.MANTIS_LOCAL_AGENT == 'opencode'
        assert built.MANTIS_OPENCODE_BINARY == '/opt/opencode/bin/opencode'
        assert built.MANTIS_OPENCODE_MODEL == 'provider/model'

    def test_an_unknown_agent_is_refused_at_load(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv('MANTIS_LOCAL_AGENT', 'codex')
        with pytest.raises(ValidationError):
            Settings(_env_file=None)


class TestTheSeam:
    """Both local agents fill one Protocol, and so do their results."""

    def test_both_adapters_are_local_agents(self) -> None:
        assert isinstance(ClaudeCliAdapter(binary='/fake/claude'), LocalAgentAdapter)
        assert isinstance(OpencodeCliAdapter(binary='/fake/opencode'), LocalAgentAdapter)

    def test_both_results_are_turn_results(self) -> None:
        claude = ClaudeCliResult(success=True, exit_code=0, duration_s=1.0)
        opencode = OpencodeCliResult(success=True, exit_code=0, duration_s=1.0)
        assert isinstance(claude, AgentTurnResult)
        assert isinstance(opencode, AgentTurnResult)

    def test_the_names_differ(self) -> None:
        assert ClaudeCliAdapter.name == 'claude_cli'
        assert OpencodeCliAdapter.name == 'opencode_cli'


@pytest.fixture
def opencode_selected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dispatch_mod.settings, 'MANTIS_LOCAL_AGENT', 'opencode')


@pytest.mark.usefixtures('opencode_selected')
class TestOpencodeSelected:
    @pytest.mark.parametrize('name', FAMILY)
    def test_the_family_runs_through_opencode(self, name: str) -> None:
        assert type(_build(name)._adapter) is OpencodeCliAdapter  # type: ignore[attr-defined]

    @pytest.mark.parametrize('name', ['claude', 'claude-prior'])
    def test_the_claude_named_stages_stay_on_the_claude_cli(self, name: str) -> None:
        assert type(_build(name)._adapter) is ClaudeCliAdapter  # type: ignore[attr-defined]

    def test_the_other_research_stages_keep_their_adapters(self) -> None:
        assert type(_build('gemini')._adapter) is GeminiCliAdapter  # type: ignore[attr-defined]
        assert type(_build('openrouter')._adapter) is OpenRouterHttpAdapter  # type: ignore[attr-defined]


def test_the_setting_is_read_when_the_stage_is_built(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dispatch_mod.settings, 'MANTIS_LOCAL_AGENT', 'claude')
    assert type(_build('synthesis')._adapter) is ClaudeCliAdapter  # type: ignore[attr-defined]
    monkeypatch.setattr(dispatch_mod.settings, 'MANTIS_LOCAL_AGENT', 'opencode')
    assert type(_build('synthesis')._adapter) is OpencodeCliAdapter  # type: ignore[attr-defined]


class _Probe:
    """A Protocol-typed stand-in for an adapter's preflight."""

    def __init__(self, failure: str | None = None) -> None:
        self.failure = failure
        self.calls = 0

    def preflight(self) -> None:
        self.calls += 1
        if self.failure is not None:
            raise RefusedError(self.failure)


class TestThePreconditionFollowsTheSelection:
    @pytest.fixture(autouse=True)
    def _opencode(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(research_service.settings, 'MANTIS_LOCAL_AGENT', 'opencode')

    def test_the_family_probes_the_local_agent_not_the_claude_seat(self) -> None:
        seat, agent = _Probe(), _Probe()
        require_local_claude_seat(
            stages=['openrouter', 'synthesis', 'falsification'], probe=seat, agent_probe=agent
        )
        assert agent.calls == 1
        assert seat.calls == 0

    def test_claude_prior_still_probes_the_claude_seat(self) -> None:
        seat, agent = _Probe(), _Probe()
        require_local_claude_seat(
            stages=['openrouter', 'synthesis', 'falsification', 'claude-prior', 'evaluation'],
            probe=seat,
            agent_probe=agent,
        )
        assert agent.calls == 1
        assert seat.calls == 1

    def test_an_unusable_agent_names_opencode_and_its_setting(self) -> None:
        agent = _Probe(failure='opencode CLI not found')
        with pytest.raises(LocalSeatUnavailableError) as caught:
            require_local_claude_seat(
                stages=['openrouter', 'synthesis'], probe=_Probe(), agent_probe=agent
            )
        message = str(caught.value)
        assert 'opencode' in message
        assert 'synthesis' in message
        assert 'MANTIS_OPENCODE_BINARY' in message
        assert 'opencode CLI not found' in message
        assert isinstance(caught.value.__cause__, RuntimeError)

    def test_an_unusable_seat_names_the_stages_that_still_need_it(self) -> None:
        seat = _Probe(failure='claude auth status failed')
        with pytest.raises(LocalSeatUnavailableError) as caught:
            require_local_claude_seat(
                stages=['openrouter', 'synthesis', 'claude-prior', 'evaluation'],
                probe=seat,
                agent_probe=_Probe(),
            )
        message = str(caught.value)
        assert 'seat for claude-prior, and' in message
        # The family is on opencode here, so the refusal must not say the family needs the seat.
        assert 'synthesis family' not in message
        assert 'claude auth status failed' in message

    def test_a_tier_with_no_family_stage_does_not_probe_the_agent(self) -> None:
        agent = _Probe()
        require_local_claude_seat(stages=['openrouter'], agent_probe=agent)
        assert agent.calls == 0

    def test_the_default_agent_probe_is_the_opencode_adapter(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        probed: list[str] = []
        monkeypatch.setattr(
            OpencodeCliAdapter, 'preflight', lambda self: probed.append(type(self).__name__)
        )
        require_local_claude_seat(stages=['synthesis'])
        assert probed == ['OpencodeCliAdapter']


def test_at_the_default_the_refusal_reads_as_it_always_has(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(research_service.settings, 'MANTIS_LOCAL_AGENT', 'claude')
    with pytest.raises(LocalSeatUnavailableError) as caught:
        require_local_claude_seat(
            stages=['openrouter', 'synthesis', 'falsification'], probe=_Probe(failure='expired')
        )
    assert str(caught.value) == (
        'this run needs the local claude CLI seat for synthesis, falsification, '
        'and that seat is not usable: expired. '
        "The synthesis family drives the machine's authenticated `claude` "
        'CLI (ADR-0009), so the run is refused before it spends anything on '
        'research it could not synthesise. Fix the seat (`claude auth login`, '
        'no --console) and re-run, or pass dry_run to exercise the '
        'orchestration offline.'
    )


def test_at_the_default_the_agent_probe_is_never_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(research_service.settings, 'MANTIS_LOCAL_AGENT', 'claude')
    seat, agent = _Probe(), _Probe()
    require_local_claude_seat(stages=['openrouter', 'synthesis'], probe=seat, agent_probe=agent)
    assert seat.calls == 1
    assert agent.calls == 0
