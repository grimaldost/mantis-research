"""The synthesis family end to end on opencode, against toolframe's stub model (ADR-0013).

A live test: it starts the opencode binary ``MANTIS_TEST_OPENCODE_BINARY`` names (opencode 2.2.5,
the version the adapter's map was measured on) and toolframe's local stub model, imported at run
time from ``MANTIS_TEST_TOOLFRAME_ROOT`` (the stub loads harness-kit's payload builders from
``TOOLFRAME_CRAFT_COLLECTION``). Without all three variables the module skips with its reason,
which is what hosted CI does. No real model is called and nothing leaves the machine: the stub is
the test home's only provider and every proxy points at it, so a request addressed anywhere else
is refused by the stub and logged.

The test home is built the way toolframe builds its own: home, configuration, data, state, cache
and temporary folders of its own, the stub as opencode's one provider, an allow-list environment.
One ``OpencodeCliAdapter`` gets that environment through its constructor and drives every stage.
The stub picks a conversation by the ``[toolframe-conv:NAME]`` token in a request's first user
message and the step by the number of assistant turns the request already holds, so each stage's
prompt template carries a token and each script writes the file at the absolute path the stage's
prompt names. The journal turn carries no token of its own: it reaches the synthesis
conversation's journal steps only by resuming turn 1's opencode session.

Everything stays under pytest's temporary folder and is left in place after the run, the stub's
request log included (``home/stub.jsonl``), so a gate can read it afterwards.
"""

from __future__ import annotations

import importlib
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest

from mantis_research.core import prompts as default_prompts
from mantis_research.core import settings as settings_mod
from mantis_research.core.config import load_batch_config
from mantis_research.core.paths import RunDirs, topic_stem
from mantis_research.core.sidecar import ResearchSidecar, SidecarOutcome
from mantis_research.core.stage import RunContext
from mantis_research.core.state import (
    EvaluationState,
    FalsificationState,
    JournalPassesState,
    SynthesisState,
)
from mantis_research.interface.adapters import opencode_cli
from mantis_research.interface.adapters.claude_cli import ClaudeCliAdapter
from mantis_research.interface.adapters.opencode_cli import OpencodeCliAdapter
from mantis_research.interface.cli import dispatch as dispatch_mod
from mantis_research.interface.stages.evaluation import EvaluationStage
from mantis_research.interface.stages.falsification import FalsificationStage
from mantis_research.interface.stages.journal_passes import JournalPassesStage
from mantis_research.interface.stages.synthesis import SynthesisStage

if TYPE_CHECKING:
    from collections.abc import Iterator

#: What the live test needs; any one missing skips the module.
LIVE_VARIABLES = (
    'MANTIS_TEST_OPENCODE_BINARY',
    'MANTIS_TEST_TOOLFRAME_ROOT',
    'TOOLFRAME_CRAFT_COLLECTION',
)
_MISSING = [name for name in LIVE_VARIABLES if not os.environ.get(name)]

pytestmark = pytest.mark.skipif(
    bool(_MISSING),
    reason=(
        f'live opencode test: set {", ".join(LIVE_VARIABLES)} to run it '
        f'(unset: {", ".join(_MISSING)})'
    ),
)

#: The four stages the setting moves onto the local agent.
FAMILY = ('synthesis', 'journal-passes', 'falsification', 'evaluation')

#: The tools opencode 2.2.5 may offer for each stage tool: Write is allowed through the ``edit``
#: permission, which offers ``write``, ``edit`` and ``opencode_worktree_remove`` (``patch`` in
#: their place for a gpt-like model id). ``skill`` stays offered under the per-call agent's deny.
OFFERABLE = {
    'Read': frozenset({'read'}),
    'Write': frozenset({'write', 'edit', 'opencode_worktree_remove', 'patch'}),
    'WebSearch': frozenset({'websearch'}),
    'WebFetch': frozenset({'webfetch'}),
}
ALWAYS_OFFERED = frozenset({'skill'})

BATCH = 'opencode-e2e'
TOPIC_ID = '1'
SLUG = 'stub-topic'
TITLE = 'Does the synthesis family run on opencode?'

PRIMARY_BRIEF = '# Primary brief\n\nPRIMARY-BRIEF-MARKER\n\nSource: https://example.org/primary\n'
SECONDARY_BRIEF = '# Secondary brief\n\nSource: https://example.org/secondary\n'
BASELINE = '# Baseline\n\nWritten from general knowledge, with no sources.\n'
OUTSIDE_TEXT = 'OUTSIDE-MARKER: a folder no stage grants\n'

