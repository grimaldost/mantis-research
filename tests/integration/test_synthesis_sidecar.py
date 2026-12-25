"""Sidecar emission in the synthesis stage (spec 0001 §14 / ADR-0003).

A scripted fake adapter distinguishes turns by ``options.name`` (the brief turn
is ``synthesis-topic-*``, the sidecar turn ``sidecar-topic-*``, the journal turn
carries no name) and writes the files each turn is expected to produce. Runs
non-dry-run so the sidecar sub-loop actually fires; briefs live under a batch
layout with ``outputs_root`` redirected to tmp.

The sidecar turn writes wherever its prompt points, which since ADR-0011 is a
draft path the runner publishes from — so the fake follows the runner rather
than a path this module hard-codes. Whether a failed sidecar fails the attempt
is that ADR's own subject and lives in ``test_sidecar_outcome.py``; this module
stays on what the sidecar *contains*.
"""

from __future__ import annotations

import asyncio
import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from mantis_research.core import prompts as default_prompts
from mantis_research.core.config import load_batch_config
from mantis_research.core.sidecar import (
    SIDECAR_VERSION,
    ResearchSidecar,
    SidecarOutcome,
    project_for_agent,
    run_root_of,
)
from mantis_research.core.stage import RunContext
from mantis_research.core.state import SynthesisState
from mantis_research.interface.adapters.claude_cli import ClaudeCliOptions, ClaudeCliResult
from mantis_research.interface.stages.synthesis import SynthesisStage

if TYPE_CHECKING:
    from mantis_research.core.config import BatchConfig
    from mantis_research.core.progress import ProgressCallback, RunEvent

_TARGET = re.compile(r'(\S+\.sidecar(?:\.draft)?\.json)')


def _write(target: Path, content: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding='utf-8')


_VALID = json.dumps(
    {
        'sidecar_version': 1,
        'claims': [{'id': 'c1', 'text': 'a claim', 'support': 'direct'}],
        'divergences': [],
        'verification_queue': [],
        'agreements_worth_verifying': [],
        'coverage_notes': [],
    }
)
_INVALID = json.dumps({'sidecar_version': 99})  # unknown version → ValidationError


@dataclass
class ScriptedAdapter:
    """Writes the file each turn produces; sidecar content is scripted per call."""

    synthesis_path: Path
    sidecar_path: Path
    journal_path: Path
    sidecar_contents: list[str | None] = field(default_factory=lambda: [_VALID])
    brief_calls: int = 0
    sidecar_calls: int = 0
    journal_calls: int = 0
    #: Script the journal turn to fail, to exercise re-entry into the attempt.
    journal_fails: bool = False
    #: What each sidecar turn was sent, in call order.
    sidecar_prompts: list[str] = field(default_factory=list)
    sidecar_options: list[ClaudeCliOptions] = field(default_factory=list)
    #: The options of every turn, in call order.
    options: list[ClaudeCliOptions] = field(default_factory=list)
    #: Cancel the sidecar turn, as a server going away does to a queued call.
    sidecar_cancelled: bool = False

    def preflight(self) -> None:
        return None

    async def run(
        self,
        prompt: str,
        options: ClaudeCliOptions,
        transcript_path: Path,
        *,
        dry_run: bool = False,
    ) -> ClaudeCliResult:
        name = options.name or ''
        self.options.append(options)
        if 'sidecar-topic' in name:
            if self.sidecar_cancelled:
                raise asyncio.CancelledError
            i = self.sidecar_calls
            self.sidecar_calls += 1
            self.sidecar_prompts.append(prompt)
            self.sidecar_options.append(options)
            content = self.sidecar_contents[i] if i < len(self.sidecar_contents) else None
            match = _TARGET.search(prompt)
            assert match is not None, 'the sidecar prompt must name a path to write'
            if content is not None:
                _write(Path(match.group(1)), content)
        elif 'synthesis-topic' in name:
            self.brief_calls += 1
            _write(self.synthesis_path, '# synthesis brief')
        else:  # journal turn (no name)
            self.journal_calls += 1
            if self.journal_fails:
                return ClaudeCliResult(
                    success=False, exit_code=1, duration_s=1.0, error='journal turn failed'
                )
            _write(self.journal_path, 'journal')
        return ClaudeCliResult(success=True, exit_code=0, duration_s=1.0, session_id='s')


