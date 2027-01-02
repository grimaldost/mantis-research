"""A server opened as a plugin keeps its data out of the plugin's folder.

A plugin can run from any folder: Claude Code's cache, a clone, a plain copy. A
launcher may watch that folder and end the session at the first file that
changes in it, and a run written there ends with the folder. The folder does not
say which case this is, since a copy used as a plugin can be a clone with its
``.git``. Who opened the server knows, so the manifest says it, with
``--plugin``: the data then goes to ``~/.mantis`` wherever the code sits.
``MANTIS_HOME`` still wins, and nothing else changes.

The server is opened in a process of its own, with a home directory, a working
directory and an environment made for the test. That environment holds no key,
and its ``PATH`` holds no local agent, so the process could neither buy nor
start anything; every run here is a dry run or a collect.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from mcp.client import Client
from mcp.client.stdio import StdioServerParameters, stdio_client

if TYPE_CHECKING:
    from collections.abc import Iterable
    from typing import TextIO

    from mcp_types import CallToolResult

_ROOT = Path(__file__).resolve().parents[2]
_MODULE_FILE = Path('src') / 'mantis_research' / 'core' / 'paths.py'
#: Seconds to wait for one answer: a cold start of the interpreter on a busy machine.
_PATIENCE_S = 120.0

#: What a copy of the repository leaves behind: the history, the environment, a
#: real ``.env``, tool caches, and whatever runs wrote into the original.
_NOT_COPIED = shutil.ignore_patterns(
    '.git',
    '.venv',
    '.env',
    '.env.local',
    '.claude',
    '.hypothesis',
    '.*_cache',
    '__pycache__',
    'outputs',
    'state',
    'state-*',
    'logs',
    'transcripts',
    'journals',
    'evaluations',
    'claude-prior-baselines',
    'research-outputs*',
)


# ── the folders and the environment ──────────────────────────────────


@pytest.fixture
def home(tmp_path: Path) -> Path:
    path = tmp_path / 'home'
    path.mkdir()
    return path


@pytest.fixture
def caller(tmp_path: Path) -> Path:
    """The project the session is open in, which is where the server starts."""
    path = tmp_path / 'calling-project'
    path.mkdir()
    return path


@pytest.fixture
def plugin(tmp_path: Path) -> Path:
    """A copy of this repository outside any plugin cache, with a ``.git`` inside."""
    copy = tmp_path / 'plugins' / 'mantis-research'
    shutil.copytree(_ROOT, copy, ignore=_NOT_COPIED)
    (copy / '.git').mkdir()
    (copy / '.git' / 'HEAD').write_text('ref: refs/heads/main\n', encoding='utf-8')
    return copy


def _env(home: Path, *code: Path, **extra: str) -> dict[str, str]:
    """The child's environment: the test's home, no key, no local agent on the ``PATH``.

    ``PYTHONDONTWRITEBYTECODE`` is what a launcher that watches the folder sets
    too; bytecode is the interpreter's file, not the server's.
    """
    env = {
        'HOME': str(home),
        'USERPROFILE': str(home),
        'HOMEDRIVE': home.drive,
        'HOMEPATH': str(home)[len(home.drive) :],
        'APPDATA': str(home / 'AppData' / 'Roaming'),
        'LOCALAPPDATA': str(home / 'AppData' / 'Local'),
        'PATH': str(Path(sys.executable).parent),
        'PYTHONPATH': os.pathsep.join(str(path) for path in code),
        'PYTHONDONTWRITEBYTECODE': '1',
        'PYTHONUTF8': '1',
        **extra,
    }
    for name in ('SYSTEMROOT', 'TEMP', 'TMP', 'TMPDIR'):
        if name in os.environ:
            env[name] = os.environ[name]
    return env


def _contents(folder: Path) -> dict[str, str]:
    """Every file under ``folder`` with the hash of what it holds."""
    return {
        path.relative_to(folder).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in folder.rglob('*')
        if path.is_file()
    }


def _changed(before: dict[str, str], after: dict[str, str]) -> list[str]:
    return sorted(name for name in before | after if before.get(name) != after.get(name))


def _server_log(home: Path) -> TextIO:
    """What the server writes to stderr, kept beside the test's home for a failure."""
    return (home.parent / 'server-stderr.log').open('a', encoding='utf-8')


