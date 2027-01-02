"""A topic left in flight by a process that is gone is recorded as dead.

``docs/running-batches.md`` promises it: a later run marks such a topic ``dead``,
with a reason naming the vanished owner, and then re-attempts it. Re-attempting
hides the mark, because every unfinished topic is re-attempted whether or not it
was marked, so these cases read the record at the moments the mark is visible:
while the stage is being asked about the topic, and after a run that did not
attempt it.
"""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import pytest

from mantis_research.core.config import load_batch_config
from mantis_research.core.stage import AttemptResult
from mantis_research.core.state import ClaudeResearchState
from mantis_research.interface.orchestrator import Orchestrator

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@pytest.fixture
def dead_pid() -> int:
    """A pid we know is gone, because we watched the process exit."""
    proc = subprocess.Popen([sys.executable, '-c', ''])
    proc.wait()
    return proc.pid


@pytest.fixture
def live_pid() -> Iterator[int]:
    """The pid of another process, alive for the whole test."""
    proc = subprocess.Popen(
        [sys.executable, '-c', 'import sys; sys.stdin.read()'], stdin=subprocess.PIPE
    )
    yield proc.pid
    proc.kill()
    proc.communicate()


@dataclass
class WatchingStage:
    """Succeeds on every topic, and reads each record when asked if it is ready."""

    state_dir: Path
    name: str = 'claude'
    state_subdir: str = 'claude'
    output_subdir: str = 'claude'
    disabled: set[str] = field(default_factory=set)
    #: The record on disk when the orchestrator asked about each topic.
    found: dict[str, dict[str, Any]] = field(default_factory=dict)
    calls: list[str] = field(default_factory=list)

    async def preflight(self) -> None:
        return None

    def is_enabled(self, topic: Any, config: Any) -> bool:
        return topic.id not in self.disabled

    def upstream_ready(self, topic_id: str, slug: str, ctx: Any) -> tuple[bool, str | None]:
        path = self.state_dir / f'{topic_id}.json'
        if path.exists():
            self.found[topic_id] = json.loads(path.read_text(encoding='utf-8'))
        return (True, None)

    async def run_attempt(self, topic: Any, state: Any, ctx: Any) -> AttemptResult:
        self.calls.append(topic.id)
        return AttemptResult.ok(output_bytes=1)


@pytest.fixture
def stage(tmp_path: Path) -> WatchingStage:
    return WatchingStage(state_dir=tmp_path / 'state')


def _leave(stage: WatchingStage, topic_id: str, status: str = 'in_flight', **extra: Any) -> None:
    """Put a topic's record on disk as an earlier run left it."""
    stage.state_dir.mkdir(parents=True, exist_ok=True)
    record = {'id': topic_id, 'slug': f'topic-{topic_id}', 'status': status, **extra}
    (stage.state_dir / f'{topic_id}.json').write_text(json.dumps(record), encoding='utf-8')


def _record(stage: WatchingStage, topic_id: str) -> dict[str, Any]:
    return json.loads((stage.state_dir / f'{topic_id}.json').read_text(encoding='utf-8'))


async def _run(
    stage: WatchingStage,
    tmp_path: Path,
    *,
    topics: int = 1,
    dry_run: bool = False,
    only: list[str] | None = None,
) -> int:
    cfg = load_batch_config(
        {
            'schema_version': 2,
            'batch_name': 'b',
            'runner': {'generic_failure_backoff_minutes': 0, 'rate_limit_backoff_minutes': 0},
            'models': {'claude': {}},
            'topics': [
                {
                    'id': str(i),
                    'slug': f'topic-{i}',
                    'title': f'Topic {i}',
                    'stages': {'claude': {'prompt': 'work'}},
                }
                for i in range(1, topics + 1)
            ],
        }
    )
    return await Orchestrator(
        stage=stage,
        state_class=ClaudeResearchState,
        config=cfg,
        state_dir=stage.state_dir,
        output_dir=tmp_path / 'outputs',
        transcript_dir=tmp_path / 'transcripts',
        dry_run=dry_run,
    ).run(only=only)