SYNTHESIS_TEXT = '# Synthesis\n\nWritten by the stub model through opencode.\n'
JOURNAL_TEXT = '# Journal\n\nWritten on the resumed synthesis session.\n'
AUGMENTED_TEXT = '# Augmented journal\n\nDepth passes.\n'
FALSIFICATION_TEXT = '# Falsification\n\nCounter-evidence.\n'
EVALUATION_JSON = json.dumps({'verdict': 'PASS', 'quality_score_Q_with_penalty': 0.72})
SIDECAR_JSON = json.dumps(
    {
        'sidecar_version': 1,
        'claims': [{'id': 'c1', 'text': 'a claim', 'support': 'direct'}],
        'divergences': [],
        'verification_queue': [],
        'agreements_worth_verifying': [],
        'coverage_notes': [],
    }
)


# ── toolframe's stub and test homes ───────────────────────────────


@pytest.fixture
def toolframe(monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    """toolframe's ``probes`` modules, imported from the given root, writing no bytecode there."""
    root = Path(os.environ['MANTIS_TEST_TOOLFRAME_ROOT'])
    monkeypatch.setattr(sys, 'dont_write_bytecode', True)
    monkeypatch.syspath_prepend(str(root))
    before = set(sys.modules)
    yield SimpleNamespace(
        homes=importlib.import_module('probes.homes'),
        shims=importlib.import_module('probes.shims'),
        stub_model=importlib.import_module('probes.stub_model'),
    )
    for name in set(sys.modules) - before:
        if name.split('.')[0] in {'probes', 'toolframe', 'toolframe_kit_stubmodel'}:
            del sys.modules[name]


def _keep_isolation(monkeypatch: pytest.MonkeyPatch, homes: Any) -> None:
    """Drop from this process what would undo the test home's isolation in the child.

    The adapter gives its child this process's environment plus the constructor's, so a name the
    test home's allow-list leaves out still reaches opencode: an inherited ``OPENCODE_*``
    configuration, or a credential. Both are removed for the test's duration.
    """
    for name, value in list(os.environ.items()):
        if name.upper().startswith('OPENCODE_') or homes.environment_problems({name: value}):
            monkeypatch.delenv(name)


# ── reading the stub's log ────────────────────────────────────────


def _requests(stub_model: Any, log: list[dict], conversation: str) -> list[dict]:
    """The model requests of ``conversation`` that offered tools, in step order."""
    found = [
        entry
        for entry in stub_model.model_requests(log)
        if entry.get('conversation') == conversation and entry['body'].get('tools')
    ]
    return sorted(found, key=lambda entry: (entry['step_index'], entry['n']))


def _offered(body: dict) -> set[str]:
    return {str((t.get('function') or t).get('name')) for t in body.get('tools') or []}


def _users(stub_model: Any, body: dict) -> list[str]:
    return [
        '\n'.join(stub_model._texts(message.get('content')))
        for message in body.get('messages') or []
        if isinstance(message, dict) and message.get('role') == 'user'
    ]


def _assert_offered(requests: list[dict], allowed: tuple[str, ...], what: str) -> None:
    """Every request of a stage offered a subset of its mapped tools plus ``skill``, with read and
    write among them."""
    assert requests, f'{what}: no model request offered tools'
    offerable = ALWAYS_OFFERED.union(*(OFFERABLE[tool] for tool in allowed))
    for entry in requests:
        offered = _offered(entry['body'])
        assert offered <= offerable, f'{what}: offered {sorted(offered - offerable)} beyond the map'
        assert {'read', 'write'} <= offered, f'{what}: read or write not offered: {sorted(offered)}'


def _session_of(transcript: Path) -> tuple[str, set[str]]:
    """A transcript's command line and the opencode session ids its events carry."""
    lines = transcript.read_text(encoding='utf-8').splitlines()
    sessions: set[str] = set()
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and isinstance(event.get('sessionID'), str):
            sessions.add(event['sessionID'])
    return lines[0], sessions


# ── the run ───────────────────────────────────────────────────────


def _token(stub_model: Any, conversation: str, template: str) -> str:
    return f'{stub_model.token(conversation)}\n{template}'


async def test_the_family_runs_end_to_end_on_opencode(
    allow_child_spawn: None,
    toolframe: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    homes, shims, stub_model = toolframe.homes, toolframe.shims, toolframe.stub_model
    binary = os.environ['MANTIS_TEST_OPENCODE_BINARY']

    # Runtime data under the test's folder; the Claude alias the stages resolve to is replaced by
    # the stub's model through the setting, as on a machine whose batch configs name Claude.
    monkeypatch.setattr(settings_mod.settings, 'MANTIS_HOME', str(tmp_path / 'mantis'))
    monkeypatch.setattr(settings_mod.settings, 'MANTIS_OPENCODE_MODEL', homes.OPENCODE_MODEL)
    monkeypatch.setattr(
        default_prompts,
        'SYNTHESIS_SIDECAR',
        _token(stub_model, 'sidecar', default_prompts.SYNTHESIS_SIDECAR),
    )

    dirs = RunDirs('batch', BATCH)
    stem = topic_stem(TOPIC_ID, SLUG)
    primary = dirs.output('claude') / f'{stem}.md'
    secondary = dirs.output('gemini') / f'{stem}.md'
    baseline = dirs.output('claude-prior') / f'{stem}.md'
    for path, text in (
        (primary, PRIMARY_BRIEF),
        (secondary, SECONDARY_BRIEF),
        (baseline, BASELINE),
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
    synthesis = dirs.output('synthesis') / f'{stem}.md'
    draft = dirs.output('synthesis') / f'{stem}.sidecar.draft.json'
    sidecar = dirs.output('synthesis') / f'{stem}.sidecar.json'
    journal = dirs.output('journals') / f'{stem}-journal.md'
    augmented = dirs.output('journals') / f'{stem}-journal-augmented.md'
    falsification = dirs.output('falsification') / f'{stem}.md'
    evaluation = dirs.output('evaluation') / f'{stem}-eval.json'
    # A folder no stage's add_dirs names, beside the child's working folder.
    outside = tmp_path / 'outside'
    outside.mkdir()
    (outside / 'present.txt').write_text(OUTSIDE_TEXT, encoding='utf-8')
    not_granted = outside / 'not-granted.txt'

    def write(path: Path, content: str) -> dict:
        return {'tool': 'write', 'args': {'path': path.as_posix(), 'content': content}}

    def read(path: Path) -> dict:
        return {'tool': 'read', 'args': {'path': path.as_posix()}}

    script = {
        # Turn 1 reads the primary brief and writes the synthesis; the journal turn, resumed on the
        # same session, finds three assistant turns already held and takes the steps after them.
        'synthesis': [
            read(primary),
            write(synthesis, SYNTHESIS_TEXT),
            {'text': 'synthesis written'},
            write(journal, JOURNAL_TEXT),
            {'text': 'journal written'},
        ],
        'sidecar': [write(draft, SIDECAR_JSON), {'text': 'sidecar written'}],
        'journal-passes': [write(augmented, AUGMENTED_TEXT), {'text': 'augmentation written'}],
        'falsification': [
            write(not_granted, OUTSIDE_TEXT),
            read(outside / 'present.txt'),
            write(falsification, FALSIFICATION_TEXT),
            {'text': 'falsification written'},
        ],
        'evaluation': [write(evaluation, EVALUATION_JSON), {'text': 'evaluation written'}],
    }

    home = homes.TestHome(tmp_path / 'home').create()
    log_path = home.dir / 'stub.jsonl'
    stub = stub_model.StubServer(log_path, script).start()
    try:
        homes.write_opencode_config(home, stub.url)
        shim = shims.install(home.dir / 'shim')
        # toolframe's allow-list environment: every home, configuration, data and temporary
        # folder inside the test home, every proxy at the stub. TMPDIR is added, since the child
        # also inherits this process's own.
        env = homes.harness_env(
            home,
            harness='opencode',
            stub_url=stub.url,
            path=homes.harness_path(shim, powershell=False),
            extra={'TMPDIR': str(home.tmp)},
            environ={
                **os.environ,
                'TOOLFRAME_PYTHON': os.environ.get('TOOLFRAME_PYTHON') or sys.executable,
            },
        )
        _keep_isolation(monkeypatch, homes)
        adapter = OpencodeCliAdapter(binary, env=env)
        child_env = adapter._child_env()
        assert homes.environment_problems(child_env) == []
        assert {k: child_env[k] for k in env} == env, 'the test home does not reach the child'

        cfg = load_batch_config(
            {
                'schema_version': 2,
                'batch_name': BATCH,
                'runner': {'layout': 'batch', 'child_idle_timeout_minutes': 2},
                'models': {'claude': {'effort': 'max'}},
                'topics': [
                    {
                        'id': TOPIC_ID,
                        'slug': SLUG,
                        'title': TITLE,
                        'high_stakes': True,
                        'stages': {
                            'claude': {'prompt': ''},
                            'synthesis': {
                                'prompt': _token(stub_model, 'synthesis', default_prompts.SYNTHESIS)
                            },
                            'journal_passes': {
                                'prompt': _token(
                                    stub_model,
                                    'journal-passes',
                                    default_prompts.JOURNAL_AUGMENTATION,
                                )
                            },
                            'falsification': {
                                'prompt': _token(
                                    stub_model, 'falsification', default_prompts.FALSIFICATION
                                )
                            },
                            'evaluation': {
                                'prompt': _token(
                                    stub_model, 'evaluation', default_prompts.EVALUATION
                                )
                            },
                        },
                    }
                ],
            }
        )
        topic = cfg.topics[0]
        ctx = RunContext(
            batch=cfg,
            state_dir=tmp_path / 'state',
            output_dir=tmp_path / 'out',
            transcript_dir=tmp_path / 'tx',
        )
        stages = {
            'synthesis': (SynthesisStage(adapter), SynthesisState(id=TOPIC_ID, slug=SLUG)),
            'journal-passes': (
                JournalPassesStage(adapter),
                JournalPassesState(id=TOPIC_ID, slug=SLUG),
            ),
            'falsification': (
                FalsificationStage(adapter),
                FalsificationState(id=TOPIC_ID, slug=SLUG),
            ),
            'evaluation': (EvaluationStage(adapter), EvaluationState(id=TOPIC_ID, slug=SLUG)),
        }

        # The preflight runs opencode's --version in the test home's environment.
        await stages['synthesis'][0].preflight()
        results = {}
        for name in FAMILY:
            stage, state = stages[name]
            assert stage.is_enabled(topic, cfg), name
            ready, why = stage.upstream_ready(TOPIC_ID, SLUG, ctx)
            assert ready, f'{name} not ready: {why}'
            results[name] = await stage.run_attempt(topic, state, ctx)
            assert results[name].success, f'{name} failed: {results[name].error}'
    finally:
        stub.stop()
        stub_model.ensure_log(log_path)

    # Each stage's file is the one its script wrote, and the stage reported success.
    for path, text in (
        (synthesis, SYNTHESIS_TEXT),
        (journal, JOURNAL_TEXT),
        (augmented, AUGMENTED_TEXT),
        (falsification, FALSIFICATION_TEXT),
        (evaluation, EVALUATION_JSON),
    ):
        assert path.read_text(encoding='utf-8') == text, path.name
    synthesis_state = stages['synthesis'][1]
    assert synthesis_state.journal_bytes == len(JOURNAL_TEXT)
    assert stages['journal-passes'][1].augmentation_bytes == len(AUGMENTED_TEXT)
    assert stages['falsification'][1].falsification_bytes == len(FALSIFICATION_TEXT)
    assert stages['evaluation'][1].verdict == 'PASS'

    # The sidecar validated and was published: the runner merged its own fields into the model's
    # draft and renamed the result onto the published path.
    assert synthesis_state.sidecar_status is SidecarOutcome.OK, synthesis_state.sidecar_error
    assert not draft.exists()
    published = ResearchSidecar.from_model_json(sidecar.read_text(encoding='utf-8'))
    assert published.claims[0].id == 'c1'
    assert (published.topic_id, published.question) == (TOPIC_ID, TITLE)
    assert [source.label for source in published.sources] == ['claude', 'gemini']

    log = stub_model.read_log(log_path)

    # No request left the stub, and none carried a credential but the test home's fake one.
    assert log, 'the stub logged no request'
    assert stub_model.foreign_requests(log) == []
    for entry in log:
        assert all(a == 'none' or a.endswith(':fake') for a in entry.get('auth', [])), entry
    unscripted = [e for e in stub_model.model_requests(log) if e.get('decision') == 'unscripted']
    assert unscripted == [], 'a model request named no scripted conversation'

    # Every scripted step was asked for, and each stage's prompt named the file its script wrote.
    for conversation, steps in script.items():
        served = {e['step_index'] for e in _requests(stub_model, log, conversation)}
        assert served == set(range(len(steps))), f'{conversation}: steps served {sorted(served)}'
    targets = {
        'synthesis': synthesis,
        'sidecar': draft,
        'journal-passes': augmented,
        'falsification': falsification,
        'evaluation': evaluation,
    }
    for conversation, target in targets.items():
        first = _requests(stub_model, log, conversation)[0]['body']
        assert target.as_posix() in _users(stub_model, first)[0], conversation

    # The journal turn resumed turn 1's session: its first request carried turn 1's prompt, its
    # three assistant turns and the result of its write, and then the journal prompt.
    synthesis_requests = _requests(stub_model, log, 'synthesis')
    turn_1 = [e for e in synthesis_requests if e['step_index'] < 3]
    journal_turn = [e for e in synthesis_requests if e['step_index'] >= 3]
    resumed = journal_turn[0]['body']
    assert stub_model.assistant_turns(resumed) == 3
    users = _users(stub_model, resumed)
    assert synthesis.as_posix() in users[0]
    assert journal.as_posix() in users[-1]
    wire = journal_turn[0]['wire']
    written = stub_model.tool_result([journal_turn[0]], stub_model.call_id(wire, 'synthesis', 1))
    assert written is not None, 'the journal turn did not carry the result of turn 1 write'
    transcripts = dirs.transcripts()
    [turn_1_tx] = transcripts.glob(f'{stem}-*-synth-turn1.log')
    [turn_2_tx] = transcripts.glob(f'{stem}-*-synth-turn2.log')
    command_1, sessions_1 = _session_of(turn_1_tx)
    command_2, sessions_2 = _session_of(turn_2_tx)
    assert len(sessions_1) == 1
    assert sessions_2 == sessions_1
    assert '--session' not in command_1
    assert f'--session {next(iter(sessions_1))}' in command_2

    # The tools offered per stage: a subset of the map for the stage's allowed tools, plus skill.
    read_write = ('Read', 'Write')
    _assert_offered(turn_1, read_write, 'synthesis turn 1')
    _assert_offered(_requests(stub_model, log, 'sidecar'), read_write, 'sidecar')
    _assert_offered(journal_turn, read_write, 'journal turn')
    _assert_offered(_requests(stub_model, log, 'journal-passes'), read_write, 'journal passes')
    _assert_offered(
        _requests(stub_model, log, 'falsification'),
        ('WebSearch', 'WebFetch', 'Read', 'Write'),
        'falsification',
    )
    _assert_offered(_requests(stub_model, log, 'evaluation'), read_write, 'evaluation')

    # The folders: a stage reads the folders its add_dirs name, and a folder none names is refused.
    read_brief = stub_model.tool_result(log, stub_model.call_id(wire, 'synthesis', 0))
    assert read_brief is not None
    assert 'PRIMARY-BRIEF-MARKER' in read_brief[0]
    for step in (0, 1):
        refused = stub_model.tool_result(log, stub_model.call_id(wire, 'falsification', step))
        assert refused is not None
        assert 'permission.rejected' in refused[0], refused[0]
        assert 'external_directory' in refused[0], refused[0]
        assert 'OUTSIDE-MARKER' not in refused[0]
    assert not not_granted.exists()

    # opencode kept its data in the test home.
    assert home.opencode_db.is_file()


def test_the_setting_selects_the_adapter_the_family_ran_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    binary = os.environ['MANTIS_TEST_OPENCODE_BINARY']
    monkeypatch.setenv('MANTIS_LOCAL_AGENT', 'opencode')
    monkeypatch.setenv('MANTIS_OPENCODE_BINARY', binary)
    monkeypatch.setattr(dispatch_mod, 'settings', settings_mod.Settings(_env_file=None))
    monkeypatch.setattr(opencode_cli.settings, 'MANTIS_OPENCODE_BINARY', binary)

    for name in FAMILY:
        stage = dispatch_mod.STAGE_REGISTRY[name].stage_factory()
        assert type(stage._adapter) is OpencodeCliAdapter, name
        assert stage._adapter.binary == binary, name
    for name in ('claude', 'claude-prior'):
        stage = dispatch_mod.STAGE_REGISTRY[name].stage_factory()
        assert type(stage._adapter) is ClaudeCliAdapter, name
