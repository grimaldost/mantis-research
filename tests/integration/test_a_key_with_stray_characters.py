"""A key pasted with more than the key in it is cleaned, or refused unquoted.

An HTTP client that meets a character no header can carry quotes the whole
``Authorization`` value in its error, and that error used to end in the run's
record and in the server's log. So the key is checked before any header is built.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from mcp.client import Client
from mcp.client.stdio import StdioServerParameters, stdio_client
from pydantic import SecretStr

from mantis_research.core.settings import settings
from mantis_research.interface.adapters.openrouter_catalog import OpenRouterCatalog
from mantis_research.interface.mcp.server import build_server

if TYPE_CHECKING:
    from mcp_types import CallToolResult

_ROOT = Path(__file__).resolve().parents[2]
_KEY = 'sk-TEST-NOT-A-KEY'
#: The two sides of the stray character, which no output may hold.
_HEAD, _TAIL = 'sk-TEST-HEAD', 'NOT-A-KEY-TAIL'
_BROKEN = pytest.mark.parametrize(
    'stray', ['\n', ' ', '\x07', '\u2019'], ids=['newline', 'space', 'control', 'quote']
)


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[httpx.Request]:
    """A provider that answers everything and keeps what it was sent."""
    requests: list[httpx.Request] = []
    completion = {
        'model': 'openai/gpt-5.5-pro',
        'choices': [{'message': {'content': 'a brief'}, 'finish_reason': 'stop'}],
        'usage': {'cost': 0.01, 'prompt_tokens': 1, 'completion_tokens': 1},
    }

    def answer(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        body = {'data': []} if request.method == 'GET' else completion
        return httpx.Response(200, json=body, request=request)

    async def answer_async(
        _client: httpx.AsyncClient, request: httpx.Request, **_: Any
    ) -> httpx.Response:
        return answer(request)

    monkeypatch.setattr(httpx.AsyncClient, 'send', answer_async)
    monkeypatch.setattr(httpx.Client, 'send', lambda _client, request, **_: answer(request))
    return requests


@pytest.mark.parametrize('pasted', [f'{_KEY}\n', f'{_KEY}\r\n', f' {_KEY}\t'], ids=repr)
async def test_what_surrounds_the_key_is_not_sent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, sent: list[httpx.Request], pasted: str
) -> None:
    for fn in ('state_root', 'outputs_root', 'transcripts_root', 'logs_root'):
        monkeypatch.setattr(f'mantis_research.core.paths.{fn}', lambda fn=fn: tmp_path / fn)
    monkeypatch.setattr(settings, 'OPENROUTER_API_KEY', SecretStr(pasted))
    async with Client(build_server()) as client:
        answer = await client.call_tool(
            'research', {'question': 'q', 'assurance': 'research', 'substrates': ['openai']}
        )
    assert not answer.is_error, answer.content
    assert answer.structured_content is not None
    assert answer.structured_content['ok'] is True
    # The key check, the model catalog and the research itself.
    assert {request.url.path.rpartition('/')[2] for request in sent} == {
        'credits',
        'models',
        'completions',
    }
    assert {request.headers['Authorization'] for request in sent} == {f'Bearer {_KEY}'}


#: Opens the server with a provider that reads each request's headers the way the
#: real connection does, with the same library, and then answers.
_SERVER = """
import h11, httpx
from mantis_research.interface.mcp import __main__ as entry

async def send(client, request, **_):
    h11.Request(method=request.method, target=request.url.raw_path, headers=request.headers.raw)
    return httpx.Response(200, json={}, request=request)

httpx.AsyncClient.send = send
entry.main()
"""


def _files_under(folder: Path) -> dict[str, str]:
    return {
        str(path.relative_to(folder)): path.read_text(encoding='utf-8', errors='replace')
        for path in folder.rglob('*')
        if path.is_file()
    }


async def _ask_a_server(home: Path, key: str) -> list[CallToolResult]:
    """One research and its status, from a server in a process and a home of its own."""
    env = {
        'HOME': str(home),
        'USERPROFILE': str(home),
        'MANTIS_HOME': str(home / 'data'),
        'PATH': str(Path(sys.executable).parent),
        'PYTHONPATH': str(_ROOT / 'src'),
        'PYTHONDONTWRITEBYTECODE': '1',
        'PYTHONUTF8': '1',
        'OPENROUTER_API_KEY': key,
    }
    for name in ('SYSTEMROOT', 'TEMP', 'TMP', 'TMPDIR'):
        if name in os.environ:
            env[name] = os.environ[name]
    params = StdioServerParameters(command=sys.executable, args=['-c', _SERVER], env=env, cwd=home)
    with (home / 'stderr.log').open('w', encoding='utf-8') as log:
        async with Client(stdio_client(params, errlog=log), read_timeout_seconds=120) as client:
            return [
                await client.call_tool(
                    'research', {'question': 'q', 'assurance': 'research', 'name': 'r'}
                ),
                await client.call_tool(
                    'research_status', {'outputs_dir': str(home / 'data' / 'outputs' / 'r')}
                ),
            ]


@pytest.mark.parametrize('stray', ['\n', '\u2019'], ids=['newline', 'quote'])
async def test_a_key_broken_in_the_middle_is_refused_and_written_nowhere(
    tmp_path: Path, stray: str
) -> None:
    refused, status = await _ask_a_server(tmp_path, f'{_HEAD}{stray}{_TAIL}')

    said = '\n'.join(getattr(block, 'text', '') for block in refused.content)
    written = _files_under(tmp_path)
    # The places where the error used to end: the record, and the log.
    assert any(name.endswith('run.json') for name in written)
    assert written['stderr.log']
    everything = {**written, 'answer': said, 'status': json.dumps(status.structured_content)}
    held = [name for name, text in everything.items() if _HEAD in text or _TAIL in text]
    assert held == []
    assert refused.is_error
    assert 'OPENROUTER_API_KEY has a space, a line break' in said


@_BROKEN
def test_the_catalog_refuses_it_too(
    monkeypatch: pytest.MonkeyPatch, sent: list[httpx.Request], stray: str
) -> None:
    monkeypatch.setattr(settings, 'OPENROUTER_API_KEY', SecretStr(f'{_HEAD}{stray}{_TAIL}'))
    # Made for every run, a dry one included, which needs no key.
    catalog = OpenRouterCatalog()
    with pytest.raises(RuntimeError, match='has a space, a line break') as refused:
        catalog.models()
    assert _HEAD not in str(refused.value)
    assert _TAIL not in str(refused.value)
    assert sent == []