def _config() -> BatchConfig:
    return load_batch_config(
        {
            'schema_version': 2,
            'batch_name': 'sc',
            'runner': {'layout': 'batch'},
            'models': {'claude': {'model': 'claude-opus-4-7', 'effort': 'max'}},
            'topics': [
                {'id': '1', 'slug': 't', 'title': 'T', 'stages': {'claude': {'prompt': 'p'}}}
            ],
        }
    )


@pytest.fixture
def paths(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, Path]:
    monkeypatch.setattr('mantis_research.core.paths.outputs_root', lambda: tmp_path)
    for stage in ('claude', 'gemini'):
        d = tmp_path / 'sc' / stage
        d.mkdir(parents=True, exist_ok=True)
        (d / '01-t.md').write_text(f'{stage} brief', encoding='utf-8')
    return {
        'synthesis': tmp_path / 'sc' / 'synthesis' / '01-t.md',
        'sidecar': tmp_path / 'sc' / 'synthesis' / '01-t.sidecar.json',
        'journal': tmp_path / 'sc' / 'journals' / '01-t-journal.md',
    }


async def _run(
    adapter: ScriptedAdapter,
    cfg: BatchConfig,
    tmp_path: Path,
    state: SynthesisState,
    on_event: ProgressCallback | None = None,
):
    stage = SynthesisStage(adapter=adapter)  # type: ignore[arg-type]
    ctx = RunContext(
        batch=cfg,
        state_dir=tmp_path / 'state',
        output_dir=tmp_path / 'out',
        transcript_dir=tmp_path / 'tx',
        dry_run=False,
        on_event=on_event,
    )
    return await stage.run_attempt(cfg.topics[0], state, ctx)


