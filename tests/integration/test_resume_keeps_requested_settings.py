"""A resume runs with the primary brief and the journal the run asked for.

``docs/running-batches.md`` says of a resume that "the question and settings
come from" the run's record. ``primary`` names the brief the synthesis anchors
on and ``journal`` asks for one more turn; a resume that drops them delivers
another synthesis, or no journal, and says nothing about it.

The stages are the real ones on fake adapters. What is checked is what a caller
finds: the first source of the published sidecar, which is the primary brief,
and the journal file.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from mantis_research.core.retry import RetryPolicy
from mantis_research.interface.adapters.claude_cli import ClaudeCliResult
from mantis_research.interface.cli import dispatch
from mantis_research.interface.mcp.server import research
from mantis_research.interface.research_service import resume_research, run_research
from tests.pipeline_fakes import FakePipeline, install_fake_pipeline

if TYPE_CHECKING:
    from mantis_research.core.progress import RunEvent
    from mantis_research.interface.adapters.claude_cli import ClaudeCliOptions

QUESTION = 'Which cache fits a read-heavy workload?'
REQUESTED = ['x-ai', 'anthropic']
#: Not the default, which is the first substrate.
PRIMARY = 'openrouter:anthropic'
DEFAULT_PRIMARY = 'openrouter:x-ai'
_JOURNAL_TARGET = re.compile(r'(\S+-journal\.md)')

#: What a record held before it kept ``primary`` and ``journal``.
_KNOWN_BEFORE = frozenset(
    {
        'question',
        'question_slug',
        'batch_name',
        'assurance',
        'substrates',
        'search_engines',
        'retrieval_overlap',
        'layout',
        'outputs_dir',
        'dry_run',
        'context_dirs',
        'produces_sidecar',
        'stages',
        'outputs',
        'cost',
        'sidecar',
        'ok',
        'status',
        'started_at',
        'finished_at',
        'history',
    }
)


@pytest.fixture
def rooted(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    for fn in ('state_root', 'outputs_root', 'transcripts_root', 'logs_root'):
        monkeypatch.setattr(f'mantis_research.core.paths.{fn}', lambda fn=fn: tmp_path / fn)
    return tmp_path


def _write_journal(prompt: str) -> None:
    target = _JOURNAL_TARGET.search(prompt)
    assert target is not None, 'the journal prompt names no path'
    Path(target.group(1)).write_text('# journal\n', encoding='utf-8')


class Seat:
    """The fake local seat, which also writes the journal and can fail one kind of turn."""

    def __init__(self, pipeline: FakePipeline) -> None:
        self._run = pipeline.claude.run
        self.failing: str | None = None
        self.turns: list[str] = []

    async def __call__(
        self, prompt: str, options: ClaudeCliOptions, *args: Any, **kwargs: Any
    ) -> ClaudeCliResult:
        kind = (options.name or 'journal').split('-')[0]
        self.turns.append(kind)
        if kind == self.failing:
            return ClaudeCliResult(success=False, exit_code=1, duration_s=0.1, error='turn failed')
        if kind == 'journal' and not kwargs.get('dry_run'):
            _write_journal(prompt)
        return await self._run(prompt, options, *args, **kwargs)


@pytest.fixture
def pipeline(monkeypatch: pytest.MonkeyPatch) -> FakePipeline:
    monkeypatch.setattr(RetryPolicy, 'backoff_seconds', lambda *_a, **_k: 0.0)
    return install_fake_pipeline(monkeypatch)


@pytest.fixture
def seat(pipeline: FakePipeline, monkeypatch: pytest.MonkeyPatch) -> Seat:
    scripted = Seat(pipeline)
    monkeypatch.setattr(pipeline.claude, 'run', scripted)
    return scripted


def _ask(rooted: Path, *, primary: str = PRIMARY, journal: bool = True, **extra: Any) -> Path:
    """Start a run named ``b`` and return its directory, whatever became of it."""
    run_research(
        QUESTION,
        assurance='fast',
        substrates=REQUESTED,
        primary=primary,
        journal=journal,
        batch_name='b',
        log_level='CRITICAL',
        **extra,
    )
    return rooted / 'outputs_root' / 'b'


def _resume(run_dir: Path, **extra: Any) -> dict[str, Any]:
    return resume_research(run_dir, log_level='CRITICAL', **extra)


def _anchor(run_dir: Path) -> str:
    """The brief the synthesis anchored on: the sidecar lists it first."""
    (sidecar,) = (run_dir / 'synthesis').glob('*.sidecar.json')
    return json.loads(sidecar.read_text(encoding='utf-8'))['sources'][0]['label']


def _journals(run_dir: Path) -> list[Path]:
    return list((run_dir / 'journals').glob('*-journal.md'))


def _record(run_dir: Path) -> dict[str, Any]:
    return json.loads((run_dir / 'run.json').read_text(encoding='utf-8'))


def _bought(pipeline: FakePipeline) -> list[str]:
    return [model.split('/')[0] for model, dry in pipeline.openrouter.calls if not dry]


class TestAResumeKeepsBothSettings:
    def test_after_the_paid_stage_failed(
        self, rooted: Path, pipeline: FakePipeline, seat: Seat
    ) -> None:
        pipeline.openrouter.failing = {'x-ai'}
        run_dir = _ask(rooted)
        assert _record(run_dir)['ok'] is False
        pipeline.openrouter.failing = set()
        pipeline.openrouter.calls.clear()

        manifest = _resume(run_dir)

        assert manifest['ok'] is True
        assert _bought(pipeline) == ['x-ai']
        assert _anchor(run_dir) == PRIMARY
        assert len(_journals(run_dir)) == 1

    def test_after_the_synthesis_failed(
        self, rooted: Path, pipeline: FakePipeline, seat: Seat
    ) -> None:
        seat.failing = 'synthesis'
        run_dir = _ask(rooted)
        assert _record(run_dir)['ok'] is False
        seat.failing = None
        pipeline.openrouter.calls.clear()

        manifest = _resume(run_dir)

        assert manifest['ok'] is True
        assert _bought(pipeline) == []
        assert _anchor(run_dir) == PRIMARY
        assert len(_journals(run_dir)) == 1

    def test_after_the_sidecar_failed(self, rooted: Path, seat: Seat) -> None:
        seat.failing = 'sidecar'
        run_dir = _ask(rooted)
        assert _record(run_dir)['sidecar']['status'] == 'failed'
        seat.failing = None
        seat.turns.clear()

        manifest = _resume(run_dir)

        assert manifest['sidecar']['status'] == 'ok'
        assert 'synthesis' not in seat.turns
        assert _anchor(run_dir) == PRIMARY
        assert len(_journals(run_dir)) == 1

    def test_after_the_journal_turn_failed(self, rooted: Path, seat: Seat) -> None:
        # Without the setting the resume skips the one turn that was missing and
        # reports a run that is complete.
        seat.failing = 'journal'
        run_dir = _ask(rooted)
        assert _record(run_dir)['ok'] is False
        seat.failing = None
        seat.turns.clear()

        manifest = _resume(run_dir)

        assert manifest['ok'] is True
        assert 'synthesis' not in seat.turns
        assert len(_journals(run_dir)) == 1

    def test_on_a_second_resume(self, rooted: Path, seat: Seat) -> None:
        # The first resume rewrites the record, so it has to write them again.
        seat.failing = 'synthesis'
        run_dir = _ask(rooted)
        assert _resume(run_dir)['ok'] is False
        seat.failing = None

        assert _resume(run_dir)['ok'] is True

        assert _anchor(run_dir) == PRIMARY
        assert len(_journals(run_dir)) == 1

    def test_after_a_stage_raised(
        self, rooted: Path, seat: Seat, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def explode(*_a: Any, **_k: Any) -> int:
            raise OSError('disk full')

        with monkeypatch.context() as patch:
            patch.setattr(dispatch, 'dispatch_stage_config', explode)
            with pytest.raises(OSError, match='disk full'):
                _ask(rooted)
        run_dir = rooted / 'outputs_root' / 'b'
        assert _record(run_dir)['status'] == 'failed'

        assert _resume(run_dir)['ok'] is True

        assert _anchor(run_dir) == PRIMARY
        assert len(_journals(run_dir)) == 1

    def test_after_the_process_died_mid_run(self, rooted: Path, seat: Seat) -> None:
        # A killed process leaves the record it wrote before the first stage.
        first: list[dict[str, Any]] = []

        def keep(event: RunEvent) -> None:
            if event.kind == 'run_named':
                first.append(_record(rooted / 'outputs_root' / 'b'))

        seat.failing = 'synthesis'
        run_dir = _ask(rooted, on_event=keep)
        seat.failing = None
        gone = subprocess.Popen([sys.executable, '-c', ''])
        gone.wait()
        assert first[0]['status'] == 'dispatching'
        abandoned = {**first[0], 'owner_pid': gone.pid}
        (run_dir / 'run.json').write_text(json.dumps(abandoned), encoding='utf-8')

        assert _resume(run_dir)['ok'] is True

        assert _anchor(run_dir) == PRIMARY
        assert len(_journals(run_dir)) == 1

    async def test_through_the_tool(self, rooted: Path, seat: Seat) -> None:
        seat.failing = 'journal'
        first = await research(
            QUESTION,
            substrates=REQUESTED,
            primary=PRIMARY,
            journal=True,
            name='b',
            detach=False,
        )
        assert first['ok'] is False
        seat.failing = None

        result = await research('ignored on a resume', resume=first['outputs_dir'], detach=False)

        assert result['ok'] is True
        assert _anchor(Path(first['outputs_dir'])) == PRIMARY
        assert len(_journals(Path(first['outputs_dir']))) == 1


class TestEachSettingIsKeptByItself:
    @pytest.mark.parametrize(
        ('primary', 'journal', 'anchor', 'journals'),
        [
            (PRIMARY, False, PRIMARY, 0),
            ('', True, DEFAULT_PRIMARY, 1),
            ('', False, DEFAULT_PRIMARY, 0),
        ],
        ids=['primary-only', 'journal-only', 'neither'],
    )
    def test_the_resume_asks_for_exactly_what_the_run_did(
        self,
        rooted: Path,
        seat: Seat,
        primary: str,
        journal: bool,
        anchor: str,
        journals: int,
    ) -> None:
        seat.failing = 'synthesis'
        run_dir = _ask(rooted, primary=primary, journal=journal)
        seat.failing = None

        assert _resume(run_dir)['ok'] is True

        assert _anchor(run_dir) == anchor
        assert len(_journals(run_dir)) == journals


class TestAFinishedRun:
    def test_collecting_it_runs_nothing_and_leaves_the_record(
        self, rooted: Path, pipeline: FakePipeline, seat: Seat
    ) -> None:
        run_dir = _ask(rooted)
        before = (run_dir / 'run.json').read_bytes()
        seat.turns.clear()
        pipeline.openrouter.calls.clear()

        manifest = _resume(run_dir)

        assert manifest['ok'] is True
        assert seat.turns == []
        assert pipeline.openrouter.calls == []
        assert (run_dir / 'run.json').read_bytes() == before
        assert _anchor(run_dir) == PRIMARY
        assert len(_journals(run_dir)) == 1

    def test_a_dry_run_over_it_walks_the_journal_turn_too(self, rooted: Path, seat: Seat) -> None:
        # A dry run walks the run as it would be run, and this one has a journal.
        run_dir = _ask(rooted)
        seat.turns.clear()
        assert _resume(run_dir, dry_run=True)['ok'] is True
        assert 'journal' in seat.turns


class TestARecordWithoutTheSettings:
    """Every record written before the settings were kept: today's defaults apply."""

    @pytest.mark.parametrize('failing', ['research', 'synthesis', 'sidecar'])
    def test_it_still_resumes_with_the_defaults(
        self, rooted: Path, pipeline: FakePipeline, seat: Seat, failing: str
    ) -> None:
        if failing == 'research':
            pipeline.openrouter.failing = {'anthropic'}
        else:
            seat.failing = failing
        run_dir = _ask(rooted, primary='', journal=False)
        kept = {k: v for k, v in _record(run_dir).items() if k in _KNOWN_BEFORE}
        (run_dir / 'run.json').write_text(json.dumps(kept), encoding='utf-8')
        pipeline.openrouter.failing, seat.failing = set(), None

        manifest = _resume(run_dir)

        assert manifest['ok'] is True
        assert manifest['sidecar']['status'] == 'ok'
        assert _anchor(run_dir) == DEFAULT_PRIMARY
        assert _journals(run_dir) == []
