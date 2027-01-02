"""Only text mantis wrote reaches the client; anyone else's stays on the server.

The text of another program's failure can hold what was sent to it: an invalid
header makes the HTTP client quote the ``Authorization`` value, and a command
prints what it likes on stderr. So a refusal says in its own words what happened
and where the rest is, and an error nobody foresaw is reported by its type.

These go through a client, like the tests of the refusals that do arrive
(``test_refusals_reach_the_client.py``).
"""

from __future__ import annotations

import json
import logging
import subprocess
from typing import TYPE_CHECKING, Any

import httpx
import pytest
import structlog
from mcp.client import Client
from pydantic import SecretStr

from mantis_research.core.logging import configure_logging
from mantis_research.core.settings import settings
from mantis_research.interface.adapters import claude_cli, opencode_cli
from mantis_research.interface.mcp import server
from mantis_research.interface.mcp.server import build_server

# Bound before the suite's fixture replaces it: these tests are about the real one.
from mantis_research.interface.research_service import require_local_claude_seat

if TYPE_CHECKING:
    from pathlib import Path

_KEY = 'sk-TEST-NOT-A-KEY'
_HEADER = f'Authorization: Bearer {_KEY}'


@pytest.fixture(autouse=True)
def rooted(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    for fn in ('state_root', 'outputs_root', 'transcripts_root', 'logs_root'):
        monkeypatch.setattr(f'mantis_research.core.paths.{fn}', lambda fn=fn: tmp_path / fn)
    return tmp_path


@pytest.fixture(autouse=True)
def _log_left_capturable(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let ``capture_logs`` read what these calls log.

    Once the log is configured, a module's logger is cached at its first use, for
    the rest of the process. So each test gets loggers nothing has used, and the
    run does not configure the log under them.
    """
    for module in (server, claude_cli, opencode_cli):
        monkeypatch.setattr(module, 'log', structlog.get_logger())
    for name in ('research_service', 'cli.dispatch'):
        monkeypatch.setattr(f'mantis_research.interface.{name}.configure_logging', lambda **_: None)


async def _refused(**arguments: Any) -> str:
    async with Client(build_server()) as client:
        answer = await client.call_tool('research', {'question': 'q', **arguments})
    assert answer.is_error
    return '\n'.join(getattr(block, 'text', '') for block in answer.content)


async def _status(run_dir: Path) -> dict[str, Any]:
    async with Client(build_server()) as client:
        answer = await client.call_tool('research_status', {'outputs_dir': str(run_dir)})
    assert answer.structured_content is not None
    return answer.structured_content


@pytest.mark.parametrize('kind', [KeyError, RuntimeError, ValueError])
async def test_an_unforeseen_error_arrives_as_its_type(
    monkeypatch: pytest.MonkeyPatch, kind: type[Exception]
) -> None:
    def crash(*_a: Any, **_k: Any) -> int:
        raise kind('an internal detail')

    monkeypatch.setattr('mantis_research.interface.cli.dispatch.dispatch_stage_config', crash)
    with structlog.testing.capture_logs() as logged:
        said = await _refused(assurance='research')
    assert f'unexpected error ({kind.__name__})' in said
    assert 'an internal detail' not in said
    assert any(entry.get('exc_info') for entry in logged)


async def test_a_provider_failure_does_not_carry_the_request_header(
    rooted: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def send(*_a: Any, **_k: Any) -> httpx.Response:
        raise httpx.LocalProtocolError(f"Illegal header value b'{_HEADER}'")

    monkeypatch.setattr(settings, 'OPENROUTER_API_KEY', SecretStr(_KEY))
    monkeypatch.setattr(httpx.AsyncClient, 'send', send)
    said = await _refused(assurance='research', name='bad-header')
    assert 'LocalProtocolError' in said
    assert _KEY not in said

    # Nor does asking how that run went; the record on disk says it in full.
    run_dir = rooted / 'outputs_root' / 'bad-header'
    status = await _status(run_dir)
    assert 'LocalProtocolError' in status['error']
    assert 'run.json' in status['error']
    assert _KEY not in json.dumps(status)
    assert 'Illegal header value' in (run_dir / 'run.json').read_text(encoding='utf-8')


@pytest.mark.parametrize('status', [302, 404])
async def test_an_answer_no_key_check_gives_points_at_the_address(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    async def send(_client: httpx.AsyncClient, request: httpx.Request, **_: Any) -> httpx.Response:
        return httpx.Response(status, text=_HEADER, request=request)

    monkeypatch.setattr(settings, 'OPENROUTER_API_KEY', SecretStr(_KEY))
    monkeypatch.setattr(httpx.AsyncClient, 'send', send)
    said = await _refused(assurance='research')
    assert str(status) in said
    assert 'OPENROUTER_BASE_URL' in said
    assert _KEY not in said


async def test_a_refusal_raised_inside_a_stage_keeps_its_words(
    rooted: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, 'OPENROUTER_API_KEY', None)
    assert 'OPENROUTER_API_KEY not set' in await _refused(assurance='research', name='no-key')
    status = await _status(rooted / 'outputs_root' / 'no-key')
    assert 'OPENROUTER_API_KEY not set' in status['error']


@pytest.mark.parametrize(
    ('agent', 'adapter', 'says'),
    [('claude', claude_cli, 'claude auth login'), ('opencode', opencode_cli, 'opencode --version')],
)
async def test_a_local_agent_that_fails_is_described_without_its_output(
    monkeypatch: pytest.MonkeyPatch, agent: str, adapter: Any, says: str
) -> None:
    def failing(cmd: list[str], **_: Any) -> Any:
        raise subprocess.CalledProcessError(1, cmd, output='', stderr=_HEADER)

    monkeypatch.setattr(settings, 'MANTIS_LOCAL_AGENT', agent)
    monkeypatch.setattr(
        'mantis_research.interface.research_service.require_local_claude_seat',
        require_local_claude_seat,
    )
    monkeypatch.setattr(adapter.shutil, 'which', lambda _: f'/fake/{agent}')
    monkeypatch.setattr(adapter.subprocess, 'run', failing)
    with structlog.testing.capture_logs() as logged:
        said = await _refused(detach=False)
    assert says in said
    assert _KEY not in said
    assert any(_HEADER in str(entry.get('output')) for entry in logged)


async def test_a_failed_sidecar_is_named_without_the_turns_text(
    rooted: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_dir = rooted / 'outputs_root' / 'no-sidecar'
    manifest = {
        'ok': True,
        'question': 'q',
        'assurance': 'fast',
        'outputs_dir': str(run_dir),
        'cost': {},
        'stages': {'openrouter': {'exit_code': 0}, 'synthesis': {'exit_code': 0}},
        'outputs': {'sidecar': str(run_dir / 'none.sidecar.json')},
        'sidecar': {'status': 'failed', 'error': _HEADER},
    }
    monkeypatch.setattr(server, 'run_research', lambda *_a, **_k: manifest)
    said = await _refused(detach=False)
    assert 'the sidecar turn failed' in said
    assert 'run.json' in said
    assert _KEY not in said


def test_the_words_of_a_status_line_are_not_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # httpx logs each answer as `HTTP/1.1 500 <reason>`, and a proxy writes the reason.
    client_log = logging.getLogger('httpx')
    monkeypatch.setattr(client_log, 'level', logging.NOTSET)
    caplog.set_level(logging.INFO)
    configure_logging(force_json=True)
    client_log.info('HTTP Request: GET https://host "HTTP/1.1 500 %s"', _KEY)
    assert _KEY not in caplog.text


def test_the_log_a_plugin_writes_holds_the_traceback(capsys: pytest.CaptureFixture[str]) -> None:
    # The client reads the server's stderr through a pipe, so this is the JSON form.
    configure_logging(force_json=True)
    try:
        raise KeyError('an internal detail')
    except KeyError:
        structlog.get_logger('test').exception('tool call failed')
    captured = capsys.readouterr()
    assert captured.out == ''
    entry = json.loads(captured.err)
    assert 'Traceback' in entry['exception']
    assert 'an internal detail' in entry['exception']