async def _run_openrouter_batch(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Run one topic over two OpenRouter briefs under a batch layout at ``tmp_path/sc``.

    Returns the published sidecar's path; the run root is ``tmp_path/sc``.
    """
    monkeypatch.setattr('mantis_research.core.paths.outputs_root', lambda: tmp_path)
    or_out = tmp_path / 'sc' / 'openrouter' / '01-t'
    for subslug in ('openai', 'deepseek'):
        _write(or_out / f'{subslug}.md', f'{subslug} brief')
    cfg = load_batch_config(
        {
            'schema_version': 2,
            'batch_name': 'sc',
            'runner': {'layout': 'batch'},
            'models': {
                'claude': {'model': 'claude-opus-4-7', 'effort': 'max'},
                'primary': 'openrouter:openai',
            },
            'topics': [
                {'id': '1', 'slug': 't', 'title': 'T', 'stages': {'claude': {'prompt': ''}}}
            ],
        }
    )
    sidecar_path = tmp_path / 'sc' / 'synthesis' / '01-t.sidecar.json'
    adapter = ScriptedAdapter(
        tmp_path / 'sc' / 'synthesis' / '01-t.md',
        sidecar_path,
        tmp_path / 'sc' / 'journals' / '01-t-journal.md',
    )
    result = await _run(adapter, cfg, tmp_path, SynthesisState(id='1', slug='t'))
    assert result.success
    return sidecar_path


class TestSidecarEmission:
    async def test_valid_sidecar_merges_both_zones(self, paths, tmp_path: Path) -> None:
        adapter = ScriptedAdapter(paths['synthesis'], paths['sidecar'], paths['journal'], [_VALID])
        state = SynthesisState(id='1', slug='t')
        result = await _run(adapter, _config(), tmp_path, state)
        assert result.success
        assert adapter.brief_calls == 1
        assert adapter.sidecar_calls == 1
        # Merged file has both the model zone (claims) and the runner zone (identity).
        merged = ResearchSidecar.from_model_json(paths['sidecar'].read_text(encoding='utf-8'))
        assert merged.claims[0].id == 'c1'
        assert merged.topic_id == '1'
        assert merged.batch_name == 'sc'
        assert merged.sources  # runner filled source refs
        assert state.sidecar_bytes is not None

    async def test_question_is_populated_verbatim_from_the_topic(
        self, paths, tmp_path: Path
    ) -> None:
        # MANT-B06: the run manifest already carries the question; the sidecar
        # now carries it too, so a frozen sidecar is a citation surface on its
        # own and cannot be adopted as the answer to a different question.
        adapter = ScriptedAdapter(paths['synthesis'], paths['sidecar'], paths['journal'], [_VALID])
        result = await _run(adapter, _config(), tmp_path, SynthesisState(id='1', slug='t'))
        assert result.success
        merged = ResearchSidecar.from_model_json(paths['sidecar'].read_text(encoding='utf-8'))
        assert merged.question == 'T'
        assert merged.sidecar_version == SIDECAR_VERSION

    async def test_missing_required_field_keeps_the_hollow_artifact_off_disk(
        self, paths, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A hollow artifact must not ship. The failure names the field and does
        # NOT burn re-asks: the missing field is runner-authored, so re-asking
        # the model cannot fix it. Since ADR-0011 it is the *sidecar's* failure,
        # not the synthesis document's — see test_sidecar_outcome.py.
        monkeypatch.setattr(
            'mantis_research.interface.stages.synthesis.SynthesisStage._fill_runner_fields',
            staticmethod(lambda sc, *a, **k: sc.model_copy(update={'question': None})),
        )
        adapter = ScriptedAdapter(paths['synthesis'], paths['sidecar'], paths['journal'], [_VALID])
        state = SynthesisState(id='1', slug='t')
        await _run(adapter, _config(), tmp_path, state)
        assert not paths['sidecar'].exists()
        assert state.sidecar_status is SidecarOutcome.FAILED
        assert 'question' in (state.sidecar_error or '')
        assert adapter.sidecar_calls == 1  # no re-ask burned on a runner-side gap

    async def test_source_overlap_membership_is_recomputed_not_trusted(
        self, paths, tmp_path: Path
    ) -> None:
        # MANT-B07: the model supplies the citation inventory and the conflict
        # judgement; which substrates cited a source is derived from the
        # inventory, so a model that names the wrong substrates (or none) still
        # produces a correct overlap.
        written = json.dumps(
            {
                'sidecar_version': 2,
                'claims': [],
                'divergences': [],
                'verification_queue': [],
                'agreements_worth_verifying': [],
                'coverage_notes': [],
                'source_citations': [
                    {
                        'substrate': 'openrouter:openai',
                        'cited': [{'reference': 'https://bcb.gov.br/x', 'kind': 'url'}],
                    },
                    {
                        'substrate': 'openrouter:deepseek',
                        'cited': [{'reference': 'http://www.bcb.gov.br/x/', 'kind': 'url'}],
                    },
                    {'substrate': 'openrouter:google', 'cited': []},
                ],
                'source_overlaps': [
                    {
                        'id': 'o1',
                        'reference': 'https://bcb.gov.br/x',
                        'substrates': ['everyone, obviously'],
                        'figures_conflict': True,
                        'conflict': '4.2% vs 6.1% off the same table',
                    }
                ],
            }
        )
        adapter = ScriptedAdapter(paths['synthesis'], paths['sidecar'], paths['journal'], [written])
        result = await _run(adapter, _config(), tmp_path, SynthesisState(id='1', slug='t'))
        assert result.success
        merged = ResearchSidecar.from_model_json(paths['sidecar'].read_text(encoding='utf-8'))
        overlap = merged.source_overlaps[0]
        assert overlap.substrates == ['openrouter:openai', 'openrouter:deepseek']
        assert overlap.not_cited_by == ['openrouter:google']
        # The model's judgement survives; only its membership claim is replaced.
        assert overlap.figures_conflict is True
        assert '4.2%' in (overlap.conflict or '')

    async def test_source_check_survives_the_merge_and_defaults_when_absent(
        self, paths, tmp_path: Path
    ) -> None:
        # T32a: the stage rebuilds every overlap from the inventory, so a verdict
        # the merge forgot to carry would vanish here, not in the pure helper.
        written = json.dumps(
            {
                'sidecar_version': 2,
                'source_citations': [
                    {
                        'substrate': 'openrouter:deepseek',
                        'cited': [
                            {'reference': 'https://github.com/acme/waves', 'kind': 'repository'},
                            {'reference': 'https://bcb.gov.br/x', 'kind': 'url'},
                        ],
                    },
                    {
                        'substrate': 'openrouter:google',
                        'cited': [
                            {'reference': 'https://github.com/acme/waves', 'kind': 'repository'},
                            {'reference': 'https://bcb.gov.br/x', 'kind': 'url'},
                        ],
                    },
                ],
                'source_overlaps': [
                    {
                        'id': 'o1',
                        'reference': 'https://github.com/acme/waves',
                        'source_check': 'shared_unsupported',
                    },
                    {'id': 'o2', 'reference': 'https://bcb.gov.br/x'},
                ],
            }
        )
        adapter = ScriptedAdapter(paths['synthesis'], paths['sidecar'], paths['journal'], [written])
        result = await _run(adapter, _config(), tmp_path, SynthesisState(id='1', slug='t'))
        assert result.success
        published = json.loads(paths['sidecar'].read_text(encoding='utf-8'))
        verdicts = {o['reference']: o['source_check'] for o in published['source_overlaps']}
        assert verdicts == {
            'https://github.com/acme/waves': 'shared_unsupported',
            'https://bcb.gov.br/x': 'not_checked',
        }

    async def test_check_kind_and_target_reach_the_published_sidecar_and_the_agent(
        self, paths, tmp_path: Path
    ) -> None:
        # T4d end to end: the draft's structured check survives the stage's merge
        # onto the published path and the projection the MCP server returns; an
        # item without one reads null rather than failing the draft.
        written = json.dumps(
            {
                'sidecar_version': 2,
                'verification_queue': [
                    {
                        'id': 'v1',
                        'claim': 'acme/waves ships a Rust core',
                        'reason': 'single-source',
                        'check_kind': 'repo_exists',
                        'target': 'acme/waves',
                    },
                    {'id': 'v2', 'claim': 'adoption is broad', 'reason': 'training-uniform'},
                ],
            }
        )
        adapter = ScriptedAdapter(paths['synthesis'], paths['sidecar'], paths['journal'], [written])
        result = await _run(adapter, _config(), tmp_path, SynthesisState(id='1', slug='t'))
        assert result.success
        text = paths['sidecar'].read_text(encoding='utf-8')
        checks = [(v['check_kind'], v['target']) for v in json.loads(text)['verification_queue']]
        assert checks == [('repo_exists', 'acme/waves'), (None, None)]
        projected = project_for_agent(ResearchSidecar.from_model_json(text))
        assert projected['verification_queue'][0]['check_kind'] == 'repo_exists'
        assert projected['verification_queue'][0]['target'] == 'acme/waves'

    async def test_provenance_filled_from_openrouter_state(
        self, paths, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The synthesis stage reads the OpenRouter state's per-subsession costs and
        # aggregates them into the sidecar's provenance (A1).
        monkeypatch.setattr('mantis_research.core.paths.state_root', lambda: tmp_path / 'state')
        or_dir = tmp_path / 'state' / 'sc' / 'openrouter'
        or_dir.mkdir(parents=True, exist_ok=True)
        (or_dir / '1.json').write_text(
            json.dumps(
                {
                    'id': '1',
                    'slug': 't',
                    'status': 'done',
                    'subsessions': [
                        {
                            'subslug': 'gpt-5-exa',
                            'status': 'done',
                            'cost_usd': 0.02,
                            'tokens_prompt': 1000,
                            'tokens_completion': 500,
                        },
                        {
                            'subslug': 'gemini-3-pro',
                            'status': 'done',
                            'cost_usd': 0.03,
                            'tokens_prompt': 2000,
                            'tokens_completion': 800,
                        },
                    ],
                }
            ),
            encoding='utf-8',
        )
        adapter = ScriptedAdapter(paths['synthesis'], paths['sidecar'], paths['journal'], [_VALID])
        result = await _run(adapter, _config(), tmp_path, SynthesisState(id='1', slug='t'))
        assert result.success
        prov = ResearchSidecar.from_model_json(
            paths['sidecar'].read_text(encoding='utf-8')
        ).provenance
        assert prov.total_cost_usd == pytest.approx(0.05)
        assert prov.total_tokens_prompt == 3000
        assert prov.total_tokens_completion == 1300
        assert prov.per_source_cost_usd == {'gpt-5-exa': 0.02, 'gemini-3-pro': 0.03}
        assert prov.synthesis_duration_s is not None  # runner still fills timing

    async def test_sources_carry_openrouter_model_and_subslug_label(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        # META fix: each OpenRouter source gets an `openrouter:<subslug>` label and
        # its resolved model_id, so an agent can attribute a brief to the model
        # that produced it (was: model_id null, every brief labeled 'openrouter').
        monkeypatch.setattr('mantis_research.core.paths.outputs_root', lambda: tmp_path)
        monkeypatch.setattr('mantis_research.core.paths.state_root', lambda: tmp_path / 'state')
        or_out = tmp_path / 'sc' / 'openrouter' / '01-t'
        or_out.mkdir(parents=True, exist_ok=True)
        (or_out / 'openai.md').write_text('openai brief', encoding='utf-8')
        (or_out / 'deepseek.md').write_text('deepseek brief', encoding='utf-8')
        or_state_dir = tmp_path / 'state' / 'sc' / 'openrouter'
        or_state_dir.mkdir(parents=True, exist_ok=True)
        (or_state_dir / '1.json').write_text(
            json.dumps(
                {
                    'id': '1',
                    'slug': 't',
                    'status': 'done',
                    'subsessions': [
                        {'subslug': 'openai', 'status': 'done', 'model': 'openai/gpt-5.5-pro'},
                        {
                            'subslug': 'deepseek',
                            'status': 'done',
                            'model': 'deepseek/deepseek-v4-pro',
                        },
                    ],
                }
            ),
            encoding='utf-8',
        )
        cfg = load_batch_config(
            {
                'schema_version': 2,
                'batch_name': 'sc',
                'runner': {'layout': 'batch'},
                'models': {
                    'claude': {'model': 'claude-opus-4-7', 'effort': 'max'},
                    'primary': 'openrouter:openai',
                },
                'topics': [
                    {'id': '1', 'slug': 't', 'title': 'T', 'stages': {'claude': {'prompt': ''}}}
                ],
            }
        )
        synthesis_path = tmp_path / 'sc' / 'synthesis' / '01-t.md'
        sidecar_path = tmp_path / 'sc' / 'synthesis' / '01-t.sidecar.json'
        journal_path = tmp_path / 'sc' / 'journals' / '01-t-journal.md'
        adapter = ScriptedAdapter(synthesis_path, sidecar_path, journal_path, [_VALID])
        result = await _run(adapter, cfg, tmp_path, SynthesisState(id='1', slug='t'))
        assert result.success
        sc = ResearchSidecar.from_model_json(sidecar_path.read_text(encoding='utf-8'))
        by_label = {s.label: s for s in sc.sources}
        assert set(by_label) == {'openrouter:openai', 'openrouter:deepseek'}
        assert by_label['openrouter:openai'].model_id == 'openai/gpt-5.5-pro'
        assert by_label['openrouter:deepseek'].model_id == 'deepseek/deepseek-v4-pro'

    async def test_sidecar_turn_is_given_every_brief_under_its_source_label(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        # T30a: the sidecar turn builds `source_citations` from the briefs, but
        # its prompt named only the synthesis and its add_dirs held only the
        # synthesis dir, so it spent tool calls hunting for the briefs and had
        # to guess the labels. It now gets the same resolved list the runner
        # writes to sources[], and read access to where those briefs live.
        monkeypatch.setattr('mantis_research.core.paths.outputs_root', lambda: tmp_path)
        or_out = tmp_path / 'sc' / 'openrouter' / '01-t'
        or_out.mkdir(parents=True, exist_ok=True)
        for subslug in ('openai', 'deepseek', 'google'):
            (or_out / f'{subslug}.md').write_text(f'{subslug} brief', encoding='utf-8')
        cfg = load_batch_config(
            {
                'schema_version': 2,
                'batch_name': 'sc',
                'runner': {'layout': 'batch'},
                'models': {
                    'claude': {'model': 'claude-opus-4-7', 'effort': 'max'},
                    'primary': 'openrouter:openai',
                },
                'topics': [
                    {'id': '1', 'slug': 't', 'title': 'T', 'stages': {'claude': {'prompt': ''}}}
                ],
            }
        )
        sidecar_path = tmp_path / 'sc' / 'synthesis' / '01-t.sidecar.json'
        adapter = ScriptedAdapter(
            tmp_path / 'sc' / 'synthesis' / '01-t.md',
            sidecar_path,
            tmp_path / 'sc' / 'journals' / '01-t-journal.md',
            [_VALID],
        )
        result = await _run(adapter, cfg, tmp_path, SynthesisState(id='1', slug='t'))
        assert result.success
        sc = ResearchSidecar.from_model_json(sidecar_path.read_text(encoding='utf-8'))
        sources = sc.resolved_paths(run_root_of(sidecar_path)).sources
        listed = re.findall(r'^- \[([^\]]+)\] (\S+)$', adapter.sidecar_prompts[0], re.MULTILINE)
        assert sorted(listed) == sorted((label, p.as_posix()) for label, p in sources)
        assert {label for label, _ in listed} == {
            'openrouter:openai',
            'openrouter:deepseek',
            'openrouter:google',
        }
        assert tmp_path / 'sc' / 'openrouter' in adapter.sidecar_options[0].add_dirs

    async def test_paths_are_recorded_relative_to_the_run_root(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        # T4b: absolute machine paths had to be normalised by hand when a frozen
        # sidecar moved machines. The run root is outputs/<batch>/ here.
        sidecar_path = await _run_openrouter_batch(monkeypatch, tmp_path)
        sc = ResearchSidecar.from_model_json(sidecar_path.read_text(encoding='utf-8'))
        assert sc.synthesis_path == 'synthesis/01-t.md'
        assert sorted(s.path for s in sc.sources) == [
            'openrouter/01-t/deepseek.md',
            'openrouter/01-t/openai.md',
        ]

    async def test_a_moved_run_directory_still_resolves_every_path(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        # The acceptance for T4b: move the whole run directory somewhere else —
        # the original is gone — and every recorded path still opens.
        sidecar_path = await _run_openrouter_batch(monkeypatch, tmp_path)
        moved_root = tmp_path / 'elsewhere' / 'sc'
        shutil.move(tmp_path / 'sc', moved_root)
        moved_sidecar = moved_root / sidecar_path.relative_to(tmp_path / 'sc')
        sc = ResearchSidecar.from_model_json(moved_sidecar.read_text(encoding='utf-8'))
        resolved = sc.resolved_paths(run_root_of(moved_sidecar))
        recorded = [resolved.synthesis, *(p for _, p in resolved.sources)]
        assert len(recorded) == 3
        for path in recorded:
            assert path is not None
            assert path.is_file()
            assert moved_root in path.parents

    async def test_legacy_layout_paths_are_relative_to_the_data_root(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        # Under the flat legacy layout the stage directories sit side by side at
        # the data root, which is two levels above the sidecar there too.
        monkeypatch.setattr('mantis_research.core.paths.data_root', lambda: tmp_path)
        for stage_dir in ('research-outputs', 'research-outputs-gemini'):
            _write(tmp_path / stage_dir / '01-t.md', f'{stage_dir} brief')
        cfg = load_batch_config(
            {
                'schema_version': 2,
                'batch_name': 'sc',
                'runner': {'layout': 'legacy'},
                'models': {'claude': {'model': 'claude-opus-4-7', 'effort': 'max'}},
                'topics': [
                    {'id': '1', 'slug': 't', 'title': 'T', 'stages': {'claude': {'prompt': 'p'}}}
                ],
            }
        )
        synthesis_dir = tmp_path / 'research-outputs-synthesis'
        sidecar_path = synthesis_dir / '01-t.sidecar.json'
        adapter = ScriptedAdapter(
            synthesis_dir / '01-t.md', sidecar_path, tmp_path / 'journals' / '01-t-journal.md'
        )
        result = await _run(adapter, cfg, tmp_path, SynthesisState(id='1', slug='t'))
        assert result.success
        sc = ResearchSidecar.from_model_json(sidecar_path.read_text(encoding='utf-8'))
        assert sc.synthesis_path == 'research-outputs-synthesis/01-t.md'
        assert [(s.label, s.path) for s in sc.sources] == [
            ('claude', 'research-outputs/01-t.md'),
            ('gemini', 'research-outputs-gemini/01-t.md'),
        ]

    async def test_sidecar_turn_can_read_claude_and_gemini_briefs(
        self, paths, tmp_path: Path
    ) -> None:
        # The default fixture's briefs live under the claude and gemini output
        # dirs; the sidecar turn is told about them, so it may read them too.
        adapter = ScriptedAdapter(paths['synthesis'], paths['sidecar'], paths['journal'], [_VALID])
        result = await _run(adapter, _config(), tmp_path, SynthesisState(id='1', slug='t'))
        assert result.success
        add_dirs = adapter.sidecar_options[0].add_dirs
        assert tmp_path / 'sc' / 'claude' in add_dirs
        assert tmp_path / 'sc' / 'gemini' in add_dirs
        assert '- [claude] ' in adapter.sidecar_prompts[0]
        assert '- [gemini] ' in adapter.sidecar_prompts[0]

    async def test_invalid_then_valid_reasks_without_second_brief(
        self, paths, tmp_path: Path
    ) -> None:
        adapter = ScriptedAdapter(
            paths['synthesis'], paths['sidecar'], paths['journal'], [_INVALID, _VALID]
        )
        result = await _run(adapter, _config(), tmp_path, SynthesisState(id='1', slug='t'))
        assert result.success
        assert adapter.brief_calls == 1  # brief generated exactly once
        assert adapter.sidecar_calls == 2  # one re-ask

    async def test_all_invalid_leaves_no_sidecar_and_spends_the_budget(
        self, paths, tmp_path: Path
    ) -> None:
        adapter = ScriptedAdapter(
            paths['synthesis'], paths['sidecar'], paths['journal'], [_INVALID, _INVALID, _INVALID]
        )
        await _run(adapter, _config(), tmp_path, SynthesisState(id='1', slug='t'))
        assert adapter.sidecar_calls == 3  # exhausted the budget
        assert paths['synthesis'].exists()  # brief left intact
        assert not paths['sidecar'].exists()  # nothing invalid published

    async def test_retry_after_failure_does_not_recall_turn1(self, paths, tmp_path: Path) -> None:
        state = SynthesisState(id='1', slug='t')
        cfg = _config()
        # First attempt: the journal turn fails, which is the remaining reason a
        # retry re-enters `run_attempt` on the same state (a failed sidecar no
        # longer is — ADR-0011). The brief is written and sized.
        first = ScriptedAdapter(
            paths['synthesis'], paths['sidecar'], paths['journal'], [_VALID], journal_fails=True
        )
        r1 = await _run(first, cfg, tmp_path, state)
        assert not r1.success
        assert first.brief_calls == 1
        assert state.synthesis_bytes  # recorded → re-entry will skip Turn 1

        # Orchestrator retry with the SAME state: brief exists, so Turn 1 is skipped.
        second = ScriptedAdapter(paths['synthesis'], paths['sidecar'], paths['journal'], [_VALID])
        r2 = await _run(second, cfg, tmp_path, state)
        assert r2.success
        assert second.brief_calls == 0  # Turn 1 NOT re-called on re-entry
        assert second.sidecar_calls == 1


class TestTheSidecarTurnTakesTheSeat:
    async def test_every_turn_names_its_seat_owner_and_reports(self, paths, tmp_path: Path) -> None:
        adapter = ScriptedAdapter(
            paths['synthesis'], paths['sidecar'], paths['journal'], [_INVALID, _VALID]
        )

        def listen(event: RunEvent) -> None:
            return None

        state = SynthesisState(id='1', slug='t')
        result = await _run(adapter, _config(), tmp_path, state, on_event=listen)

        assert result.success
        # Synthesis, sidecar, its re-ask, journal.
        assert len(adapter.options) == 4
        assert all((o.seat_owner or '').startswith('sc/') for o in adapter.options)
        assert all(o.on_event is listen for o in adapter.options)
        assert [o.seat_owner for o in adapter.sidecar_options] == ['sc/synthesis-sidecar:1'] * 2

    async def test_a_run_cancelled_in_the_sidecar_does_not_rerun_the_synthesis(
        self, paths, tmp_path: Path
    ) -> None:
        first = ScriptedAdapter(paths['synthesis'], paths['sidecar'], paths['journal'])
        first.sidecar_cancelled = True
        with pytest.raises(asyncio.CancelledError):
            await _run(first, _config(), tmp_path, SynthesisState(id='1', slug='t'))

        resumed = SynthesisState.load_or_create(tmp_path / 'state', '1', 't')
        second = ScriptedAdapter(paths['synthesis'], paths['sidecar'], paths['journal'])
        result = await _run(second, _config(), tmp_path, resumed)

        assert result.success
        assert second.brief_calls == 0
        assert second.sidecar_calls == 1
        assert paths['sidecar'].exists()


def test_sidecar_prompt_formats_without_brace_error() -> None:
    # FM-6: the JSON example must be brace-escaped so str.format only binds the
    # three real keys. A bare brace would raise here (and break every synthesis).
    out = default_prompts.SYNTHESIS_SIDECAR.format(
        synthesis_path='/x/01-t.md',
        sidecar_path='/x/01-t.sidecar.json',
        brief_block='- [openrouter:openai] /x/openrouter/01-t/openai.md',
    )
    assert '/x/01-t.sidecar.json' in out
    assert '- [openrouter:openai] /x/openrouter/01-t/openai.md' in out
    assert f'"sidecar_version": {SIDECAR_VERSION}' in out  # the literal JSON survived intact
