"""OPEN QUESTION, not a judge yet: collecting a detached dry run starts a real one.

``skills/research/SKILL.md`` says to collect a detached run by polling until it
is ``finished`` and then calling ``research`` with ``resume``. Done to a detached
dry run, that call runs it for real. This case fails today and states the answer
"a resume of a dry run stays a dry run"; the other answers are in the verdicts.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

from mantis_research.interface.mcp.server import research, research_status
from tests.pipeline_fakes import install_fake_pipeline

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def _finish_detached_runs() -> None:
    for thread in threading.enumerate():
        if thread.name == 'mantis-research-run':
            thread.join(timeout=30)


async def test_following_the_skill_over_a_dry_run_buys_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    for fn in ('state_root', 'outputs_root', 'transcripts_root', 'logs_root'):
        monkeypatch.setattr(f'mantis_research.core.paths.{fn}', lambda fn=fn: tmp_path / fn)
    pipeline = install_fake_pipeline(monkeypatch)
    handle = await research('q', dry_run=True, detach=True)
    _finish_detached_runs()
    assert (await research_status(handle['outputs_dir']))['state'] == 'finished'

    result = await research('ignored on a resume', resume=handle['outputs_dir'])
    _finish_detached_runs()

    assert pipeline.openrouter.live_calls == 0, (
        f'{pipeline.openrouter.live_calls} paid calls; the result says dry_run={result["dry_run"]}'
    )
    assert result['dry_run'] is True
