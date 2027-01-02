"""A resume never picks the models itself.

A run record names the models it asked for, in ``substrates`` or, in older
records, through the brief paths it lists. One that names them in neither place
is damaged, and resuming it with the default set would buy briefs nobody asked
for. It is refused, before any provider is called, with a message that says what
is missing.
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from typing import TYPE_CHECKING, Any

import pytest

from mantis_research.interface.mcp.server import research
from mantis_research.interface.research_service import resume_research
from tests.pipeline_fakes import FakePipeline, install_fake_pipeline

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

#: What the message has to name: the missing field, or what it holds.
MISSING = r'(?i)substrate'


@pytest.fixture
def rooted(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Path]:
    for fn in ('state_root', 'outputs_root', 'transcripts_root', 'logs_root'):
        monkeypatch.setattr(f'mantis_research.core.paths.{fn}', lambda fn=fn: tmp_path / fn)
    yield tmp_path
    # A run that was not refused is finished here, while the fakes still apply.
    for thread in threading.enumerate():
        if thread.name == 'mantis-research-run':
            thread.join(timeout=30)


@pytest.fixture
def pipeline(monkeypatch: pytest.MonkeyPatch) -> FakePipeline:
    return install_fake_pipeline(monkeypatch)


def _leave(rooted: Path, **fields: Any) -> Path:
    run_dir = rooted / 'outputs_root' / 'damaged'
    run_dir.mkdir(parents=True)
    record = {
        'question': 'Which index fits?',
        'question_slug': 'which-index-fits',
        'batch_name': 'damaged',
        'assurance': 'fast',
        'layout': 'batch',
        'outputs_dir': str(run_dir),
        'dry_run': False,
        'status': 'complete',
        'ok': False,
        'stages': {'openrouter': {'exit_code': 1}},
        **fields,
    }
    (run_dir / 'run.json').write_text(json.dumps(record), encoding='utf-8')
    return run_dir


def _dead_pid() -> int:
    proc = subprocess.Popen([sys.executable, '-c', ''])
    proc.wait()
    return proc.pid


#: Every way a record can name no model, over the states a resume re-enters.
NAMELESS: dict[str, dict[str, Any]] = {
    'no-field-at-all': {},
    'no-briefs-listed': {'outputs': {}},
    'both-empty': {'substrates': [], 'outputs': {'briefs': []}},
    'null': {'substrates': None, 'outputs': None},
    'ended-on-an-exception': {'status': 'failed', 'stages': {}},
    'says-it-finished': {'ok': True, 'stages': {'openrouter': {'exit_code': 0}}},
}


@pytest.mark.parametrize('fields', NAMELESS.values(), ids=NAMELESS.keys())
def test_it_is_refused_and_nothing_is_called_or_written(
    rooted: Path, pipeline: FakePipeline, fields: dict[str, Any]
) -> None:
    run_dir = _leave(rooted, **fields)
    before = (run_dir / 'run.json').read_bytes()

    with pytest.raises(ValueError, match=MISSING):
        resume_research(run_dir, log_level='CRITICAL')

    assert pipeline.openrouter.calls == []
    assert pipeline.claude.spawns == []
    assert (run_dir / 'run.json').read_bytes() == before


def test_an_abandoned_run_is_refused_the_same_way(rooted: Path, pipeline: FakePipeline) -> None:
    run_dir = _leave(rooted, status='dispatching', owner_pid=_dead_pid())
    with pytest.raises(ValueError, match=MISSING):
        resume_research(run_dir, log_level='CRITICAL')
    assert pipeline.openrouter.calls == []


@pytest.mark.parametrize('detach', [None, False, True])
async def test_the_tool_passes_the_refusal_on(
    rooted: Path, pipeline: FakePipeline, detach: bool | None
) -> None:
    # Detached or not, the caller hears it: a handle would be polled for nothing.
    run_dir = _leave(rooted)
    with pytest.raises(ValueError, match=MISSING):
        await research('ignored on a resume', resume=str(run_dir), detach=detach)
    assert pipeline.openrouter.calls == []


@pytest.mark.parametrize(
    'fields',
    [
        {'substrates': ['x-ai', 'anthropic']},
        {'outputs': {'briefs': ['/elsewhere/01-q/x-ai.md', '/elsewhere/01-q/anthropic.md']}},
    ],
    ids=['by-field', 'by-brief-paths'],
)
def test_one_place_that_names_them_is_enough(
    rooted: Path, pipeline: FakePipeline, fields: dict[str, Any]
) -> None:
    manifest = resume_research(_leave(rooted, **fields), log_level='CRITICAL')
    assert manifest['ok'] is True
    assert [m.split('/')[0] for m, _ in pipeline.openrouter.calls] == ['x-ai', 'anthropic']
