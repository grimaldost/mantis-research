"""What an independent reading found after the data root and the refusals changed.

Each class is one finding, with the neighbours that have to keep working. The
calls go through a client, because what reaches the client is the subject. A
server runs in a process of its own only where the process or its files are.
Nothing leaves the machine: the provider is a patched send, or a socket on
127.0.0.1, and every key is made up.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import io
import json
import os
import re
import shutil
import socket
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Self

import httpx
import pytest
import structlog
from mcp.client import Client
from mcp.client.stdio import StdioServerParameters, stdio_client
from pydantic import SecretStr
from typer.testing import CliRunner

from mantis_research.core.logging import configure_logging
from mantis_research.core.retry import RetryPolicy
from mantis_research.core.settings import settings
from mantis_research.interface.adapters import claude_cli, opencode_cli
from mantis_research.interface.adapters._subprocess import StreamResult
from mantis_research.interface.cli import app
from mantis_research.interface.mcp.server import build_server
from tests.pipeline_fakes import SIDECAR_DRAFT, install_fake_pipeline

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from mcp_types import CallToolResult

_ROOT = Path(__file__).resolve().parents[2]
#: As long as a real one, so that a cut through the middle leaves a piece of it.
_SECRET = ''.join(f'{n * 7919 % 65536:04x}' for n in range(3, 19))
_KEY = f'sk-or-v1-{_SECRET}'
#: Words of a provider, a process or a model: never ours to pass on.
_FOREIGN = 'WORDS-OF-SOMEONE-ELSE'


def _holds_the_key(text: str) -> bool:
    """True when ``text`` has the key, or any twelve characters in a row of it."""
    return any(_SECRET[at : at + 12] in text for at in range(len(_SECRET) - 11))


def _said(answer: CallToolResult) -> str:
    return '\n'.join(getattr(block, 'text', '') for block in answer.content)


def _given(answer: CallToolResult) -> dict[str, Any]:
    assert not answer.is_error, _said(answer)
    assert answer.structured_content is not None
    return answer.structured_content


def _same(one: object, other: Path) -> bool:
    return Path(str(one)).resolve() == other.resolve()


def _everything(folder: Path) -> set[str]:
    """Every file and folder under ``folder``."""
    return {path.relative_to(folder).as_posix() for path in folder.rglob('*')}


# ── a provider on this machine, for a server in a process of its own ──


def _http(status: int, body: str, *headers: str) -> bytes:
    data = body.encode()
    head = [f'HTTP/1.1 {status} X', f'Content-Length: {len(data)}', 'Connection: close', *headers]
    return '\r\n'.join([*head, '', '']).encode() + data


_COMPLETION: dict[str, Any] = {
    'model': 'vendor/model',
    'choices': [{'message': {'content': '# a brief'}, 'finish_reason': 'stop'}],
    'usage': {'cost': 0.01, 'prompt_tokens': 1, 'completion_tokens': 1},
}


@dataclass
class _Provider:
    """Answers the three routes; ``odd`` replaces the answer of one of them.

    An odd answer is made from the ``Authorization`` line the request carried,
    which is how a broken proxy gives a key back.
    """

    odd: dict[str, Callable[[str], bytes]] = field(default_factory=dict)
    seen: list[tuple[str, str]] = field(default_factory=list)

    def __enter__(self) -> Self:
        self._socket = socket.create_server(('127.0.0.1', 0))
        self.url = f'http://127.0.0.1:{self._socket.getsockname()[1]}/api/v1'
        threading.Thread(target=self._serve, daemon=True).start()
        return self

    def __exit__(self, *_: object) -> None:
        self._socket.close()

    def _serve(self) -> None:
        # Closing the listener ends the loop.
        with contextlib.suppress(OSError):
            while True:
                connection, _ = self._socket.accept()
                with connection, contextlib.suppress(OSError):
                    self._answer(connection)

    def _answer(self, connection: socket.socket) -> None:
        connection.settimeout(30)
        with connection.makefile('rb') as request:
            route = request.readline().split()[1].decode().rpartition('/')[2]
            lines = [line.decode('latin-1').strip() for line in iter(request.readline, b'\r\n')]
            headers = {line.partition(':')[0].lower(): line for line in lines}
            length = headers.get('content-length', ':0').partition(':')[2]
            request.read(int(length))
        authorization = headers.get('authorization', '')
        self.seen.append((route, authorization))
        usual = {'credits': {'data': {}}, 'models': {'data': []}, 'completions': _COMPLETION}
        odd = self.odd.get(route)
        connection.sendall(
            odd(authorization) if odd is not None else _http(200, json.dumps(usual[route]))
        )


#: Opens the server with no wait between one attempt and the next.
_WITHOUT_WAITS = """
from mantis_research.core.retry import RetryPolicy
from mantis_research.interface.mcp import __main__ as entry

