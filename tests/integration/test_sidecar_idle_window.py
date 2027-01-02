"""Every turn of the synthesis stage runs under the run's own idle window.

``runner.child_idle_timeout_minutes`` says how long a local-seat child may stay
silent before it is killed; ``null`` switches the watchdog off. The synthesis
and journal turns follow it. The sidecar turn has to as well: a sidecar that
thinks for longer than ten minutes must survive a run that allows sixty, and a
run that allows one minute must not wait ten.

The stage and the Claude adapter are the real ones. Only the child process is
replaced, by one that stays silent for a scripted time and is killed when the
window it was given is shorter than that, which is what the real runner does.
"""

from __future__ import annotations

import asyncio
import functools
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from mantis_research.core import paths
from mantis_research.core.config import load_batch_config
from mantis_research.core.state import SynthesisState
from mantis_research.interface.adapters import claude_cli
from mantis_research.interface.adapters._subprocess import StreamResult
from mantis_research.interface.adapters.claude_cli import ClaudeCliAdapter
from mantis_research.interface.orchestrator import Orchestrator
from mantis_research.interface.stages.synthesis import SynthesisStage
from tests.pipeline_fakes import SIDECAR_DRAFT

if TYPE_CHECKING:
    from collections.abc import Sequence

MINUTE = 60.0
_SIDECAR_TARGET = re.compile(r'(\S+\.sidecar(?:\.draft)?\.json)')


