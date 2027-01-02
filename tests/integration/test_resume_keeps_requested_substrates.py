"""A resume asks for the models the run asked for, whoever wrote its record.

A run started with ``substrates=['x-ai', 'anthropic']`` and resumed must never
fall back to the default set: that buys briefs nobody asked for, and it anchors
the synthesis on a brief that does not exist. Releases before the terminal
record carried ``substrates`` left finished records without the list; those
records are still on disk, and every one of them names the models through the
brief paths it lists.

Each case runs twice: over the record written today, and over the same record
reduced to what those releases wrote. The research and synthesis stages are the
real ones on fake adapters, so what is counted is what would have been bought.
"""

from __future__ import annotations

import asyncio
import json
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from mantis_research.core.retry import RetryPolicy
from mantis_research.interface.adapters.claude_cli import ClaudeCliResult
from mantis_research.interface.mcp.server import research, research_status
from mantis_research.interface.research_service import resume_research, run_research
from tests.pipeline_fakes import FakePipeline, install_fake_pipeline

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

QUESTION = 'Which queue fits a bursty workload?'
#: Not the default set, and not in alphabetical order: the first one anchors the
#: synthesis, so a list recovered in another order is a different run.
REQUESTED = ['x-ai', 'anthropic']
DEFAULTS = {'openai', 'deepseek', 'google'}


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
    monkeypatch.setattr(RetryPolicy, 'backoff_seconds', lambda *_a, **_k: 0.0)
    return install_fake_pipeline(monkeypatch)


def _keep(_run_dir: Path) -> None:
    """Leave the record as today's code wrote it."""


def _as_an_older_release_wrote_it(run_dir: Path) -> None:
    """Reduce a terminal record to the fields written before it kept the list."""
    path = run_dir / 'run.json'
    record: dict[str, Any] = json.loads(path.read_text(encoding='utf-8'))
    kept = (
        'question',
        'question_slug',
        'batch_name',
        'assurance',
        'layout',
        'outputs_dir',
        'dry_run',
        'produces_sidecar',
        'outputs',
        'cost',
        'sidecar',
        'ok',
        'status',
        'finished_at',
        'history',
    )
    old = {key: record[key] for key in kept}
    old['stages'] = {s: {'exit_code': e['exit_code']} for s, e in record['stages'].items()}
    # Those releases listed both paths whether or not the synthesis stage ran.
    stem = Path(record['outputs']['briefs'][0]).parent.name
    synthesis = run_dir / 'synthesis'
    old['outputs'].setdefault('synthesis', str(synthesis / f'{stem}.md'))
    old['outputs'].setdefault('sidecar', str(synthesis / f'{stem}.sidecar.json'))
    path.write_text(json.dumps(old, indent=2), encoding='utf-8')


@pytest.fixture(params=[_keep, _as_an_older_release_wrote_it], ids=['today', 'older-release'])
def record_as(request: pytest.FixtureRequest) -> Callable[[Path], None]:
    """Turns a finished run's record into the one the resume will read."""
    return request.param


def _bought(pipeline: FakePipeline) -> list[str]:
    """The vendor of every paid call, in order."""
    return [model.split('/')[0] for model, dry in pipeline.openrouter.calls if not dry]


def _forget(pipeline: FakePipeline) -> None:
    pipeline.openrouter.calls.clear()
    pipeline.claude.spawns.clear()


def _seat_turns(pipeline: FakePipeline) -> list[str]:
    return [(options.name or '').rsplit('-topic-')[0] for options, dry in pipeline.claude.spawns]


def _briefs(result: dict[str, Any]) -> list[str]:
    return [Path(p).stem for p in result['outputs']['briefs']]


def _all_on_disk(result: dict[str, Any]) -> bool:
    return all(Path(p).is_file() for p in result['outputs']['briefs'])


def _run(batch: str, *, assurance: str = 'fast', substrates: list[str] | None = None) -> Path:
    manifest = run_research(
        QUESTION,
        assurance=assurance,
        substrates=REQUESTED if substrates is None else substrates,
        batch_name=batch,
        log_level='CRITICAL',
    )
    return Path(manifest['outputs_dir'])