RetryPolicy.backoff_seconds = lambda *_: 0.0
entry.main()
"""


def _server(args: list[str], home: Path, source: Path, **environment: str) -> StdioServerParameters:
    """A server with a home of its own, a made-up key and no local agent on its ``PATH``."""
    env = {
        'HOME': str(home),
        'USERPROFILE': str(home),
        'PATH': str(Path(sys.executable).parent),
        'PYTHONPATH': str(source),
        'PYTHONUTF8': '1',
        'OPENROUTER_API_KEY': _KEY,
        **environment,
    }
    for name in ('SYSTEMROOT', 'TEMP', 'TMP', 'TMPDIR'):
        if name in os.environ:
            env[name] = os.environ[name]
    return StdioServerParameters(command=sys.executable, args=args, env=env, cwd=home)


@pytest.fixture
def home(tmp_path: Path) -> Path:
    path = tmp_path / 'home'
    path.mkdir()
    return path


# ── A: a call writes nothing in the plugin's folder ───────────────────


@pytest.fixture
def plugin(tmp_path: Path) -> Path:
    """The plugin in a folder of its own, with no bytecode yet."""
    copy = tmp_path / 'plugins' / 'mantis-research'
    shutil.copytree(_ROOT / 'src', copy / 'src', ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copytree(_ROOT / '.claude-plugin', copy / '.claude-plugin')
    shutil.copy(_ROOT / 'pyproject.toml', copy)
    return copy


class TestNoCallWritesInThePluginsFolder:
    """A launcher may watch the folder and end the session at the first file.

    Python writes the bytecode of a module beside it when it is first imported.
    The stages used to be imported by the first research, so that call wrote some
    thirty files in the middle of a session. ``PYTHONDONTWRITEBYTECODE`` is not
    set here, because the manifest does not set it.
    """

    @staticmethod
    async def _session(plugin: Path, home: Path, provider: _Provider) -> dict[str, Any]:
        """List the tools, make each kind of call, and say which files each one made."""
        calls: dict[str, tuple[str, dict[str, Any]]] = {
            'status': ('research_status', {}),
            'dry run': ('research', {'question': 'q', 'assurance': 'high', 'dry_run': True}),
            'research': ('research', {'question': 'q', 'assurance': 'research', 'name': 'bought'}),
            'no seat': ('research', {'question': 'q', 'assurance': 'high', 'detach': False}),
            'resume': (
                'research',
                {'question': '', 'resume': str(home / '.mantis' / 'outputs' / 'bought')},
            ),
        }
        params = _server(
            ['-m', 'mantis_research.interface.mcp', '--plugin'],
            home,
            plugin / 'src',
            OPENROUTER_BASE_URL=provider.url,
        )
        made: dict[str, Any] = {'answers': {}, 'files': {}}
        with (home / 'stderr.log').open('a', encoding='utf-8') as log:
            async with Client(stdio_client(params, errlog=log), read_timeout_seconds=120) as client:
                await client.list_tools()
                before = _everything(plugin)
                for name, (tool, arguments) in calls.items():
                    made['answers'][name] = await client.call_tool(tool, arguments)
                    after = _everything(plugin)
                    made['files'][name] = len(after - before)
                    before = after
        return made

    async def test_not_even_the_first_call_of_each_kind(self, plugin: Path, home: Path) -> None:
        with _Provider() as provider:
            made = await self._session(plugin, home, provider)
        assert made['files'] == dict.fromkeys(made['files'], 0)
        # Each call went all the way: bought, collected, refused for its own reason.
        answers = made['answers']
        assert _given(answers['dry run'])['ok'] is True
        assert _given(answers['research'])['ok'] is True
        assert _given(answers['resume'])['ok'] is True
        assert 'claude CLI' in _said(answers['no seat'])
        assert [route for route, _ in provider.seen].count('completions') == 3

    async def test_one_opening_is_all_the_preparation_the_bytecode_needs(
        self, plugin: Path, home: Path
    ) -> None:
        params = _server(['-m', 'mantis_research.interface.mcp', '--plugin'], home, plugin / 'src')
        with (home / 'stderr.log').open('a', encoding='utf-8') as log:
            async with Client(stdio_client(params, errlog=log), read_timeout_seconds=120) as client:
                await client.list_tools()
        prepared = _everything(plugin)
        with _Provider() as provider:
            await self._session(plugin, home, provider)
        assert sorted(_everything(plugin) - prepared) == []


# ── B: the key is written nowhere, whatever went wrong ────────────────

#: Ends the repeated text inside the key when a message is cut at 500 characters.
_PADDING = 'x' * 404

_ECHOES: dict[str, tuple[str, Callable[[str], bytes]]] = {
    'status line of a brief': ('completions', lambda sent: f'{sent}\r\n\r\n'.encode()),
    'header of a brief': (
        'completions',
        lambda sent: f'HTTP/1.1 200 OK\r\n({sent}\r\n\r\n'.encode(),
    ),
    'long status line of a brief': (
        'completions',
        lambda sent: f'{_PADDING}{sent}\r\n\r\n'.encode(),
    ),
    'usage of a brief': (
        'completions',
        lambda sent: _http(
            200,
            json.dumps({**_COMPLETION, 'usage': {'prompt_tokens': sent.split()[-1], 'cost': 0.01}}),
        ),
    ),
    'body of a refused brief': ('completions', lambda sent: _http(500, f'you sent {sent}')),
    'status line of the key check': ('credits', lambda sent: f'{sent}\r\n\r\n'.encode()),
    'long status line of the key check': (
        'credits',
        lambda sent: f'{_PADDING}{sent}\r\n\r\n'.encode(),
    ),
    'redirect of the key check': (
        'credits',
        lambda sent: _http(302, '', f'Location: http://127.0.0.1:9/?k={sent.split()[-1]}'),
    ),
    'status line of the catalog': ('models', lambda sent: f'{sent}\r\n\r\n'.encode()),
}


def _files_with_the_key(home: Path) -> list[str]:
    """The files that hold it, but for the transcripts, which keep each answer as it came."""
    return [
        path.relative_to(home).as_posix()
        for path in sorted(home.rglob('*'))
        if path.is_file()
        and 'transcripts' not in path.relative_to(home).parts
        and _holds_the_key(path.read_text(encoding='utf-8', errors='replace'))
    ]


async def test_the_key_a_provider_gives_back_is_written_nowhere(home: Path) -> None:
    """The record keeps the error's text without the key, and so do the state and the log."""
    data = home / 'data'
    answers: dict[str, list[str]] = {}
    with _Provider() as provider, (home / 'stderr.log').open('w', encoding='utf-8') as log:
        params = _server(
            ['-c', _WITHOUT_WAITS],
            home,
            _ROOT / 'src',
            OPENROUTER_BASE_URL=provider.url,
            MANTIS_HOME=str(data),
            PYTHONDONTWRITEBYTECODE='1',
        )
        async with Client(stdio_client(params, errlog=log), read_timeout_seconds=120) as client:
            for number, (name, (route, echo)) in enumerate(_ECHOES.items()):
                provider.odd = {route: echo}
                asked = {'question': 'q', 'assurance': 'research', 'substrates': ['openai']}
                run = f'run-{number}'
                answer = await client.call_tool('research', {**asked, 'name': run})
                status = await client.call_tool(
                    'research_status', {'outputs_dir': str(data / 'outputs' / run)}
                )
                answers[name] = [_said(answer), json.dumps(status.structured_content)]
            listing = await client.call_tool('research_status', {})
            answers['the list'] = [json.dumps(listing.structured_content)]

    assert all(_holds_the_key(sent) for _, sent in provider.seen), 'the key was never sent'
    held = [name for name, told in answers.items() if any(map(_holds_the_key, told))]
    assert held + _files_with_the_key(home) == []
    # What went wrong is still on record, for whoever reads the file.
    runs = list(_ECHOES)
    for name in ('status line of a brief', 'status line of the key check'):
        record = data / 'outputs' / f'run-{runs.index(name)}' / 'run.json'
        assert 'illegal status line' in record.read_text(encoding='utf-8')