@pytest.fixture
def rooted(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    for fn in ('state_root', 'outputs_root', 'transcripts_root', 'logs_root'):
        monkeypatch.setattr(f'mantis_research.core.paths.{fn}', lambda fn=fn: tmp_path / fn)
    for vendor in ('openai', 'deepseek'):
        _write(tmp_path / 'outputs_root' / 'b' / 'openrouter' / '01-t' / f'{vendor}.md', vendor)
    return tmp_path


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


@dataclass
class Turn:
    """One child the adapter started, and what it was started under."""

    kind: str
    window_s: float | None
    seat_held_by: str | None


@dataclass
class ScriptedChild:
    """Stands in for the streaming runner, with a silence scripted per turn."""

    run_root: Path
    #: Seconds each kind of turn says nothing before it writes its file.
    silent_s: dict[str, float] = field(default_factory=dict)
    #: What each sidecar turn writes, in order; the last one repeats.
    drafts: list[str] = field(default_factory=lambda: [SIDECAR_DRAFT])
    turns: list[Turn] = field(default_factory=list)

    async def __call__(
        self,
        cmd: Sequence[str],
        transcript: Any,
        *,
        idle_timeout_s: float | None = None,
        **_: Any,
    ) -> StreamResult:
        prompt = cmd[-1]
        name = cmd[cmd.index('--name') + 1] if '--name' in cmd else ''
        kind = next((k for k in ('sidecar', 'synthesis') if name.startswith(k)), 'journal')
        self.turns.append(Turn(kind, idle_timeout_s, _seat_holder()))
        if idle_timeout_s is not None and self.silent_s.get(kind, 0.0) >= idle_timeout_s:
            return StreamResult(exit_code=1, output='', timed_out=True)
        if kind == 'sidecar':
            target = _SIDECAR_TARGET.search(prompt)
            assert target is not None, 'the sidecar prompt names no path'
            asked = self.count('sidecar')
            _write(Path(target.group(1)), self.drafts[min(asked, len(self.drafts)) - 1])
        elif kind == 'synthesis':
            _write(self.run_root / 'synthesis' / '01-t.md', '# synthesis\n')
        else:
            _write(self.run_root / 'journals' / '01-t-journal.md', '# journal\n')
        return StreamResult(exit_code=0, output='')

    def count(self, kind: str) -> int:
        return sum(t.kind == kind for t in self.turns)


def _seat_holder() -> str | None:
    try:
        return json.loads(paths.seat_lock_path().read_text(encoding='utf-8'))['owner']
    except (OSError, ValueError, KeyError):
        return None


@pytest.fixture
def child(rooted: Path, monkeypatch: pytest.MonkeyPatch) -> ScriptedChild:
    scripted = ScriptedChild(run_root=rooted / 'outputs_root' / 'b')
    monkeypatch.setattr(claude_cli, 'run_streaming', scripted)
    return scripted


@dataclass
class Outcome:
    exit_code: int
    state: dict[str, Any]
    synthesis: Path
    sidecar: Path


async def _synthesise(rooted: Path, *, journal: bool = False, **runner: Any) -> Outcome:
    """Run the synthesis stage over two briefs, with ``runner`` as the config says it."""
    cfg = load_batch_config(
        {
            'schema_version': 2,
            'batch_name': 'b',
            'runner': {'layout': 'batch', 'max_retries_per_stage': 0, **runner},
            'models': {'claude': {}, 'primary': 'openrouter:openai'},
            'topics': [
                {
                    'id': '1',
                    'slug': 't',
                    'title': 'Which queue?',
                    'stages': {'claude': {'prompt': ''}, 'journal': {'enabled': journal}},
                }
            ],
        }
    )
    state_dir = rooted / 'state_root' / 'b' / 'synthesis'
    out = rooted / 'outputs_root' / 'b' / 'synthesis'
    rc = await Orchestrator(
        stage=SynthesisStage(ClaudeCliAdapter(binary='/fake/claude')),
        state_class=SynthesisState,
        config=cfg,
        state_dir=state_dir,
        output_dir=out,
        transcript_dir=rooted / 'transcripts_root' / 'b',
    ).run()
    return Outcome(
        exit_code=rc,
        state=json.loads((state_dir / '1.json').read_text(encoding='utf-8')),
        synthesis=out / '01-t.md',
        sidecar=out / '01-t.sidecar.json',
    )


class TestTheSidecarTurnFollowsTheConfiguredWindow:
    @pytest.mark.parametrize('minutes', [None, 60], ids=['watchdog-off', 'sixty-minutes'])
    async def test_a_sidecar_silent_for_twenty_minutes_survives_a_longer_window(
        self, rooted: Path, child: ScriptedChild, minutes: float | None
    ) -> None:
        child.silent_s['sidecar'] = 20 * MINUTE

        outcome = await _synthesise(rooted, child_idle_timeout_minutes=minutes)

        assert outcome.sidecar.is_file(), outcome.state['sidecar_error']
        assert outcome.state['sidecar_status'] == 'ok'
        assert child.count('sidecar') == 1

    async def test_a_sidecar_silent_past_a_shorter_window_is_killed(
        self, rooted: Path, child: ScriptedChild
    ) -> None:
        child.silent_s['sidecar'] = 5 * MINUTE

        outcome = await _synthesise(rooted, child_idle_timeout_minutes=1)

        assert outcome.state['sidecar_status'] == 'failed'
        assert outcome.state['sidecar_error']
        assert not outcome.sidecar.exists()

    @pytest.mark.parametrize('minutes', [None, 2, 60], ids=['off', 'two', 'sixty'])
    async def test_every_turn_of_the_stage_runs_under_one_window(
        self, rooted: Path, child: ScriptedChild, minutes: float | None
    ) -> None:
        # The first draft is refused, so the re-ask is one of the turns.
        child.drafts = ['{"sidecar_version": 99}', SIDECAR_DRAFT]

        await _synthesise(rooted, journal=True, child_idle_timeout_minutes=minutes)

        assert [t.kind for t in child.turns] == ['synthesis', 'sidecar', 'sidecar', 'journal']
        expected = None if minutes is None else minutes * MINUTE
        assert [t.window_s for t in child.turns] == [expected] * 4


class TestTheDefaultWindowStillApplies:
    """Ten minutes when nothing is configured."""

    async def test_a_sidecar_silent_past_ten_minutes_is_killed_and_the_synthesis_kept(
        self, rooted: Path, child: ScriptedChild
    ) -> None:
        child.silent_s['sidecar'] = 20 * MINUTE

        outcome = await _synthesise(rooted)

        assert outcome.state['sidecar_status'] == 'failed'
        assert not outcome.sidecar.exists()
        # A failed sidecar never retracts the document it was read from.
        assert outcome.synthesis.is_file()
        assert outcome.exit_code == 0

    async def test_a_sidecar_silent_for_five_minutes_is_left_to_finish(
        self, rooted: Path, child: ScriptedChild
    ) -> None:
        child.silent_s['sidecar'] = 5 * MINUTE
        outcome = await _synthesise(rooted)
        assert outcome.state['sidecar_status'] == 'ok'

    async def test_a_mute_synthesis_turn_is_still_killed_by_the_configured_window(
        self, rooted: Path, child: ScriptedChild
    ) -> None:
        child.silent_s['synthesis'] = 5 * MINUTE
        outcome = await _synthesise(rooted, child_idle_timeout_minutes=1)
        assert outcome.exit_code == 1
        assert outcome.state['status'] == 'failed'
        assert child.count('sidecar') == 0


class TestTheSidecarTurnHoldsTheSeat:
    """No Claude turn runs without the seat."""

    async def test_every_turn_runs_while_this_run_holds_the_seat(
        self, rooted: Path, child: ScriptedChild
    ) -> None:
        await _synthesise(rooted, journal=True)
        assert [t.kind for t in child.turns] == ['synthesis', 'sidecar', 'journal']
        assert all((t.seat_held_by or '').startswith('b/') for t in child.turns)
        assert _seat_holder() is None

    async def test_the_sidecar_waits_while_another_run_holds_the_seat(
        self, rooted: Path, child: ScriptedChild, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The wait polls every five seconds; the test does not need to.
        monkeypatch.setattr(
            claude_cli,
            'async_seat_lock',
            functools.partial(claude_cli.async_seat_lock, poll_seconds=0.01),
        )
        lock = paths.seat_lock_path()
        taken = asyncio.Event()

        async def another_run_takes_the_seat(cmd: Any, tx: Any, **kw: Any) -> StreamResult:
            result = await child(cmd, tx, **kw)
            if child.turns[-1].kind == 'synthesis':
                held = {'pid': os.getpid(), 'owner': 'other-run/synthesis:1', 'at': 'now'}
                lock.write_text(json.dumps(held), encoding='utf-8')
                taken.set()
            return result

        monkeypatch.setattr(claude_cli, 'run_streaming', another_run_takes_the_seat)
        task = asyncio.create_task(_synthesise(rooted))
        await asyncio.wait_for(taken.wait(), timeout=20)
        await asyncio.sleep(0.3)
        assert child.count('sidecar') == 0, 'the sidecar ran beside another run'

        lock.unlink()
        outcome = await asyncio.wait_for(task, timeout=20)
        assert outcome.state['sidecar_status'] == 'ok'
