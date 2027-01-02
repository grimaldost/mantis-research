"""An argument the server does not know is refused by name, before anything runs.

``dryrun=true`` for ``dry_run`` was dropped in silence, so a call meant to cost
nothing bought the research. The SDK ignores what a tool's signature does not
name, and only a call through a client shows it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from mcp.client import Client

from mantis_research.interface.mcp.server import build_server

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(autouse=True)
def acted(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[str]:
    """Everything a call did past its arguments: a seat check, a stage."""
    for fn in ('state_root', 'outputs_root', 'transcripts_root', 'logs_root'):
        monkeypatch.setattr(f'mantis_research.core.paths.{fn}', lambda fn=fn: tmp_path / fn)
    did: list[str] = []

    def stage(name: str, *_a: Any, **_k: Any) -> int:
        did.append(f'stage {name}')
        return 1

    monkeypatch.setattr('mantis_research.interface.cli.dispatch.dispatch_stage_config', stage)
    monkeypatch.setattr(
        'mantis_research.interface.research_service.require_local_claude_seat',
        lambda **_: did.append('seat'),
    )
    return did


def _written(folder: Path) -> list[Path]:
    return list(folder.rglob('*'))


async def _call(tool: str, **arguments: Any) -> tuple[bool, str]:
    async with Client(build_server()) as client:
        answer = await client.call_tool(tool, arguments)
    return bool(answer.is_error), '\n'.join(getattr(b, 'text', '') for b in answer.content)


@pytest.mark.parametrize('more', [{}, {'detach': False}, {'assurance': 'research'}], ids=str)
@pytest.mark.parametrize(
    ('wrong', 'value', 'meant'),
    [
        ('dryrun', True, 'dry_run'),
        ('dry-run', True, 'dry_run'),
        ('dryRun', True, 'dry_run'),
        ('substrate', ['openai'], 'substrates'),
        ('context_dir', ['.'], 'context_dirs'),
    ],
)
async def test_a_misspelt_argument_buys_nothing_and_is_named(
    acted: list[str], tmp_path: Path, more: dict[str, Any], wrong: str, value: Any, meant: str
) -> None:
    refused, said = await _call('research', question='q', **{wrong: value}, **more)
    assert refused, said
    assert repr(wrong) in said
    assert repr(meant) in said
    assert acted == []
    assert _written(tmp_path) == [], 'a refused call leaves nothing on disk'


async def test_an_argument_like_no_other_is_named_too(acted: list[str]) -> None:
    refused, said = await _call('research', question='q', max_usd=5)
    assert refused, said
    assert repr('max_usd') in said
    assert acted == []


async def test_every_unknown_argument_is_named_at_once(acted: list[str]) -> None:
    refused, said = await _call('research', question='q', dryrun=True, budget=5)
    assert refused, said
    assert repr('dryrun') in said
    assert repr('budget') in said
    assert acted == []


async def test_the_value_of_an_unknown_argument_is_not_repeated() -> None:
    """A caller may have put a key in the wrong place."""
    refused, said = await _call('research', question='q', api_key='sk-TEST-NOT-A-KEY')
    assert refused, said
    assert repr('api_key') in said
    assert 'sk-TEST-NOT-A-KEY' not in said


async def test_what_the_sdk_passes_in_is_not_an_argument(acted: list[str]) -> None:
    refused, said = await _call('research', question='q', ctx='mine')
    assert refused, said
    assert repr('ctx') in said
    assert acted == []


async def test_the_status_tool_refuses_one_as_well() -> None:
    """Dropped, it would list every run as if none had been asked for."""
    refused, said = await _call('research_status', output_dir='somewhere')
    assert refused, said
    assert repr('output_dir') in said
    assert repr('outputs_dir') in said


@pytest.mark.parametrize('tool', ['research', 'research_status'])
async def test_the_schema_says_so_to_a_client_that_checks_first(tool: str) -> None:
    async with Client(build_server()) as client:
        listed = {t.name: t for t in (await client.list_tools()).tools}
    assert listed[tool].input_schema.get('additionalProperties') is False


class TestWhatGoesOnWorking:
    """These pass before the change and must go on passing."""

    async def test_a_dry_run_spelt_right(self) -> None:
        refused, said = await _call('research', question='q', dry_run=True, detach=False)
        assert not refused, said
        assert '"dry_run": true' in said

    async def test_every_argument_the_schema_offers(self, tmp_path: Path) -> None:
        refused, said = await _call(
            'research',
            question='q',
            assurance='research',
            substrates=['openai'],
            primary='',
            journal=False,
            name='n',
            dry_run=True,
            resume='',
            detach=False,
            context_dirs=[str(tmp_path)],
        )
        assert not refused, said

    async def test_a_missing_question_is_still_what_is_reported(self) -> None:
        refused, said = await _call('research', dry_run=True)
        assert refused
        assert 'question' in said

    async def test_the_status_tool_with_no_argument_lists(self) -> None:
        refused, said = await _call('research_status')
        assert not refused, said
        assert '"runs"' in said
