"""The ``research`` tool says when its result is a dry run's.

``skills/research/SKILL.md`` tells the agent that a dry run's result carries
``"dry_run": true`` and that none of the paths under ``outputs`` exist. Without
the mark, a dry run reads as a finished run.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from mantis_research.interface.mcp.server import research
from tests.pipeline_fakes import FakePipeline, install_fake_pipeline

if TYPE_CHECKING:
    from collections.abc import Iterator


@pytest.fixture
def rooted(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Path]:
    for fn in ('state_root', 'outputs_root', 'transcripts_root', 'logs_root'):
        monkeypatch.setattr(f'mantis_research.core.paths.{fn}', lambda fn=fn: tmp_path / fn)
    yield tmp_path
    for thread in threading.enumerate():
        if thread.name == 'mantis-research-run':
            thread.join(timeout=30)


@pytest.fixture
def pipeline(monkeypatch: pytest.MonkeyPatch) -> FakePipeline:
    return install_fake_pipeline(monkeypatch)


def _listed(result: dict[str, Any]) -> list[Path]:
    outputs = result['outputs']
    single = [outputs[key] for key in ('synthesis', 'sidecar') if key in outputs]
    return [Path(p) for p in [*outputs['briefs'], *single]]


@pytest.mark.parametrize('assurance', ['research', 'fast'])
async def test_a_dry_run_says_so_and_none_of_its_paths_exist(
    pipeline: FakePipeline, rooted: Path, assurance: str
) -> None:
    result = await research('q', assurance=assurance, dry_run=True)
    assert result['dry_run'] is True
    assert _listed(result)
    assert not any(path.exists() for path in _listed(result))
    assert pipeline.openrouter.live_calls == 0


@pytest.mark.parametrize('assurance', ['research', 'fast'])
async def test_a_real_run_says_it_is_not_one_and_its_paths_exist(
    pipeline: FakePipeline, rooted: Path, assurance: str
) -> None:
    result = await research('q', assurance=assurance, detach=False)
    assert result['dry_run'] is False
    assert all(path.is_file() for path in _listed(result))


async def test_a_dry_run_resume_of_a_finished_run_says_so(
    pipeline: FakePipeline, rooted: Path
) -> None:
    done = await research('q', assurance='fast', detach=False)
    walked = await research('ignored', resume=done['outputs_dir'], dry_run=True)
    assert walked['dry_run'] is True
    collected = await research('ignored', resume=done['outputs_dir'])
    assert collected['dry_run'] is False


async def test_the_handle_of_a_detached_dry_run_says_so(
    pipeline: FakePipeline, rooted: Path
) -> None:
    handle = await research('q', assurance='fast', dry_run=True, detach=True)
    assert handle['dry_run'] is True
