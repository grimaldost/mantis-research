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
The adapter adds this process's environment beneath the constructor's, so the test leaves its own
process only the allow-list's names for the run: the child gets the allow-list and nothing else,
and none of its values names the real user profile. Around the run, the real user's opencode
folders are compared by listing and ``os.stat`` alone (no file in them is opened): nothing there
may change.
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
import subprocess
import sys
import time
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
    from collections.abc import Iterator, Mapping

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

#: The real user's opencode folders under the profile, compared before and after the run by listing
#: and ``os.stat`` alone.
REAL_OPENCODE_FOLDERS = (
    ('.config', 'opencode'),
    ('.local', 'share', 'opencode'),
    ('.local', 'state', 'opencode'),
    ('.cache', 'opencode'),
)
#: How long to wait, after the last stage, for every process of the test's binary to exit.
PROCESS_WAIT_S = 30.0
#: Variables harness_env adds for a shell that runs uv. No stage has a shell, and their values name
#: folders of the real profile (uv's cache and interpreters), so the child does not get them.
UV_FOLDERS = ('UV_PYTHON', 'UV_CACHE_DIR', 'UV_PYTHON_INSTALL_DIR')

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


def _keep_isolation(monkeypatch: pytest.MonkeyPatch, env: Mapping[str, str]) -> None:
    """Leave this process only the names the test home's allow-list sets, for the test's duration.

    The adapter gives its child this process's environment plus the constructor's, so any name the
    allow-list leaves out would still reach opencode: the real profile's folders (``HOMEDRIVE``,
    ``HOMEPATH``), an inherited ``OPENCODE_*`` configuration, a credential, a parent session's
    variables. With every other name gone, the child gets exactly the allow-list.
    """
    for name in list(os.environ):
        if name not in env:
            monkeypatch.delenv(name)


def _names_folder(value: str, folder: Path) -> bool:
    """Whether ``value``, or one of its ``os.pathsep``-separated parts, is ``folder`` or below."""
    root = str(folder).replace('\\', '/').rstrip('/').lower()
    for part in value.split(os.pathsep):
        path = part.replace('\\', '/').rstrip('/').lower()
        if path == root or path.startswith(f'{root}/'):
            return True
    return False


def _stat_tree(folders: list[Path]) -> dict[str, tuple[int, int] | None]:
    """Every entry under ``folders`` (each folder itself included) to its size and modification
    time, by listing and ``os.stat`` alone: no file is opened. ``None`` for an absent folder."""
    found: dict[str, tuple[int, int] | None] = {}
    for root in folders:
        if not root.is_dir():
            found[root.as_posix()] = None
            continue
        paths = [root]
        for folder, dirs, files in os.walk(root):
            paths += [Path(folder) / name for name in (*dirs, *files)]
        for path in paths:
            try:
                st = os.lstat(path)
            except OSError:
                found[path.as_posix()] = None
                continue
            found[path.as_posix()] = (st.st_size, st.st_mtime_ns)
    return found


