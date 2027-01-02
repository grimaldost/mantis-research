"""``research_status`` says when the run it reports was a dry run.

A dry run ends as ``finished`` with ``ok`` true and lists paths that do not
exist. The call that made it says ``dry_run``; a caller that polls a detached
dry run, or lists the runs, sees only the status, so the status says it too.
"""

from __future__ import annotations

import json
import threading
from typing import TYPE_CHECKING, Any

import pytest

from mantis_research.interface.mcp.server import research, research_status
from tests.pipeline_fakes import FakePipeline, install_fake_pipeline

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


def _finish_detached_runs() -> None:
    for thread in threading.enumerate():
        if thread.name == 'mantis-research-run':
            thread.join(timeout=30)


@pytest.fixture
def rooted(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Path]:
    for fn in ('state_root', 'outputs_root', 'transcripts_root', 'logs_root'):
        monkeypatch.setattr(f'mantis_research.core.paths.{fn}', lambda fn=fn: tmp_path / fn)
    yield tmp_path
    _finish_detached_runs()


@pytest.fixture
def pipeline(monkeypatch: pytest.MonkeyPatch) -> FakePipeline:
    return install_fake_pipeline(monkeypatch)


async def _run(*, dry_run: bool, detach: bool, name: str = 'b') -> str:
    """Make a run, wait for it to end, and return its directory."""
    result = await research('q', name=name, dry_run=dry_run, detach=detach)
    _finish_detached_runs()
    return result['outputs_dir']


@pytest.mark.parametrize('detach', [True, False], ids=['detached', 'blocking'])
async def test_the_status_of_a_dry_run_says_so(
    pipeline: FakePipeline, rooted: Path, detach: bool
) -> None:
    status = await research_status(await _run(dry_run=True, detach=detach))
    assert status['state'] == 'finished'
    assert status.get('dry_run') is True


@pytest.mark.parametrize('detach', [True, False], ids=['detached', 'blocking'])
async def test_the_status_of_a_real_run_is_not_marked(
    pipeline: FakePipeline, rooted: Path, detach: bool
) -> None:
    status = await research_status(await _run(dry_run=False, detach=detach))
    assert status['state'] == 'finished'
    assert status['ok'] is True
    assert not status.get('dry_run')


async def test_the_listing_marks_only_the_dry_run(pipeline: FakePipeline, rooted: Path) -> None:
    await _run(dry_run=True, detach=False, name='rehearsal')
    await _run(dry_run=False, detach=False, name='real')
    runs = (await research_status())['runs']
    assert {r['batch_name']: bool(r.get('dry_run')) for r in runs} == {
        'rehearsal': True,
        'real': False,
    }


async def test_a_dry_run_resume_is_marked(pipeline: FakePipeline, rooted: Path) -> None:
    run_dir = await _run(dry_run=True, detach=False)
    result = await research('ignored', resume=run_dir, dry_run=True)
    assert result['dry_run'] is True
    assert (await research_status(run_dir)).get('dry_run') is True
    assert pipeline.openrouter.live_calls == 0


async def test_a_dry_run_over_a_real_run_does_not_mark_the_real_one(
    pipeline: FakePipeline, rooted: Path
) -> None:
    run_dir = await _run(dry_run=False, detach=False)
    walked = await research('ignored', resume=run_dir, dry_run=True)
    assert walked['dry_run'] is True
    assert not (await research_status(run_dir)).get('dry_run')
    assert (await research('ignored', resume=run_dir))['dry_run'] is False


async def test_a_real_run_over_a_dry_run_clears_the_mark(
    pipeline: FakePipeline, rooted: Path
) -> None:
    await _run(dry_run=True, detach=False)
    run_dir = await _run(dry_run=False, detach=False)
    status = await research_status(run_dir)
    assert status['ok'] is True
    assert not status.get('dry_run')


@pytest.mark.parametrize('fields', [{}, {'dry_run': False}], ids=['before-the-field', 'real'])
async def test_a_record_that_does_not_say_dry_run_is_not_marked(
    rooted: Path, fields: dict[str, Any]
) -> None:
    run_dir = rooted / 'outputs_root' / 'older'
    run_dir.mkdir(parents=True)
    record = {'batch_name': 'older', 'status': 'complete', 'ok': True, **fields}
    (run_dir / 'run.json').write_text(json.dumps(record), encoding='utf-8')
    assert not (await research_status(str(run_dir))).get('dry_run')