def _has_a_record(run_dir: str) -> bool:
    return (Path(run_dir) / 'run.json').is_file()


def _all_there(files: list[str]) -> bool:
    return bool(files) and all(Path(file).is_file() for file in files)


def _never_made(folder: Path) -> bool:
    return not folder.exists()


def _posix(path: Path) -> str:
    return path.resolve().as_posix()


def _bring(plugin: Path, home: Path, run: str) -> Path:
    """Move a run's three trees from the plugin's folder to the user's, as the refusal says."""
    for tree in ('outputs', 'state', 'transcripts'):
        (home / '.mantis' / tree).mkdir(parents=True)
        shutil.move(plugin / tree / run, home / '.mantis' / tree / run)
    return home / '.mantis' / 'outputs' / run


# ── the server, opened the way the manifest opens it ─────────────────


def _manifest_args(plugin: Path) -> list[str]:
    """What the plugin's manifest passes to Python, for the plugin in this folder.

    The manifest opens the server with ``uv run --project <plugin> python ...``.
    Only the part before the interpreter is replaced, by the interpreter running
    this test: ``uv`` would build an environment inside the copy, which may need
    the network, and which is its write rather than the server's.
    """
    manifest = json.loads((plugin / '.claude-plugin' / 'plugin.json').read_text(encoding='utf-8'))
    server = manifest['mcpServers']['mantis-research']
    command = [server['command'], *server['args']]
    command = [part.replace('${CLAUDE_PLUGIN_ROOT}', str(plugin)) for part in command]
    return command[command.index('python') + 1 :]


async def _ask(
    plugin: Path, home: Path, caller: Path, *calls: tuple[str, dict[str, Any]], **extra: str
) -> list[CallToolResult]:
    """Open the server as the plugin's manifest does, make ``calls``, close it, and answer.

    The answers are judged after the session is closed: a failure raised inside
    it would come out wrapped in the client's task groups.
    """
    params = StdioServerParameters(
        command=sys.executable,
        args=_manifest_args(plugin),
        env=_env(home, plugin / 'src', **extra),
        cwd=caller,
    )
    with _server_log(home) as log:
        transport = stdio_client(params, errlog=log)
        async with Client(transport, read_timeout_seconds=_PATIENCE_S) as client:
            return [await client.call_tool(tool, arguments) for tool, arguments in calls]


def _given(answer: CallToolResult) -> dict[str, Any]:
    assert not answer.is_error, answer.content
    assert answer.structured_content is not None
    return answer.structured_content


def _refused(answer: CallToolResult) -> str:
    assert answer.is_error, f'not refused: {answer.structured_content}'
    return '\n'.join(getattr(block, 'text', '') for block in answer.content)


_STATUS: tuple[str, dict[str, Any]] = ('research_status', {})
_DRY_RUN: tuple[str, dict[str, Any]] = ('research', {'question': 'Which queue?', 'dry_run': True})


def _resume(run_dir: Path, **arguments: Any) -> tuple[str, dict[str, Any]]:
    return ('research', {'question': '', 'resume': str(run_dir), **arguments})


def _same(one: object, other: Path) -> bool:
    return Path(str(one)).resolve() == other.resolve()