def _binary_pids(binary: str) -> list[int]:
    """The processes now running ``binary``, read from Win32_Process through Windows PowerShell."""
    shell = Path(os.environ['SYSTEMROOT']) / 'System32' / 'WindowsPowerShell' / 'v1.0'
    query = (
        f'Get-CimInstance Win32_Process -Filter "Name=\'{Path(binary).name}\'" '
        '| Select-Object ProcessId,ExecutablePath | ConvertTo-Json -Compress'
    )
    done = subprocess.run(  # noqa: S603 — a fixed, read-only query
        [str(shell / 'powershell.exe'), '-NoProfile', '-NonInteractive', '-Command', query],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    rows = json.loads(done.stdout or '[]')
    rows = [rows] if isinstance(rows, dict) else rows
    wanted = os.path.normcase(os.path.abspath(binary))
    return [
        int(row['ProcessId'])
        for row in rows
        if row.get('ExecutablePath')
        and os.path.normcase(os.path.abspath(row['ExecutablePath'])) == wanted
    ]


def _wait_for_exit(binary: str) -> tuple[list[int], float]:
    """Poll for processes of ``binary`` until none is left or ``PROCESS_WAIT_S`` has passed; the
    ones left and the seconds waited."""
    start = time.monotonic()
    pids = _binary_pids(binary)
    while pids and time.monotonic() - start < PROCESS_WAIT_S:
        time.sleep(1.0)
        pids = _binary_pids(binary)
    return pids, round(time.monotonic() - start, 1)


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
    # The real profile, read before anything here changes the environment, and its opencode
    # folders as they are before any opencode starts.
    real_profile = Path(os.environ.get('USERPROFILE') or Path.home())
    real_folders = [real_profile.joinpath(*parts) for parts in REAL_OPENCODE_FOLDERS]
    real_before = _stat_tree(real_folders)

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
        roaming, local = home.dir / 'appdata' / 'Roaming', home.dir / 'appdata' / 'Local'
        roaming.mkdir(parents=True)
        local.mkdir(parents=True)
        # toolframe's allow-list environment: every home, configuration, data and temporary
        # folder inside the test home, every proxy at the stub. toolframe keeps APPDATA and
        # LOCALAPPDATA real (its homes share uv's interpreters there); this test moves them, and
        # the profile's HOMEDRIVE and HOMEPATH, into the test home too, with TMPDIR beside TEMP.
        env = homes.harness_env(
            home,
            harness='opencode',
            stub_url=stub.url,
            path=homes.harness_path(shim, powershell=False),
            extra={
                'TMPDIR': str(home.tmp),
                'APPDATA': str(roaming),
                'LOCALAPPDATA': str(local),
                'HOMEDRIVE': home.profile.drive,
                'HOMEPATH': str(home.profile)[len(home.profile.drive) :],
            },
            # harness_env requires TOOLFRAME_PYTHON for UV_PYTHON, which is dropped below.
            environ={
                **os.environ,
                'TOOLFRAME_PYTHON': os.environ.get('TOOLFRAME_PYTHON') or sys.executable,
            },
        )
        for name in UV_FOLDERS:
            env.pop(name, None)
        _keep_isolation(monkeypatch, env)
        adapter = OpencodeCliAdapter(binary, env=env)
        # The child gets the allow-list and nothing else, and no value of it names the real
        # profile. No exception is needed: the binary travels on the command line, not here.
        assert adapter._child_env() == env, 'the child gets more than the allow-list'
        assert homes.environment_problems(env) == []
        # HOMEPATH names a folder without its drive, so the profile is looked for both ways.
        marks = (real_profile, Path(str(real_profile)[len(real_profile.drive) :]))
        named = {k: v for k, v in env.items() if any(_names_folder(v, m) for m in marks)}
        assert named == {}, f'the child environment names the real profile: {named}'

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
        # The adapter waited for each child; anything the children left running gets
        # PROCESS_WAIT_S to exit before the real folders are read again.
        left, waited = _wait_for_exit(binary)
        real_after = _stat_tree(real_folders)
        changed = sorted(
            name
            for name in real_before.keys() | real_after.keys()
            if real_before.get(name) != real_after.get(name)
        )
        databases = [(f / 'opencode.db').as_posix() for f in real_folders]
        databases = [f'{db}{suffix}' for db in databases for suffix in ('', '-wal', '-shm')]
        record = {
            'real_folders': [f.as_posix() for f in real_folders],
            'entries_before': len(real_before),
            'entries_after': len(real_after),
            'changed': {name: [real_before.get(name), real_after.get(name)] for name in changed},
            'databases': {
                db: [real_before.get(db), real_after.get(db)]
                for db in databases
                if db in real_before or db in real_after
            },
            'binary_processes_left': left,
            'waited_s': waited,
        }
        (tmp_path / 'real-opencode-folders.json').write_text(
            json.dumps(record, indent=2) + '\n', encoding='utf-8'
        )

    # Nothing in the real user's opencode folders changed: no entry appeared, went or changed its
    # size or modification time.
    assert changed == [], f'the real opencode folders changed: {record["changed"]}'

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

    # opencode kept its data in the test home, and the child's environment stayed the allow-list.
    assert home.opencode_db.is_file()
    assert adapter._child_env() == env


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