def _run_with_a_failing_seat_turn(
    monkeypatch: pytest.MonkeyPatch, pipeline: FakePipeline, batch: str, *, turn: str
) -> Path:
    """Run with one kind of local-seat turn (``synthesis`` or ``sidecar``) failing."""
    working = pipeline.claude.run

    async def failing(prompt: str, options: Any, *args: Any, **kwargs: Any) -> ClaudeCliResult:
        if (options.name or '').startswith(f'{turn}-topic'):
            return ClaudeCliResult(success=False, exit_code=1, duration_s=0.1, error='turn failed')
        return await working(prompt, options, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(pipeline.claude, 'run', failing)
        return _run(batch)


class TestAResumeAfterThePaidStageFailed:
    @pytest.fixture
    def run_dir(self, rooted: Path, pipeline: FakePipeline) -> Path:
        pipeline.openrouter.failing = {'anthropic'}
        run_dir = _run('research-failed')
        assert json.loads((run_dir / 'run.json').read_text(encoding='utf-8'))['ok'] is False
        pipeline.openrouter.failing = set()
        _forget(pipeline)
        return run_dir

    def test_only_the_missing_requested_brief_is_bought(
        self, run_dir: Path, pipeline: FakePipeline, record_as: Callable[[Path], None]
    ) -> None:
        record_as(run_dir)

        manifest = resume_research(run_dir, log_level='CRITICAL')

        assert _bought(pipeline) == ['anthropic']
        assert _briefs(manifest) == REQUESTED
        assert _all_on_disk(manifest)
        assert manifest['ok'] is True

    def test_the_engines_reported_are_those_of_the_requested_models(
        self, run_dir: Path, record_as: Callable[[Path], None]
    ) -> None:
        record_as(run_dir)
        manifest = resume_research(run_dir, log_level='CRITICAL')
        assert list(manifest['search_engines']) == REQUESTED

    def test_a_second_resume_still_asks_for_the_same_models(
        self, run_dir: Path, pipeline: FakePipeline, record_as: Callable[[Path], None]
    ) -> None:
        record_as(run_dir)
        pipeline.openrouter.failing = {'anthropic'}
        assert resume_research(run_dir, log_level='CRITICAL')['ok'] is False
        pipeline.openrouter.failing = set()

        manifest = resume_research(run_dir, log_level='CRITICAL')

        assert set(_bought(pipeline)) == {'anthropic'}
        assert _briefs(manifest) == REQUESTED
        assert manifest['ok'] is True

    def test_a_dry_run_resume_names_the_requested_models_and_writes_nothing(
        self, run_dir: Path, pipeline: FakePipeline, record_as: Callable[[Path], None]
    ) -> None:
        record_as(run_dir)
        before = (run_dir / 'run.json').read_bytes()

        manifest = resume_research(run_dir, dry_run=True, log_level='CRITICAL')

        assert _briefs(manifest) == REQUESTED
        assert _bought(pipeline) == []
        assert (run_dir / 'run.json').read_bytes() == before


class TestAResumeAfterTheSynthesisFailed:
    def test_the_synthesis_runs_over_the_briefs_already_bought(
        self,
        rooted: Path,
        pipeline: FakePipeline,
        monkeypatch: pytest.MonkeyPatch,
        record_as: Callable[[Path], None],
    ) -> None:
        run_dir = _run_with_a_failing_seat_turn(monkeypatch, pipeline, 'b', turn='synthesis')
        record_as(run_dir)
        _forget(pipeline)

        manifest = resume_research(run_dir, log_level='CRITICAL')

        assert manifest['stages']['synthesis']['exit_code'] == 0, manifest['stages']
        assert manifest['ok'] is True
        assert _bought(pipeline) == []
        assert _briefs(manifest) == REQUESTED
        # The first model asked for is the one the synthesis anchors on.
        sidecar = json.loads(Path(manifest['outputs']['sidecar']).read_text(encoding='utf-8'))
        assert [s['label'] for s in sidecar['sources']] == [f'openrouter:{v}' for v in REQUESTED]

    async def test_the_tool_returns_the_answer(
        self,
        rooted: Path,
        pipeline: FakePipeline,
        monkeypatch: pytest.MonkeyPatch,
        record_as: Callable[[Path], None],
    ) -> None:
        run_dir = await asyncio.to_thread(
            _run_with_a_failing_seat_turn, monkeypatch, pipeline, 'b', turn='synthesis'
        )
        record_as(run_dir)
        _forget(pipeline)

        result = await research('ignored on a resume', resume=str(run_dir), detach=False)

        assert [c['id'] for c in result['claims']] == ['c1']
        assert _briefs(result) == REQUESTED
        assert _bought(pipeline) == []


class TestAResumeAfterTheSidecarFailed:
    def test_only_the_sidecar_turn_runs_again(
        self,
        rooted: Path,
        pipeline: FakePipeline,
        monkeypatch: pytest.MonkeyPatch,
        record_as: Callable[[Path], None],
    ) -> None:
        run_dir = _run_with_a_failing_seat_turn(monkeypatch, pipeline, 'b', turn='sidecar')
        record_as(run_dir)
        _forget(pipeline)

        manifest = resume_research(run_dir, log_level='CRITICAL')

        assert manifest['sidecar']['status'] == 'ok', manifest['stages']
        assert _seat_turns(pipeline) == ['sidecar']
        assert _bought(pipeline) == []
        assert _briefs(manifest) == REQUESTED


class TestAResumeOfAFinishedRun:
    """Works today for both kinds of record, and has to keep working."""

    def test_it_collects_what_was_bought_and_touches_nothing(
        self, rooted: Path, pipeline: FakePipeline, record_as: Callable[[Path], None]
    ) -> None:
        run_dir = _run('finished')
        record_as(run_dir)
        before = (run_dir / 'run.json').read_bytes()
        _forget(pipeline)

        manifest = resume_research(run_dir, log_level='CRITICAL')

        assert _briefs(manifest) == REQUESTED
        assert _all_on_disk(manifest)
        assert pipeline.openrouter.calls == []
        assert pipeline.claude.spawns == []
        assert (run_dir / 'run.json').read_bytes() == before

    async def test_detach_poll_collect_lists_only_briefs_that_exist(
        self, rooted: Path, pipeline: FakePipeline
    ) -> None:
        handle = await research(QUESTION, substrates=REQUESTED, detach=True)
        for thread in threading.enumerate():
            if thread.name == 'mantis-research-run':
                thread.join(timeout=30)
        assert (await research_status(handle['outputs_dir']))['state'] == 'finished'

        result = await research('ignored on a resume', resume=handle['outputs_dir'])

        assert _briefs(result) == REQUESTED
        assert _all_on_disk(result)
        assert set(_bought(pipeline)) == set(REQUESTED)


class TestARunThatAskedForTheDefaults:
    """The default set is right only when it is what the run asked for."""

    def test_its_resume_asks_for_the_defaults_again(
        self, rooted: Path, pipeline: FakePipeline, record_as: Callable[[Path], None]
    ) -> None:
        pipeline.openrouter.failing = {'google', 'gemini'}
        manifest = run_research(
            QUESTION, assurance='research', batch_name='defaults', log_level='CRITICAL'
        )
        assert manifest['ok'] is False
        run_dir = Path(manifest['outputs_dir'])
        record_as(run_dir)
        pipeline.openrouter.failing = set()
        _forget(pipeline)

        resumed = resume_research(run_dir, log_level='CRITICAL')

        assert set(_briefs(resumed)) == DEFAULTS
        assert _bought(pipeline) == ['google']
        assert resumed['ok'] is True


class TestARunThatEndedOnAnException:
    """That record always carried the list; it works today and has to keep working."""

    def test_its_resume_asks_for_the_requested_models(
        self, rooted: Path, pipeline: FakePipeline, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mantis_research.interface.cli import dispatch

        def explode(*_a: Any, **_k: Any) -> int:
            raise OSError('disk full')

        with monkeypatch.context() as patch:
            patch.setattr(dispatch, 'dispatch_stage_config', explode)
            with pytest.raises(OSError, match='disk full'):
                _run('died')

        manifest = resume_research(rooted / 'outputs_root' / 'died', log_level='CRITICAL')

        assert _bought(pipeline) == REQUESTED
        assert _briefs(manifest) == REQUESTED