class TestTheManifestsServerLeavesThePluginsFolderAlone:
    async def test_a_research_adds_and_changes_nothing_there(
        self, plugin: Path, home: Path, caller: Path
    ) -> None:
        before = _contents(plugin)

        research, status = await _ask(plugin, home, caller, _DRY_RUN, _STATUS)

        assert _changed(before, _contents(plugin)) == []
        # Nor in the project the session is open in.
        assert _contents(caller) == {}
        # The run was made, and it is where the server says it keeps its data.
        result, listing = _given(research), _given(status)
        assert result['dry_run'] is True
        assert _same(Path(result['outputs_dir']).parent, home / '.mantis' / 'outputs')
        assert _has_a_record(result['outputs_dir'])
        assert _same(listing['data_root'], home / '.mantis')
        assert [run['batch_name'] for run in listing['runs']] == [result['batch_name']]

    async def test_mantis_home_still_says_where(
        self, plugin: Path, home: Path, caller: Path, tmp_path: Path
    ) -> None:
        before = _contents(plugin)
        chosen = tmp_path / 'chosen'

        (research,) = await _ask(plugin, home, caller, _DRY_RUN, MANTIS_HOME=str(chosen))

        result = _given(research)
        assert _same(Path(result['outputs_dir']).parent, chosen / 'outputs')
        assert _changed(before, _contents(plugin)) == []
        assert _never_made(home / '.mantis')


@pytest.mark.parametrize(
    'module',
    ['argparse.py', 'asyncio.py', 'logging.py', 'structlog.py', 'mantis_research/__init__.py'],
)
async def test_a_module_of_the_callers_folder_is_not_the_servers(
    plugin: Path, home: Path, caller: Path, module: str
) -> None:
    """The server imports its own modules, whatever the files of the open project are called.

    With ``python -m`` the folder the server starts in comes first on ``sys.path``;
    ``-P`` leaves it out.
    """
    imported = home.parent / 'imported'
    file = caller / module
    file.parent.mkdir(exist_ok=True)
    file.write_text(f'open({str(imported)!r}, "a").close()\n', encoding='utf-8')
    answer = None
    with contextlib.suppress(Exception):  # a server without its module may not open
        (answer,) = await _ask(plugin, home, caller, _STATUS)
    assert not imported.exists(), f'the server imported {module} of the open folder'
    assert answer is not None
    _given(answer)


# ── a run an earlier version left in the plugin's folder ─────────────

_OLD = 'research-old-question-20261228T100000Z-ab12'