# ── B: a stage's error, as the client hears it ────────────────────────


@pytest.fixture
def data(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """The data root of a server that runs in this process, with no wait between attempts."""
    root = tmp_path / 'data'
    monkeypatch.setattr(settings, 'MANTIS_HOME', str(root))
    monkeypatch.setattr(settings, 'OPENROUTER_API_KEY', SecretStr(_KEY))
    monkeypatch.setattr(RetryPolicy, 'backoff_seconds', lambda *_: 0.0)
    # A configured log is bound to this test's stderr, which the next one closes.
    for module in ('research_service', 'cli.dispatch'):
        monkeypatch.setattr(
            f'mantis_research.interface.{module}.configure_logging', lambda **_: None
        )
    return root


@dataclass
class _Sends:
    """The provider of a server that runs in this process."""

    answers: dict[str, Callable[[httpx.Request], httpx.Response]] = field(default_factory=dict)
    routes: list[str] = field(default_factory=list)

    @property
    def bought(self) -> int:
        return self.routes.count('completions')

    def answer(self, request: httpx.Request) -> httpx.Response:
        route = request.url.path.rpartition('/')[2]
        self.routes.append(route)
        if route in self.answers:
            return self.answers[route](request)
        body = _COMPLETION if route == 'completions' else {'data': []}
        return httpx.Response(200, json=body, request=request)


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> _Sends:
    sends = _Sends()

    async def send(_client: httpx.AsyncClient, request: httpx.Request, **_: Any) -> httpx.Response:
        return sends.answer(request)

    monkeypatch.setattr(httpx.AsyncClient, 'send', send)
    monkeypatch.setattr(httpx.Client, 'send', lambda _client, request, **_: sends.answer(request))
    return sends


def _replies(status: int = 200, **content: Any) -> Callable[[httpx.Request], httpx.Response]:
    return lambda request: httpx.Response(status, request=request, **content)


def _breaks(message: str) -> Callable[[httpx.Request], httpx.Response]:
    def fail(_: httpx.Request) -> httpx.Response:
        raise httpx.RemoteProtocolError(message)

    return fail


@dataclass
class _Agent:
    """Plays the local agent's process: writes what the prompt asks for, or fails one turn.

    ``failing`` is part of the name the stage gives the turn.
    """

    opencode: bool = False
    failing: str = 'no turn'
    prints: str = ''
    draft: str = SIDECAR_DRAFT

    async def stream(
        self, cmd: list[str], transcript: Any, *, stdin_text: str | None = None, **_: Any
    ) -> StreamResult:
        code, output = self._turn(cmd, stdin_text if stdin_text is not None else cmd[-1])
        transcript.append_line(output)
        transcript.finalize(exit_code=code)
        return StreamResult(exit_code=code, output=output)

    def _turn(self, cmd: list[str], prompt: str) -> tuple[int, str]:
        title = cmd[cmd.index('--title' if self.opencode else '--name') + 1]
        if self.failing in title:
            return 3, self.prints
        draft = re.search(r'(\S+\.sidecar\.draft\.json)', prompt)
        target = re.search(r'Save the \S+ (?:brief|document) to (\S+) using', prompt)
        if draft is not None:
            Path(draft[1]).write_text(self.draft, encoding='utf-8')
        elif target is not None:
            Path(target[1]).parent.mkdir(parents=True, exist_ok=True)
            Path(target[1]).write_text('# a document\n', encoding='utf-8')
        events: list[dict[str, Any]] = [{'type': 'result', 'result': 'done'}]
        if self.opencode:
            events = [{'type': 'step_finish', 'sessionID': 's', 'part': {'reason': 'stop'}}]
        return 0, '\n'.join(json.dumps(event) for event in events)


def _sit(monkeypatch: pytest.MonkeyPatch, agent: _Agent) -> None:
    monkeypatch.setattr(settings, 'MANTIS_LOCAL_AGENT', 'opencode' if agent.opencode else 'claude')
    monkeypatch.setattr(settings, 'MANTIS_OPENCODE_MODEL', 'vendor/model')
    for module, adapter in (
        (claude_cli, claude_cli.ClaudeCliAdapter),
        (opencode_cli, opencode_cli.OpencodeCliAdapter),
    ):
        monkeypatch.setattr(module, 'run_streaming', agent.stream)
        monkeypatch.setattr(adapter, 'preflight', lambda _: None)


@dataclass
class _Heard:
    """Everything one run told its client."""

    answer: CallToolResult
    notices: list[str]
    status: dict[str, Any]
    listed: dict[str, Any]

    @property
    def where_foreign(self) -> list[str]:
        told = {
            'answer': _said(self.answer) + json.dumps(self.answer.structured_content),
            'progress': '\n'.join(self.notices),
            'status': json.dumps(self.status),
            'list': json.dumps(self.listed),
        }
        return [where for where, text in told.items() if _FOREIGN in text]

    def stage_errors(self, stage: str) -> list[str]:
        """The stage's error, from the status, the list and the answer when it has one."""
        tellers = [self.status, self.listed, self.answer.structured_content]
        return [teller['stages'][stage]['error'] for teller in tellers if teller is not None]


async def _run(data: Path, **arguments: Any) -> _Heard:
    """Make one blocking call, then ask how it went, by its folder and in the list."""
    notices: list[str] = []

    async def on_progress(_: float, __: float | None, message: str | None) -> None:
        notices.append(message or '')

    async def on_log(params: Any) -> None:
        notices.append(str(params.data))

    asked = {'question': 'q', 'name': 'r', 'detach': False, 'substrates': ['openai', 'deepseek']}
    async with Client(build_server(), log_level='info', logging_callback=on_log) as client:
        answer = await client.call_tool(
            'research', {**asked, **arguments}, progress_callback=on_progress
        )
        # The notices are sent beside the answer, and the last ones may come after it.
        deadline = time.monotonic() + 5
        while 'finished (exit 1)' not in '\n'.join(notices) and time.monotonic() < deadline:
            if 'sidecar' in _said(answer) and 'every stage exited 0' in _said(answer):
                break
            await asyncio.sleep(0.01)
        status = await client.call_tool(
            'research_status', {'outputs_dir': str(data / 'outputs' / 'r')}
        )
        listing = await client.call_tool('research_status', {})
    (listed,) = _given(listing)['runs']
    return _Heard(answer, notices, _given(status), listed)


def _record(data: Path) -> str:
    return (data / 'outputs' / 'r' / 'run.json').read_text(encoding='utf-8')


def _opencode_says(message: str) -> str:
    return json.dumps({'type': 'error', 'sessionID': 's', 'error': {'message': message}})


class TestAStagesErrorInMantisWords:
    """The client reads what failed and where the text is; the text stays in ``run.json``."""

    @pytest.mark.parametrize(
        ('answer', 'kind'),
        [
            (_breaks(f'peer said {_FOREIGN}'), 'RemoteProtocolError'),
            # A text that starts as one of ours does is still not ours.
            (_breaks(f'research contract unmet: {_FOREIGN}'), 'RemoteProtocolError'),
            (_breaks(f'HTTP 429 {_FOREIGN}'), 'RemoteProtocolError'),
            (
                _replies(json={**_COMPLETION, 'usage': {'prompt_tokens': _FOREIGN}}),
                'ValidationError',
            ),
        ],
        ids=['connection', 'looks-like-ours', 'looks-like-a-rate-limit', 'usage'],
    )
    async def test_a_provider_that_breaks_the_research(
        self, data: Path, provider: _Sends, answer: Any, kind: str
    ) -> None:
        provider.answers['completions'] = answer
        heard = await _run(data, assurance='research')
        assert heard.where_foreign == []
        assert any('openrouter finished (exit 1)' in notice for notice in heard.notices)
        errors = heard.stage_errors('openrouter')
        assert len(errors) == 3
        for error in errors:
            assert kind in error
            assert 'run.json' in error
        assert _FOREIGN in _record(data)

    @pytest.mark.parametrize(
        'message',
        [
            f'provider said {_FOREIGN}',
            f'opencode exited 3: {_FOREIGN}',
            f'first line\n{_FOREIGN}',
        ],
        ids=['plain', 'looks-like-ours', 'second-line'],
    )
    @pytest.mark.parametrize(
        ('stage', 'turn', 'assurance'),
        [('synthesis', 'synthesis-topic', 'fast'), ('falsification', 'falsification', 'standard')],
    )
    async def test_an_agent_that_reports_an_error(
        self,
        data: Path,
        provider: _Sends,
        monkeypatch: pytest.MonkeyPatch,
        stage: str,
        turn: str,
        assurance: str,
        message: str,
    ) -> None:
        _sit(monkeypatch, _Agent(opencode=True, failing=turn, prints=_opencode_says(message)))
        heard = await _run(data, assurance=assurance)
        assert heard.where_foreign == []
        assert any(f'{stage} finished (exit 1)' in notice for notice in heard.notices)
        # A synthesis that fails is refused; the run that only lost its check is answered.
        assert heard.answer.is_error is (stage == 'synthesis')
        for error in heard.stage_errors(stage):
            assert 'run.json' in error
        assert _FOREIGN in _record(data)

    @pytest.mark.parametrize('opencode', [False, True], ids=['claude', 'opencode'])
    async def test_a_draft_that_is_not_a_sidecar(
        self, data: Path, provider: _Sends, monkeypatch: pytest.MonkeyPatch, opencode: bool
    ) -> None:
        draft = json.dumps({'sidecar_version': _FOREIGN, 'claims': _FOREIGN})
        _sit(monkeypatch, _Agent(opencode=opencode, draft=draft))
        heard = await _run(data, assurance='fast')
        assert heard.where_foreign == []
        for teller in (heard.status, heard.listed):
            assert teller['sidecar']['status'] == 'failed'
            assert 'run.json' in teller['sidecar']['error']
        assert _FOREIGN in _record(data)

    @pytest.mark.parametrize('status', ['complete', 'dispatching'])
    async def test_a_record_of_an_earlier_release(self, data: Path, status: str) -> None:
        # Nothing in it says whose the words are, so none of them is passed on.
        run_dir = data / 'outputs' / 'old'
        run_dir.mkdir(parents=True)
        record = {
            'batch_name': 'old',
            'status': status,
            'ok': False,
            'outputs_dir': str(run_dir),
            'stages': {
                'openrouter': {'exit_code': 1, 'error': f'failed: unexpected: {_FOREIGN}'},
                'synthesis': {'exit_code': 1, 'error': f'failed: {_FOREIGN}'},
            },
            'sidecar': {
                'status': 'failed',
                'error': f'sidecar not valid after 3 attempts: {_FOREIGN}',
            },
        }
        (run_dir / 'run.json').write_text(json.dumps(record), encoding='utf-8')
        async with Client(build_server()) as client:
            one = _given(await client.call_tool('research_status', {'outputs_dir': str(run_dir)}))
            listing = _given(await client.call_tool('research_status', {}))
        for told in (one, listing['runs'][0]):
            assert _FOREIGN not in json.dumps(told)
            assert told['stages']['openrouter']['exit_code'] == 1
            assert 'run.json' in told['stages']['openrouter']['error']
            assert 'run.json' in told['sidecar']['error']


class TestAnErrorInMantisOwnWordsStillArrives:
    """Passes before the change, and has to keep passing: the caller acts on these."""

    @pytest.mark.parametrize(
        ('answer', 'says'),
        [
            (_replies(500, text=_FOREIGN), 'HTTP 500'),
            (_replies(text=_FOREIGN), 'non-JSON response'),
            (_replies(json={'error': {'message': _FOREIGN}}), 'no choices in response'),
            (_replies(429, text=f'rate limit {_FOREIGN}'), 'rate_limit'),
            (_replies(json={**_COMPLETION, 'usage': None}), 'no cost recorded'),
        ],
        ids=['status', 'not-json', 'no-choices', 'rate-limit', 'contract'],
    )
    async def test_of_the_research(
        self, data: Path, provider: _Sends, answer: Any, says: str
    ) -> None:
        provider.answers['completions'] = answer
        heard = await _run(data, assurance='research')
        assert heard.where_foreign == []
        for error in heard.stage_errors('openrouter'):
            assert says in error
        assert any(says in notice for notice in heard.notices)

    async def test_of_the_local_agent(
        self, data: Path, provider: _Sends, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _sit(monkeypatch, _Agent(failing='synthesis-topic', prints=f'API Error: {_FOREIGN}'))
        heard = await _run(data, assurance='fast')
        assert heard.where_foreign == []
        for error in heard.stage_errors('synthesis'):
            assert 'claude exited 3' in error


# ── C: a run that was moved ───────────────────────────────────────────


def _paths_in(value: object) -> Iterator[Path]:
    """Every path in an ``outputs`` block, whose values are paths and lists of them."""
    if isinstance(value, dict):
        for inner in value.values():
            yield from _paths_in(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _paths_in(inner)
    elif value:
        yield Path(str(value))


def _points_into(told: dict[str, Any], run_dir: Path) -> bool:
    """True when the status names ``run_dir`` and lists only files that are in it."""
    files = list(_paths_in(told['outputs']))
    return (
        _same(told['outputs_dir'], run_dir)
        and bool(files)
        and all(file.is_file() and run_dir.resolve() in file.resolve().parents for file in files)
    )


async def _status_both_ways(run_dir: Path) -> list[dict[str, Any]]:
    async with Client(build_server()) as client:
        one = await client.call_tool('research_status', {'outputs_dir': str(run_dir)})
        listing = await client.call_tool('research_status', {})
    (listed,) = _given(listing)['runs']
    return [_given(one), listed]


class TestAMovedRunIsReportedWhereItIs:
    """The refusals say to move a run's three folders; the record still names the old place."""

    @staticmethod
    def _move(data: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        new = tmp_path / 'new-root'
        for tree in ('outputs', 'state', 'transcripts'):
            (data / tree / 'r').mkdir(parents=True, exist_ok=True)
            (new / tree).mkdir(parents=True)
            shutil.move(data / tree / 'r', new / tree / 'r')
        monkeypatch.setattr(settings, 'MANTIS_HOME', str(new))
        return new / 'outputs' / 'r'

    async def test_a_finished_one_is_collected_by_what_the_status_says(
        self, data: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pipeline = install_fake_pipeline(monkeypatch)
        await _run_quietly(name='r', assurance='fast')
        bought = pipeline.openrouter.live_calls
        moved = self._move(data, tmp_path, monkeypatch)

        for told in await _status_both_ways(moved):
            assert _points_into(told, moved), told['outputs_dir']
            collected = _given(await _call('research', question='', resume=told['outputs_dir']))
            assert collected['ok'] is True
            assert collected['sidecar_available'] is True
        assert pipeline.openrouter.live_calls == bought

    async def test_an_unfinished_one_goes_on_by_what_the_status_says(
        self, data: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pipeline = install_fake_pipeline(monkeypatch)
        pipeline.openrouter.failing = {'deepseek'}
        await _run_quietly(name='r', assurance='research')
        moved = self._move(data, tmp_path, monkeypatch)
        pipeline.openrouter.failing = set()
        pipeline.openrouter.calls.clear()

        one, listed = await _status_both_ways(moved)
        assert _same(one['outputs_dir'], moved)
        assert listed['outputs_dir'] == one['outputs_dir']
        finished = _given(await _call('research', question='', resume=listed['outputs_dir']))
        assert finished['ok'] is True
        # The brief that was already paid for is not bought again.
        assert ['deepseek' in model for model, _ in pipeline.openrouter.calls] == [True]

    async def test_one_that_never_moved_reads_the_same(
        self, data: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Passes before the change, and has to keep passing."""
        install_fake_pipeline(monkeypatch)
        result = _given(await _run_quietly(name='r', assurance='fast'))
        for told in await _status_both_ways(data / 'outputs' / 'r'):
            assert told['outputs_dir'] == result['outputs_dir']
            assert told['outputs'] == result['outputs']


async def _call(tool: str, **arguments: Any) -> CallToolResult:
    async with Client(build_server()) as client:
        return await client.call_tool(tool, arguments)


async def _run_quietly(**arguments: Any) -> CallToolResult:
    asked = {'question': 'q', 'detach': False, 'substrates': ['openai', 'deepseek']}
    return await _call('research', **{**asked, **arguments})


# ── D: reasons that did not arrive ────────────────────────────────────


class TestTheKeyCheckSaysWhatIsWrong:
    @pytest.mark.parametrize(
        ('code', 'about'),
        [(402, 'credit'), (429, 'limit'), (500, 'openrouter'), (503, 'openrouter')],
    )
    async def test_by_its_number_and_in_words(
        self, data: Path, provider: _Sends, code: int, about: str
    ) -> None:
        provider.answers['credits'] = _replies(code, text=f'you sent {_FOREIGN}')
        refused = await _call('research', question='q', assurance='research', name='r')
        status = _given(await _call('research_status', outputs_dir=str(data / 'outputs' / 'r')))
        assert refused.is_error
        for said in (_said(refused), status['error']):
            assert str(code) in said
            assert about in said.lower()
            assert 'unexpected error' not in said
            assert _FOREIGN not in said
        assert provider.bought == 0

    async def test_a_key_that_is_not_accepted_reads_as_before(
        self, data: Path, provider: _Sends
    ) -> None:
        """Passes before the change, and has to keep passing."""
        provider.answers['credits'] = _replies(401, text=_FOREIGN)
        refused = await _call('research', question='q', assurance='research')
        assert 'rejected the API key (401' in _said(refused)
        assert _FOREIGN not in _said(refused)
        assert provider.bought == 0


class TestAMantisHomeThatCannotBeUsed:
    @pytest.mark.parametrize('where', ['a file', 'under a file', 'the home of nobody'])
    @pytest.mark.parametrize('dry_run', [False, True], ids=['real', 'dry'])
    async def test_is_named_and_nothing_is_bought(
        self,
        data: Path,
        provider: _Sends,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        where: str,
        dry_run: bool,
    ) -> None:
        notes = tmp_path / 'notes.txt'
        notes.write_text('mine', encoding='utf-8')
        chosen = {
            'a file': str(notes),
            'under a file': str(notes / 'deeper'),
            'the home of nobody': '~no-such-user-here/mantis-data',
        }[where]
        monkeypatch.setattr(settings, 'MANTIS_HOME', chosen)
        # Windows guesses where another user's home is, unless the session's own is in doubt.
        monkeypatch.setenv('USERNAME', 'not-the-owner-of-this-home')

        refused = await _call('research', question='q', assurance='research', dry_run=dry_run)
        status = await _call('research_status')

        assert refused.is_error
        assert 'unexpected error' not in _said(refused)
        for answer in (refused, status):
            said = _said(answer).replace('\\\\', '/').replace('\\', '/')
            assert 'MANTIS_HOME' in said
            assert chosen.replace('\\', '/') in said
        assert provider.routes == []
        assert notes.read_text(encoding='utf-8') == 'mine'

    async def test_a_folder_not_made_yet_is_made(
        self, data: Path, provider: _Sends, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Passes before the change, and has to keep passing."""
        chosen = tmp_path / 'not' / 'made' / 'yet'
        monkeypatch.setattr(settings, 'MANTIS_HOME', str(chosen))
        result = _given(await _call('research', question='q', assurance='research', dry_run=True))
        assert Path(result['outputs_dir']).parent == chosen / 'outputs'


# ── I: a run's name is the name of one folder ─────────────────────────

#: ``{tmp}`` is the test's own folder, so that nothing here can write outside it.
_BAD_NAMES = {
    'slash': 'a/b',
    'backslash': 'a\\b',
    'parent': '..',
    'out-of-outputs': '../outside',
    'far-out': '../../outside',
    'back-in': 'a/../b',
    'itself': '.',
    'absolute': '{tmp}/elsewhere',
    'drive': 'C:name',
    'colon': 'a:b',
    'question-mark': 'a?b',
    'star': 'a*b',
    'quote': 'a"b',
    'less': 'a<b',
    'greater': 'a>b',
    'pipe': 'a|b',
    'line-break': 'a\nb',
    'nul-character': 'a\x00b',
    'reserved': 'CON',
    'reserved-lower': 'nul',
    'reserved-with-number': 'com1',
    'reserved-with-suffix': 'aux.txt',
    'space-at-the-end': 'a ',
    'only-a-space': ' ',
    'dot-at-the-end': 'a.',
    'too-long': 'a' * 300,
}

_GOOD_NAMES = {
    'accents': 'decisão-número-três',
    'space-inside': 'queue choice',
    'dot-inside': 'v1.2-notes',
    'dot-first': '.scratch',
    'looks-reserved': 'console',
    'reserved-and-more': 'nul-check',
    'no-such-port': 'com10',
    'other-signs': "what's new (2027) #1, 100% & more_",
    # As long as the longest name mantis gives a run by itself.
    'long': 'n' * 80,
}


def _created(before: set[str], tmp_path: Path) -> list[str]:
    """What appeared, but for the journal of requests, which also keeps the refused ones."""
    journal = {'data', 'data/logs', 'data/logs/requests.jsonl'}
    return sorted(_everything(tmp_path) - before - journal)


class TestARunsNameIsOneFolder:
    @pytest.fixture(params=['protocol', 'command line'])
    def ask(self, request: pytest.FixtureRequest) -> Callable[..., Any]:
        """Ask for a named research; answer whether it was refused, and what was said."""

        async def protocol(name: str, *, dry_run: bool) -> tuple[bool, str]:
            answer = await _call(
                'research',
                question='q',
                assurance='research',
                substrates=['openai'],
                name=name,
                dry_run=dry_run,
            )
            return answer.is_error, _said(answer)

        async def command_line(name: str, *, dry_run: bool) -> tuple[bool, str]:
            words = ['research', 'q', '--assurance=research', '--substrates=openai']
            words += [f'--batch-name={name}', *(['--dry-run'] if dry_run else [])]
            # In a thread, because the command starts an event loop of its own.
            run = functools.partial(CliRunner().invoke, app, words)
            result = await asyncio.to_thread(run)
            assert result.exit_code in {0, 2}, result.output
            return result.exit_code == 2, result.output

        return protocol if request.param == 'protocol' else command_line

    @pytest.mark.parametrize('name', _BAD_NAMES.values(), ids=_BAD_NAMES)
    async def test_any_other_name_is_refused_and_leaves_nothing(
        self, ask: Callable[..., Any], data: Path, provider: _Sends, tmp_path: Path, name: str
    ) -> None:
        before = _everything(tmp_path)
        for dry_run in (True, False):
            refused, said = await ask(name.replace('{tmp}', str(tmp_path)), dry_run=dry_run)
            assert refused, said
            assert 'name' in said
            assert 'unexpected error' not in said
        assert _created(before, tmp_path) == []
        assert provider.routes == []

    async def test_a_bad_name_touches_no_run_that_is_there(
        self, ask: Callable[..., Any], data: Path, provider: _Sends
    ) -> None:
        await ask('kept', dry_run=False)
        kept = {
            path: path.read_bytes()
            for tree in ('outputs', 'state', 'transcripts')
            for path in (data / tree).rglob('*')
            if path.is_file()
        }
        bought = provider.bought
        for name in ('x/../kept', './kept', 'kept.', 'kept ', 'kept/'):
            refused, said = await ask(name, dry_run=False)
            assert refused, f'{name!r}: {said}'
        assert {path: path.read_bytes() for path in kept} == kept
        assert provider.bought == bought

    @pytest.mark.parametrize('name', _GOOD_NAMES.values(), ids=_GOOD_NAMES)
    async def test_a_name_that_is_one_folder_still_names_it(
        self, ask: Callable[..., Any], data: Path, provider: _Sends, name: str
    ) -> None:
        """Passes before the change, and has to keep passing."""
        refused, said = await ask(name, dry_run=False)
        assert not refused, said
        assert [path.name for path in (data / 'outputs').iterdir()] == [name]
        assert (data / 'outputs' / name / 'openrouter' / '01-q' / 'openai.md').is_file()
        assert provider.bought == 1

    @pytest.mark.parametrize('length', [120, 160, 200, 240, 255])
    async def test_a_long_name_works_whole_or_is_refused_before_it_buys(
        self,
        ask: Callable[..., Any],
        data: Path,
        provider: _Sends,
        tmp_path: Path,
        length: int,
    ) -> None:
        # Where the limit falls depends on the system and on the data root.
        before = _everything(tmp_path)
        refused, said = await ask('n' * length, dry_run=False)
        assert 'unexpected error' not in said
        if refused:
            assert _created(before, tmp_path) == []
            assert provider.bought == 0
        else:
            brief = data / 'outputs' / ('n' * length) / 'openrouter' / '01-q' / 'openai.md'
            assert brief.is_file()
            assert provider.bought == 1


# ── a traceback on a terminal ─────────────────────────────────────────


class _Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_a_traceback_on_a_terminal_shows_no_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    screen = _Terminal()
    monkeypatch.setattr(sys, 'stderr', screen)
    configure_logging()

    def send(headers: dict[str, str]) -> None:
        # Made here, so that the lines of code a traceback quotes do not hold it.
        authorization = headers['Authorization']
        raise KeyError('what went wrong', len(authorization))

    try:
        send({'Authorization': f'Bearer {_KEY}'})
    except KeyError:
        structlog.get_logger('test').exception('tool call failed')
    shown = re.sub(r'\x1b\[[0-9;]*m', '', screen.getvalue())
    assert 'Traceback' in shown
    assert 'what went wrong' in shown
    assert not _holds_the_key(shown)
