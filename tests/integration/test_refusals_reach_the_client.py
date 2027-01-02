"""The reason a call is refused reaches the agent that made it.

The server explains its refusals: which directory to resume so that briefs are
not bought twice, how to sign the local seat in, which argument is wrong. Since
the SDK's 2.x line, the text of an exception reaches the client only when it is a
``ToolError``; any other one is reported as ``Error executing tool research`` and
nothing else. The tests that call the tool's function directly cannot see this,
so these go through a client.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from mcp.client import Client

from mantis_research.interface.mcp.server import build_server
from mantis_research.interface.research_service import LocalSeatUnavailableError

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(autouse=True)
def rooted(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    for fn in ('state_root', 'outputs_root', 'transcripts_root', 'logs_root'):
        monkeypatch.setattr(f'mantis_research.core.paths.{fn}', lambda fn=fn: tmp_path / fn)
    return tmp_path


async def _refused(**arguments: Any) -> str:
    async with Client(build_server()) as client:
        answer = await client.call_tool('research', {'question': 'q', **arguments})
    assert answer.is_error
    return '\n'.join(getattr(block, 'text', '') for block in answer.content)


async def test_a_run_with_no_sidecar_says_how_to_go_on_without_buying_again(
    rooted: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def synthesis_fails(stage: str, *_a: Any, **_k: Any) -> int:
        return 1 if stage == 'synthesis' else 0

    monkeypatch.setattr(
        'mantis_research.interface.cli.dispatch.dispatch_stage_config', synthesis_fails
    )
    said = await _refused(name='paid-for', detach=False)
    assert 'synthesis' in said
    assert 'resume=' in said
    assert 'paid-for' in said


@pytest.mark.parametrize('detach', [True, False], ids=['detached', 'blocking'])
async def test_a_seat_that_is_not_signed_in_says_so(
    monkeypatch: pytest.MonkeyPatch, detach: bool
) -> None:
    def not_signed_in(**_: Any) -> None:
        raise LocalSeatUnavailableError('sign the seat in and call again')

    monkeypatch.setattr(
        'mantis_research.interface.research_service.require_local_claude_seat', not_signed_in
    )
    assert 'sign the seat in and call again' in await _refused(detach=detach)


async def test_a_bad_argument_is_named() -> None:
    assert 'bogus' in await _refused(assurance='bogus', dry_run=True)


async def test_a_crash_keeps_its_details_to_the_log(monkeypatch: pytest.MonkeyPatch) -> None:
    """Passes today: what the server did not foresee is not written to the client."""

    def crash(*_a: Any, **_k: Any) -> int:
        raise KeyError('an internal detail')

    monkeypatch.setattr('mantis_research.interface.cli.dispatch.dispatch_stage_config', crash)
    assert 'an internal detail' not in await _refused(assurance='research')