def _leave_an_old_run(plugin: Path) -> Path:
    """A finished research-tier run, in the three trees under the plugin's folder."""
    run_dir = plugin / 'outputs' / _OLD
    brief = run_dir / 'openrouter' / '01-old-question' / 'openai.md'
    record = {
        'question': 'Old question',
        'question_slug': 'old-question',
        'batch_name': _OLD,
        'assurance': 'research',
        'substrates': ['openai'],
        'layout': 'batch',
        'outputs_dir': str(run_dir),
        'dry_run': False,
        'produces_sidecar': False,
        'stages': {'openrouter': {'exit_code': 0}},
        'outputs': {'briefs': [str(brief)]},
        'cost': {'cost_usd': 0.0, 'tokens_prompt': 0, 'tokens_completion': 0, 'available': False},
        'sidecar': {'status': 'not_owed', 'error': None},
        'ok': True,
        'status': 'complete',
        'history': [],
    }
    for path, text in (
        (brief, '# an old brief\n'),
        (run_dir / 'run.json', json.dumps(record)),
        (plugin / 'state' / _OLD / 'openrouter' / 'progress.json', '{}'),
        (plugin / 'transcripts' / _OLD / 'openai.log', 'an old transcript\n'),
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
    return run_dir


class TestARunLeftInThePluginsFolder:
    """Nothing is moved for the user, so the server says where the run is and how to bring it."""

    async def test_resuming_it_is_refused_with_both_ways_to_bring_it(
        self, plugin: Path, home: Path, caller: Path
    ) -> None:
        run_dir = _leave_an_old_run(plugin)
        before = _contents(plugin)

        # A dry run, so that a server that did find it would buy nothing.
        status, resumed = await _ask(plugin, home, caller, _STATUS, _resume(run_dir, dry_run=True))

        said = _refused(resumed).replace('\\', '/')
        assert _posix(home / '.mantis') in said
        assert f'MANTIS_HOME={_posix(plugin)}' in said
        for tree in ('outputs', 'state', 'transcripts'):
            assert f'{tree}/{_OLD}' in said
        assert _given(status)['runs'] == []
        assert _changed(before, _contents(plugin)) == []

    async def test_moving_its_three_trees_brings_it(
        self, plugin: Path, home: Path, caller: Path
    ) -> None:
        _leave_an_old_run(plugin)
        moved = _bring(plugin, home, _OLD)

        (resumed,) = await _ask(plugin, home, caller, _resume(moved))

        result = _given(resumed)
        assert result['ok'] is True
        assert _same(result['outputs_dir'], moved)
        assert _all_there(result['outputs']['briefs'])

    async def test_mantis_home_brings_it_where_it_is(
        self, plugin: Path, home: Path, caller: Path
    ) -> None:
        run_dir = _leave_an_old_run(plugin)

        status, resumed = await _ask(
            plugin, home, caller, _STATUS, _resume(run_dir), MANTIS_HOME=str(plugin)
        )

        assert [run['batch_name'] for run in _given(status)['runs']] == [_OLD]
        result = _given(resumed)
        assert result['ok'] is True
        assert _same(result['outputs_dir'], run_dir)


# ── the rule, over every place the code can sit ──────────────────────

#: Opens the server's entry point and, where it would start to serve, writes down
#: the data root for each place the package could have been running from.
_ROOTS_PROBE = """
import json, sys
from mantis_research.core import paths
from mantis_research.interface.mcp import __main__ as entry, server

places = json.loads(sys.argv.pop(1))

def serve(self, *args, **kwargs):
    found = {}
    for place, file in places.items():
        paths.__file__ = file
        found[place] = str(paths.data_root())
    print(json.dumps(found))

server.MCPServer.run = serve
entry.main()
"""


@pytest.fixture
def places(tmp_path: Path, home: Path) -> dict[str, Path]:
    """The folder each kind of install runs from, with the files that tell them apart."""
    folders = {
        'checkout': tmp_path / 'work' / 'mantis-research',
        'copy': tmp_path / 'plugins' / 'copy',
        'cache': home / '.claude' / 'plugins' / 'cache' / 'x' / 'mantis-research' / '0.12.0',
    }
    for name, folder in folders.items():
        folder.mkdir(parents=True)
        (folder / 'pyproject.toml').write_text('', encoding='utf-8')
        if name == 'checkout':
            (folder / '.git').mkdir()
    # An installed tool: no pyproject.toml anywhere above the package.
    folders['installed'] = tmp_path / 'tools' / 'site-packages'
    return folders


def _run(
    code: str, arguments: Iterable[str], *, env: dict[str, str], cwd: Path
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 — this interpreter, on a script of this module
        [sys.executable, '-c', code, *arguments],
        env=env,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding='utf-8',
        timeout=_PATIENCE_S,
        check=False,
    )


def _data_roots(
    places: dict[str, Path], home: Path, caller: Path, *flags: str, **extra: str
) -> dict[str, Path]:
    """The data root of a server opened with ``flags``, for each place."""
    files = {
        name: str(folder / (_MODULE_FILE if name != 'installed' else Path(*_MODULE_FILE.parts[1:])))
        for name, folder in places.items()
    }
    done = _run(
        _ROOTS_PROBE,
        [json.dumps(files), *flags],
        env=_env(home, _ROOT / 'src', **extra),
        cwd=caller,
    )
    assert done.returncode == 0, done.stderr
    found = json.loads(done.stdout.splitlines()[-1])
    return {name: Path(root).resolve() for name, root in found.items()}


class TestTheRule:
    def test_opened_as_a_plugin_the_data_is_the_users_wherever_the_code_is(
        self, places: dict[str, Path], home: Path, caller: Path
    ) -> None:
        roots = _data_roots(places, home, caller, '--plugin')
        assert roots == dict.fromkeys(places, (home / '.mantis').resolve())

    def test_an_empty_mantis_home_counts_as_unset(
        self, places: dict[str, Path], home: Path, caller: Path
    ) -> None:
        # What a bare `MANTIS_HOME=` line in a .env reads as.
        roots = _data_roots(places, home, caller, '--plugin', MANTIS_HOME='')
        assert roots == dict.fromkeys(places, (home / '.mantis').resolve())

    @pytest.mark.parametrize('flags', [('--plugin',), ()], ids=['as-a-plugin', 'by-hand'])
    def test_mantis_home_wins_over_everything(
        self,
        places: dict[str, Path],
        home: Path,
        caller: Path,
        tmp_path: Path,
        flags: tuple[str, ...],
    ) -> None:
        chosen = tmp_path / 'chosen'
        roots = _data_roots(places, home, caller, *flags, MANTIS_HOME=str(chosen))
        assert roots == dict.fromkeys(places, chosen.resolve())

    def test_mantis_home_in_the_callers_env_file_wins_too(
        self, places: dict[str, Path], home: Path, caller: Path, tmp_path: Path
    ) -> None:
        chosen = tmp_path / 'chosen'
        (caller / '.env').write_text(f'MANTIS_HOME={chosen.as_posix()}\n', encoding='utf-8')
        roots = _data_roots(places, home, caller, '--plugin')
        assert roots == dict.fromkeys(places, chosen.resolve())

    def test_opened_by_hand_each_place_keeps_the_root_it_had(
        self, places: dict[str, Path], home: Path, caller: Path
    ) -> None:
        assert _data_roots(places, home, caller) == {
            'checkout': places['checkout'].resolve(),
            'copy': places['copy'].resolve(),
            'cache': (home / '.mantis').resolve(),
            'installed': caller.resolve(),
        }

    def test_the_command_line_in_a_checkout_still_writes_in_it(
        self, plugin: Path, home: Path, caller: Path
    ) -> None:
        # The same folder a plugin runs from, used by a person: nobody said plugin.
        done = subprocess.run(
            [
                sys.executable,
                '-m',
                'mantis_research',
                'research',
                'Which queue?',
                '--dry-run',
                '--assurance',
                'fast',
                '--batch-name',
                'by-hand',
            ],
            env=_env(home, plugin / 'src'),
            cwd=caller,
            capture_output=True,
            text=True,
            encoding='utf-8',
            timeout=_PATIENCE_S,
            check=False,
        )
        assert done.returncode == 0, done.stderr
        assert (plugin / 'outputs' / 'by-hand' / 'run.json').is_file()
        assert _never_made(home / '.mantis')


class TestAnArgumentTheServerDoesNotKnow:
    """A misspelt ``--plugin`` that was ignored would write in the plugin's folder unseen."""

    @pytest.mark.parametrize('arguments', [['--plugn'], ['--plugin', 'extra']])
    def test_it_is_named_and_the_server_does_not_open(
        self, places: dict[str, Path], home: Path, caller: Path, arguments: list[str]
    ) -> None:
        # The probe prints the roots where the server would start to serve.
        done = _run(
            _ROOTS_PROBE,
            [json.dumps({}), *arguments],
            env=_env(home, _ROOT / 'src'),
            cwd=caller,
        )
        assert done.returncode != 0
        assert done.stdout == ''
        assert arguments[-1] in done.stderr


# ── what the server hands to the processes it opens ──────────────────

#: The server runs one research, with the real orchestrator, stages and Claude
#: adapter. The paid stage answers from a fake, and where the adapter would start
#: a process, what that process was going to be given is written down instead.
_CHILDREN_PROBE = r"""
import asyncio, json, re, sys
from pathlib import Path

import pytest

package_file = sys.argv.pop(1)

from mantis_research.core import paths
from mantis_research.core.state import SynthesisState
from mantis_research.interface import research_service
from mantis_research.interface.adapters import claude_cli
from mantis_research.interface.adapters._subprocess import StreamResult
from mantis_research.interface.cli import dispatch
from mantis_research.interface.mcp import __main__ as entry, server
from mantis_research.interface.stages.synthesis import SynthesisStage
from tests.pipeline_fakes import SIDECAR_DRAFT, install_fake_pipeline

paths.__file__ = package_file
children = []


class NoProbe(claude_cli.ClaudeCliAdapter):
    def preflight(self):
        return None


async def child(cmd, transcript, *, cwd=None, env=None, **_):
    prompt = cmd[-1]
    sidecar = re.search(r'(\S+\.sidecar\.draft\.json)', prompt)
    synthesis = re.search(r'Save the synthesis brief to (\S+?) using the Write tool', prompt)
    seat = paths.seat_lock_path()
    children.append({
        'argv': [str(part) for part in cmd],
        'dirs': [cmd[i + 1] for i, part in enumerate(cmd) if part == '--add-dir'],
        'transcript': str(transcript.path),
        'cwd': str(cwd),
        'seat': str(seat) if seat.exists() else None,
        'mantis_home': (env or {}).get('MANTIS_HOME'),
    })
    target = Path((synthesis or sidecar).group(1))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text('# synthesis\n' if synthesis else SIDECAR_DRAFT, encoding='utf-8')
    return StreamResult(exit_code=0, output='')


def serve(self, *args, **kwargs):
    install_fake_pipeline(pytest.MonkeyPatch())
    research_service.require_local_claude_seat = lambda **_: None
    claude_cli.run_streaming = child
    dispatch.STAGE_REGISTRY['synthesis'] = dispatch.StageEntry(
        stage_factory=lambda: SynthesisStage(NoProbe(binary='/fake/claude')),
        state_class=SynthesisState,
        legacy_state_name='synthesis',
        legacy_output_name='synthesis',
    )
    result = asyncio.run(server.research('Which queue?', name='r', detach=False))
    print(json.dumps({
        'children': children, 'data_root': str(paths.data_root()), 'ok': result['ok']
    }))


server.MCPServer.run = serve
entry.main()
"""


def _inside(path: str, folder: Path) -> bool:
    return folder.resolve() in Path(path).resolve().parents


@pytest.mark.parametrize('chosen', [False, True], ids=['the-users-folder', 'mantis-home'])
def test_every_process_the_server_opens_is_given_the_servers_own_folder(
    places: dict[str, Path], home: Path, caller: Path, tmp_path: Path, chosen: bool
) -> None:
    plugin = places['copy']
    root = tmp_path / 'chosen' if chosen else home / '.mantis'
    extra = {'MANTIS_HOME': str(root)} if chosen else {}

    done = _run(
        _CHILDREN_PROBE,
        [str(plugin / _MODULE_FILE), '--plugin'],
        env=_env(home, _ROOT / 'src', _ROOT, **extra),
        cwd=caller,
    )

    assert done.returncode == 0, done.stderr
    seen = json.loads(done.stdout.splitlines()[-1])
    assert seen['ok'] is True
    assert _same(seen['data_root'], root)
    # The synthesis and its sidecar.
    assert len(seen['children']) == 2
    for child in seen['children']:
        assert child['dirs']
        assert all(_inside(folder, root / 'outputs') for folder in child['dirs'])
        assert _inside(child['transcript'], root / 'transcripts')
        assert child['seat'] is not None
        assert _same(child['seat'], root / 'state' / 'claude-seat.lock')
        assert child['mantis_home'] is None or _same(child['mantis_home'], root)
        # Neither an argument nor the prompt sends the child to the plugin's folder.
        given = '\n'.join(child['argv']).replace('\\', '/')
        assert plugin.as_posix() not in given
        assert not _same(child['cwd'], plugin)
    assert sorted(_contents(plugin)) == ['pyproject.toml']