class TestATopicWhoseOwnerIsGone:
    async def test_it_is_dead_naming_the_owner_before_it_is_attempted_again(
        self, stage: WatchingStage, tmp_path: Path, dead_pid: int
    ) -> None:
        _leave(stage, '1', owner_pid=dead_pid)

        rc = await _run(stage, tmp_path)

        assert stage.found['1']['status'] == 'dead'
        assert str(dead_pid) in stage.found['1']['last_error']
        # Dead is not done: the work is attempted, and it finishes.
        assert stage.calls == ['1']
        assert rc == 0
        assert _record(stage, '1')['status'] == 'done'

    async def test_a_run_that_does_not_attempt_it_leaves_it_dead_and_fails(
        self, stage: WatchingStage, tmp_path: Path, dead_pid: int
    ) -> None:
        # The stage is switched off for the topic, so nothing overwrites the mark.
        _leave(stage, '1', owner_pid=dead_pid)
        stage.disabled = {'1'}

        rc = await _run(stage, tmp_path)

        assert stage.calls == []
        assert _record(stage, '1')['status'] == 'dead'
        assert str(dead_pid) in _record(stage, '1')['last_error']
        assert rc == 1, 'a topic nobody finished was not reported'

    async def test_a_record_that_names_no_owner_is_dead_with_a_reason(
        self, stage: WatchingStage, tmp_path: Path
    ) -> None:
        # Records written before the owner was kept.
        _leave(stage, '1')
        await _run(stage, tmp_path)
        assert stage.found['1']['status'] == 'dead'
        assert stage.found['1']['last_error']

    async def test_each_abandoned_topic_of_a_batch_is_marked(
        self, stage: WatchingStage, tmp_path: Path, dead_pid: int
    ) -> None:
        _leave(stage, '1', owner_pid=dead_pid)
        _leave(stage, '2', status='done')
        _leave(stage, '3', owner_pid=dead_pid)
        await _run(stage, tmp_path, topics=3)
        assert {t: r['status'] for t, r in stage.found.items()} == {'1': 'dead', '3': 'dead'}
        assert sorted(stage.calls) == ['1', '3']


class TestWhatIsNotAbandoned:
    async def test_a_topic_of_another_live_process_is_not_marked(
        self, stage: WatchingStage, tmp_path: Path, live_pid: int
    ) -> None:
        _leave(stage, '1', owner_pid=live_pid)
        stage.disabled = {'1'}
        await _run(stage, tmp_path)
        assert _record(stage, '1')['status'] == 'in_flight'
        assert _record(stage, '1')['owner_pid'] == live_pid

    @pytest.mark.parametrize('status', ['failed', 'rate_limited', 'blocked_upstream', 'pending'])
    async def test_another_status_keeps_its_own_reason(
        self, stage: WatchingStage, tmp_path: Path, status: str
    ) -> None:
        # `failed` means an attempt ran and lost; calling it dead would hide that.
        _leave(stage, '1', status=status, last_error='the original reason')
        await _run(stage, tmp_path)
        assert stage.found['1']['status'] == status
        assert stage.found['1']['last_error'] == 'the original reason'

    async def test_a_dry_run_marks_nothing(
        self, stage: WatchingStage, tmp_path: Path, dead_pid: int
    ) -> None:
        _leave(stage, '1', owner_pid=dead_pid)
        before = (stage.state_dir / '1.json').read_bytes()
        await _run(stage, tmp_path, dry_run=True)
        assert (stage.state_dir / '1.json').read_bytes() == before

    async def test_a_topic_left_out_of_the_run_is_not_touched(
        self, stage: WatchingStage, tmp_path: Path, dead_pid: int
    ) -> None:
        _leave(stage, '1', owner_pid=dead_pid)
        before = (stage.state_dir / '1.json').read_bytes()
        await _run(stage, tmp_path, topics=2, only=['2'])
        assert (stage.state_dir / '1.json').read_bytes() == before
        assert stage.calls == ['2']
