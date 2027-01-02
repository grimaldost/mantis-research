"""Stage 3 — synthesis + journal (2-turn Claude session).

Reads Claude + Gemini briefs, produces the merged synthesis at
``outputs/synthesis/NN-slug.md`` (Turn 1), then runs the journal skill via
``--resume`` on the same session to produce ``outputs/journals/NN-slug-journal.md``
(Turn 2).

Upstream gate: requires Claude brief AND at least one Gemini brief on disk.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import structlog
from pydantic import ValidationError

from mantis_research.core import prompts as default_prompts
from mantis_research.core.errors import ForeignText, told
from mantis_research.core.model_policy import resolve_claude_model
from mantis_research.core.paths import RunDirs, topic_stem
from mantis_research.core.retrieval_overlap import extract_urls, pairwise_jaccard, render_overlap
from mantis_research.core.sidecar import (
    SIDECAR_VERSION,
    Provenance,
    ResearchSidecar,
    SidecarContractError,
    SidecarOutcome,
    SourceRef,
    derive_source_overlaps,
    run_root_of,
)
from mantis_research.core.stage import AttemptResult
from mantis_research.core.state import OpenRouterResearchState
from mantis_research.interface.adapters.claude_cli import (
    ClaudeCliAdapter,
    ClaudeCliOptions,
)

if TYPE_CHECKING:
    from pathlib import Path

    from mantis_research.core.config import BatchConfig, TopicConfig
    from mantis_research.core.progress import ProgressCallback
    from mantis_research.core.stage import RunContext
    from mantis_research.core.state import SynthesisState
    from mantis_research.interface.adapters.local_agent import LocalAgentAdapter

log = structlog.get_logger(__name__)

# Sidecar validate-and-re-ask budget: one initial write + this many re-asks
# on the same session before the sidecar is recorded as failed (§14, ADR-0011).
_SIDECAR_MAX_ATTEMPTS = 3


def _stem_for(topic_id: str, slug: str) -> str:
    return topic_stem(topic_id, slug)


def _succeeded(state: SynthesisState) -> AttemptResult:
    """The attempt's own outcome, carrying the sidecar's beside it (ADR-0011).

    The attempt succeeds on the synthesis document; the sidecar's outcome rides
    along in ``extras`` so a caller reading the result — rather than the state
    file — can still tell a run with an epistemic contract from one without.
    """
    status = state.sidecar_status or SidecarOutcome.NOT_RUN
    return AttemptResult.ok(
        output_bytes=state.synthesis_bytes,
        sidecar=status.value,
        sidecar_error=state.sidecar_error,
    )


def _publish(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` through a sibling temp file and one rename.

    The published path is the one a watcher and ``research_status`` key on, so
    it must never hold a partial document. Same idiom as ``TopicState.save``;
    ``Path.replace`` is atomic on the same filesystem on POSIX and Windows.
    """
    tmp = path.with_name(f'{path.name}.tmp')
    tmp.write_text(text, encoding='utf-8')
    tmp.replace(path)


def _fingerprint(path: Path) -> tuple[int, int] | None:
    """``(size, mtime_ns)`` of ``path``, or ``None`` when it is not there.

    Taken before a turn and again after it, this is what distinguishes the
    document *this* turn produced from one an earlier run left behind — which
    matters because ``--force`` clears state but never outputs (I5).
    """
    try:
        st = path.stat()
    except OSError:
        return None
    return (st.st_size, st.st_mtime_ns)


def _claude_path(dirs: RunDirs, topic_id: str, slug: str) -> Path:
    return dirs.output('claude') / f'{_stem_for(topic_id, slug)}.md'


def _gemini_paths(dirs: RunDirs, topic_id: str, slug: str) -> list[Path]:
    """Return all gemini brief paths for a topic. Multi-part dir wins."""
    return _briefs_in_stage_dir(dirs, 'gemini', topic_id, slug)


def _openrouter_paths(dirs: RunDirs, topic_id: str, slug: str) -> list[Path]:
    """Return all openrouter brief paths for a topic. Multi-part dir wins."""
    return _briefs_in_stage_dir(dirs, 'openrouter', topic_id, slug)


def _briefs_in_stage_dir(dirs: RunDirs, stage_name: str, topic_id: str, slug: str) -> list[Path]:
    """Discover brief files for a topic under a given stage's output dir."""
    base = dirs.output(stage_name)
    s = _stem_for(topic_id, slug)
    multi = base / s
    if multi.is_dir():
        return sorted(p for p in multi.glob('*.md') if p.is_file())
    single = base / f'{s}.md'
    return [single] if single.exists() else []


def _secondary_briefs(dirs: RunDirs, topic_id: str, slug: str) -> list[tuple[str, Path]]:
    """Return (model_label, path) for every non-Claude brief on disk.

    Order: gemini first, then openrouter. A Gemini brief is labelled
    ``'gemini'``; an OpenRouter brief ``'openrouter:<subslug>'``, the label the
    sidecar's ``sources[]`` records for it. Both turns read this one label, so
    the synthesis prompt, its independence note and the sidecar name a brief
    the same way (T30a; was a bare ``'openrouter'`` for every subsession).
    """
    or_dir = dirs.output('openrouter')
    stem = _stem_for(topic_id, slug)
    out: list[tuple[str, Path]] = [('gemini', p) for p in _gemini_paths(dirs, topic_id, slug)]
    out.extend(
        (f'openrouter:{_openrouter_subslug(p, or_dir, stem)}', p)
        for p in _openrouter_paths(dirs, topic_id, slug)
    )
    return out


def _openrouter_brief(dirs: RunDirs, topic_id: str, slug: str, subslug: str) -> Path | None:
    """Return the brief path for one OpenRouter subsession, or None.

    Multi-part layout is ``outputs/openrouter/NN-slug/<subslug>.md``; a single
    ``subslug='single'`` subsession is ``outputs/openrouter/NN-slug.md``.
    """
    base = dirs.output('openrouter')
    s = _stem_for(topic_id, slug)
    multi = base / s / f'{subslug}.md'
    if multi.exists():
        return multi
    single = base / f'{s}.md'
    if subslug == 'single' and single.exists():
        return single
    return None


def _openrouter_subslug(path: Path, or_dir: Path, stem: str) -> str | None:
    """Return the subslug of an OpenRouter brief path, or None if it isn't one.

    Multi-part layout ``outputs/openrouter/<stem>/<subslug>.md`` → ``<subslug>``;
    single layout ``outputs/openrouter/<stem>.md`` → ``'single'``. A path outside
    the openrouter output dir (a Claude/Gemini brief) → ``None``.
    """
    if or_dir == path.parent or or_dir in path.parents:
        return path.stem if path.parent.name == stem else 'single'
    return None


@dataclass(frozen=True, slots=True)
class _Briefs:
    """Resolved primary + secondary briefs for a synthesis run (ADR-0005)."""

    primary_label: str
    primary_path: Path | None
    secondaries: list[tuple[str, Path]]

    def labelled(self) -> list[tuple[str, Path]]:
        """Every resolved brief as ``(label, path)``, primary first.

        The one list both turns read: the sidecar prompt's brief block and the
        runner's ``sources[]`` are built from it, so they cannot disagree.
        """
        head = [] if self.primary_path is None else [(self.primary_label, self.primary_path)]
        return [*head, *self.secondaries]


def _resolve_briefs(dirs: RunDirs, topic_id: str, slug: str, primary_spec: str | None) -> _Briefs:
    """Resolve which brief is primary and which are secondaries.

    ``None``/``'claude'`` → the Claude brief is primary (default). An
    ``'openrouter:<subslug>'`` spec promotes that subsession's brief to primary
    and demotes every other brief (Claude included, when present) to secondary.
    ``primary_path`` is ``None`` when the requested primary is not on disk, so
    ``upstream_ready`` can report it.
    """
    spec = (primary_spec or 'claude').strip()
    all_secondary = _secondary_briefs(dirs, topic_id, slug)
    if spec == 'claude':
        return _Briefs('claude', _claude_path(dirs, topic_id, slug), all_secondary)
    if spec.startswith('openrouter:'):
        subslug = spec.split(':', 1)[1]
        primary_path = _openrouter_brief(dirs, topic_id, slug, subslug)
        secondaries: list[tuple[str, Path]] = []
        claude_path = _claude_path(dirs, topic_id, slug)
        if claude_path.exists():
            secondaries.append(('claude', claude_path))
        secondaries.extend((label, p) for label, p in all_secondary if p != primary_path)
        return _Briefs(spec, primary_path, secondaries)
    # Unknown spec — no resolvable primary; upstream_ready will block clearly.
    return _Briefs(spec, None, all_secondary)


def _retrieval_overlap(briefs: _Briefs) -> str:
    """The cited-URL overlap of every pair of resolved briefs, as one prompt line."""
    by_label = [
        (label, extract_urls(path.read_text(encoding='utf-8', errors='replace')))
        for label, path in briefs.labelled()
    ]
    return render_overlap(pairwise_jaccard(by_label))


def _synthesis_prompt(
    template: str, briefs: _Briefs, primary_path: Path, synthesis_path: Path, *, question: str
) -> str:
    """Render the Turn-1 (synthesis) prompt from the resolved briefs.

    ``question`` is the run's question, the value the sidecar records as
    ``question`` (a batch topic's title); a template without ``{question}``
    ignores it.
    """
    secondaries = briefs.secondaries
    secondary_block = '\n'.join(
        f'- [{label}] {p.as_posix()} ({p.stat().st_size / 1024:.1f} KB)' for label, p in secondaries
    )
    primary_size_kb = primary_path.stat().st_size / 1024
    return template.format(
        # New primary/secondary vocabulary (ADR-0005).
        primary_path=primary_path.as_posix(),
        primary_size_kb=primary_size_kb,
        primary_label=briefs.primary_label,
        secondary_count=len(secondaries),
        secondary_block=secondary_block,
        # Substrate-neutral facts about THIS run, so the prompt can describe
        # its own inputs instead of asserting a two-model shape the pipeline
        # stopped producing (MANT-B05).
        source_count=len(secondaries) + 1,
        question=question,
        substrate_list=', '.join([briefs.primary_label, *(label for label, _ in secondaries)]),
        # Briefs citing the same URLs share retrieval, so their agreement is
        # not independent confirmation (T5e).
        retrieval_overlap=_retrieval_overlap(briefs),
        # Prompt-variable aliases: legacy prompts use {claude_*} / {gemini_*},
        # bound here to the resolved primary and the secondary block so every
        # existing template keeps working.
        claude_path=primary_path.as_posix(),
        claude_size_kb=primary_size_kb,
        gemini_count=len(secondaries),
        gemini_block=secondary_block,
        synthesis_path=synthesis_path.as_posix(),
    )


class SynthesisStage:
    """Stage 3 — Claude synthesis + journal (2 turns on one session)."""

    name: str = 'synthesis'
    state_subdir: str = 'synthesis'
    output_subdir: str = 'synthesis'

    def __init__(self, adapter: LocalAgentAdapter | None = None) -> None:
        self._adapter = adapter or ClaudeCliAdapter()

    # ── Stage Protocol ────────────────────────────────────────────

    async def preflight(self) -> None:
        # A local agent's preflight is synchronous.
        self._adapter.preflight()

    def is_enabled(self, topic: TopicConfig, config: BatchConfig) -> bool:
        return True

    def upstream_ready(
        self,
        topic_id: str,
        slug: str,
        ctx: RunContext,
    ) -> tuple[bool, str | None]:
        dirs = RunDirs(ctx.batch.runner.layout, ctx.batch.batch_name)
        briefs = _resolve_briefs(dirs, topic_id, slug, ctx.batch.models.primary)
        if briefs.primary_path is None or not briefs.primary_path.exists():
            return (False, f'missing primary brief ({briefs.primary_label})')
        if not briefs.secondaries:
            return (False, 'no secondary brief found')
        return (True, None)

    async def run_attempt(
        self,
        topic: TopicConfig,
        state: SynthesisState,
        ctx: RunContext,
    ) -> AttemptResult:
        topic_id = topic.id
        slug = topic.slug
        stem = _stem_for(topic_id, slug)
        # Resolve every directory this run touches through one layout (ADR-0006).
        dirs = RunDirs(ctx.batch.runner.layout, ctx.batch.batch_name)
        synthesis_dir = dirs.output('synthesis')
        journal_dir = dirs.output('journals')
        # Journal (Turn 2) is optional: stages.journal.enabled=False skips it and
        # the attempt succeeds on synthesis alone. None/True keep it on — the
        # batch default stays journal-on (ADR-0002). The journals directory is
        # created, and granted to the model, only when the turn will run.
        journal_enabled = topic.stages.journal.enabled is not False
        synthesis_dir.mkdir(parents=True, exist_ok=True)
        if journal_enabled:
            journal_dir.mkdir(parents=True, exist_ok=True)
        synthesis_path = synthesis_dir / f'{stem}.md'
        sidecar_path = synthesis_dir / f'{stem}.sidecar.json'
        # The model writes here; the runner publishes the merged document onto
        # `sidecar_path` (MANT-B/T16b). A reader of the published path therefore
        # never meets a half-made sidecar — `sources: []`, `provenance: {}` —
        # which is what a watcher keyed on its presence used to read as finished.
        sidecar_draft_path = synthesis_dir / f'{stem}.sidecar.draft.json'
        journal_path = journal_dir / f'{stem}-journal.md'

        # Resolve primary + secondaries from config (ADR-0005). Default is the
        # Claude brief; an 'openrouter:<subslug>' primary promotes that brief
        # and demotes the rest (Path B, no promote script needed).
        briefs = _resolve_briefs(dirs, topic_id, slug, ctx.batch.models.primary)
        primary_path = briefs.primary_path
        if primary_path is None:
            return AttemptResult.fail(
                error=f'primary brief unresolved ({briefs.primary_label})',
            )
        # Build Turn-1 (synthesis) prompt
        synth_template = (
            topic.stages.synthesis.prompt
            or ctx.batch.default_prompts.synthesis
            or default_prompts.SYNTHESIS
        )
        synth_prompt = _synthesis_prompt(
            synth_template, briefs, primary_path, synthesis_path, question=topic.title
        )

        synth_model_cfg = ctx.batch.models.synthesis or ctx.batch.models.claude
        # Synthesis/journal run on the Claude CLI → resolve the auto sentinel to
        # the latest-resolving alias; explicit pins pass through unchanged.
        model = resolve_claude_model(synth_model_cfg.model)
        effort = synth_model_cfg.effort or 'max'
        session_id = state.session_id or str(uuid.uuid4())
        ts = datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')

        # ── Turn 1 — synthesis (skipped on idempotent re-entry) ────
        # A sidecar/journal failure re-runs the attempt, but the expensive brief
        # must not be regenerated: if it already exists and its size was
        # recorded, skip Turn 1 and resume at the sidecar/journal steps (§14).
        need_brief = not (synthesis_path.exists() and state.synthesis_bytes)
        if need_brief:
            # A journal written from the synthesis being replaced is out of date.
            state.journal_bytes = None
            t1_transcript = dirs.transcripts() / f'{stem}-{ts}-synth-turn1.log'
            t1_options = ClaudeCliOptions(
                model=model,
                effort=effort,
                session_id=session_id,
                name=f'synthesis-topic-{topic_id}',
                idle_timeout_s=ctx.child_idle_timeout_s,
                seat_owner=ctx.seat_owner('synthesis', topic_id),
                on_event=ctx.on_event,
                add_dirs=(
                    dirs.output('claude'),
                    dirs.output('gemini'),
                    dirs.output('openrouter'),
                    synthesis_dir,
                    *((journal_dir,) if journal_enabled else ()),
                    *ctx.context_dirs,
                ),
                allowed_tools=('Read', 'Write'),
            )
            # What Turn 1 produced is a fact on disk, and the record of it must
            # not depend on the call returning. It used to: the assignment sat
            # after the success checks, so an adapter that *raised* — which is
            # what a stream-limit overrun does, typically once the model has
            # already written the document — unwound straight past it. The next
            # attempt then read "file on disk, no recorded size" as "no brief
            # yet" and re-bought the expensive turn, overwriting a finished
            # synthesis with a differently-structured one (3 field reports).
            before = _fingerprint(synthesis_path)
            try:
                t1 = await self._adapter.run(
                    prompt=synth_prompt,
                    options=t1_options,
                    transcript_path=t1_transcript,
                    dry_run=ctx.dry_run,
                )
            finally:
                produced = _fingerprint(synthesis_path)
                # Only when the document changed: an untouched file is an
                # earlier run's work, not this turn's, and adopting it would
                # make `--force` ship the document it was asked to replace.
                if produced is not None and produced != before:
                    state.synthesis_bytes = produced[0]
            state.session_id = t1.session_id
            state.turn_1_duration_s = t1.duration_s
            if not t1.success:
                return AttemptResult.fail(
                    error=t1.error or 'synthesis turn 1 failed',
                    error_output=t1.prose_output,
                    failure_kind=t1.failure_kind,
                )
            if not ctx.dry_run and not synthesis_path.exists():
                return AttemptResult.fail(
                    error=f'synthesis file not produced at {synthesis_path.name}',
                    error_output=t1.prose_output,
                    failure_kind=t1.failure_kind,
                )

        # ── Sidecar — epistemic JSON (bounded validate-and-re-ask) ──
        # The sidecar is a *derived* product: it is read out of a synthesis
        # document that already exists. Its failure is therefore recorded on its
        # own axis (ADR-0011) rather than returned as this attempt's failure —
        # which used to mark the topic FAILED, stop the pipeline before
        # falsification, and send the retry back to regenerate a synthesis that
        # was finished and paid for (3 field reports). The loop still re-asks on
        # the same session up to twice before giving up (ADR-0003 §14).
        if not ctx.dry_run:
            # The sidecar queues for the seat without bound, and a detached run
            # dies with its server: put the finished synthesis on record first,
            # so a resume does not buy it again.
            state.save(ctx.state_dir)
            try:
                failure = await self._emit_sidecar(
                    topic=topic,
                    dirs=dirs,
                    stem=stem,
                    synthesis_path=synthesis_path,
                    sidecar_path=sidecar_path,
                    draft_path=sidecar_draft_path,
                    briefs=briefs,
                    model=model,
                    effort=effort,
                    ts=ts,
                    state=state,
                    seat_owner=ctx.seat_owner('synthesis-sidecar', topic_id),
                    idle_timeout_s=ctx.child_idle_timeout_s,
                    on_event=ctx.on_event,
                    context_dirs=ctx.context_dirs,
                )
            except SidecarContractError as exc:
                # The runner-authored zone is incomplete. Still loud, and still
                # unpublished — but re-asking cannot fix a runner-side gap and
                # neither can re-buying the synthesis (MANT-B06).
                failure = f'sidecar contract violated: {exc}'
            if failure is None:
                state.sidecar_status = SidecarOutcome.OK
                state.sidecar_error = state.sidecar_error_told = None
            else:
                log.error('sidecar not produced', topic_id=topic.id, error=failure)
                state.sidecar_status = SidecarOutcome.FAILED
                state.sidecar_error = str(failure)
                state.sidecar_error_told = told(failure)
            state.sidecar_bytes = sidecar_path.stat().st_size if sidecar_path.exists() else None

        if not journal_enabled:
            state.journal_bytes = None
            return _succeeded(state)
        # A re-entry for the sidecar alone leaves a finished journal as it is.
        if journal_path.exists() and state.journal_bytes:
            return _succeeded(state)

        # Build Turn-2 (journal) prompt
        journal_template = (
            topic.stages.journal.prompt
            or ctx.batch.default_prompts.journal
            or default_prompts.JOURNAL
        )
        journal_prompt = journal_template.format(
            synthesis_path=synthesis_path.as_posix(),
            journal_path=journal_path.as_posix(),
        )

        # ── Turn 2 — journal ───────────────────────────────────────
        # Resume the synthesis session when Turn 1 ran this attempt; on
        # idempotent re-entry that session is stale, so start a fresh one (the
        # journal prompt reads the synthesis from disk either way).
        t2_transcript = dirs.transcripts() / f'{stem}-{ts}-synth-turn2.log'
        t2_options = ClaudeCliOptions(
            model=model,
            session_id=str(uuid.uuid4()) if not need_brief else None,
            resume_session_id=session_id if need_brief else None,
            idle_timeout_s=ctx.child_idle_timeout_s,
            seat_owner=ctx.seat_owner('synthesis-journal', topic_id),
            on_event=ctx.on_event,
            allowed_tools=('Read', 'Write'),
            add_dirs=(synthesis_dir, journal_dir, *ctx.context_dirs),
        )
        t2 = await self._adapter.run(
            prompt=journal_prompt,
            options=t2_options,
            transcript_path=t2_transcript,
            dry_run=ctx.dry_run,
        )
        state.turn_2_duration_s = t2.duration_s
        if not t2.success:
            return AttemptResult.fail(
                error=t2.error or 'journal turn 2 failed',
                error_output=t2.prose_output,
                failure_kind=t2.failure_kind,
            )
        if not ctx.dry_run and not journal_path.exists():
            return AttemptResult.fail(
                error=f'journal file not produced at {journal_path.name}',
                error_output=t2.prose_output,
                failure_kind=t2.failure_kind,
            )
        state.journal_bytes = journal_path.stat().st_size if journal_path.exists() else 0

        return _succeeded(state)

    # ── sidecar emission ──────────────────────────────────────────

    async def _emit_sidecar(
        self,
        *,
        topic: TopicConfig,
        dirs: RunDirs,
        stem: str,
        synthesis_path: Path,
        sidecar_path: Path,
        draft_path: Path,
        briefs: _Briefs,
        model: str,
        effort: str,
        ts: str,
        state: SynthesisState,
        seat_owner: str,
        idle_timeout_s: float | None,
        on_event: ProgressCallback | None,
        context_dirs: tuple[Path, ...] = (),
    ) -> str | None:
        """Emit + validate the epistemic sidecar with bounded re-asks (§14).

        The model reads the brief and writes its JSON to ``draft_path`` (its own
        turn, so a malformed sidecar never re-runs the synthesis). On
        schema-validation failure the loop re-asks on the same session, feeding
        back the error, up to ``_SIDECAR_MAX_ATTEMPTS`` total. On success the
        runner-authored identity/provenance fields are merged in and the merged
        document is published onto ``sidecar_path`` by rename.

        Returns ``None`` on a published sidecar, or the reason it has none —
        which the caller records as the sidecar's own outcome rather than as the
        attempt's (ADR-0011). The synthesis document is left intact either way.
        """
        sidecar_session = str(uuid.uuid4())
        # The turn inventories each brief's citations, so it is told which
        # briefs exist and under which label `sources[]` will record them, and
        # may read the stage dirs they live in (T30a). Without this it hunted
        # for them and guessed the labels.
        labelled = briefs.labelled()
        base_prompt = default_prompts.SYNTHESIS_SIDECAR.format(
            synthesis_path=synthesis_path.as_posix(),
            brief_block='\n'.join(f'- [{label}] {p.as_posix()}' for label, p in labelled),
            sidecar_path=draft_path.as_posix(),
        )
        brief_dirs = [dirs.output('openrouter')]
        for stage in ('claude', 'gemini'):
            stage_dir = dirs.output(stage)
            if any(stage_dir in p.parents for _, p in labelled):
                brief_dirs.append(stage_dir)
        last_error = 'sidecar not written'
        for attempt in range(_SIDECAR_MAX_ATTEMPTS):
            first = attempt == 0
            prompt = (
                base_prompt
                if first
                else (
                    f'Your previous sidecar at {draft_path.as_posix()} failed schema '
                    f'validation:\n{last_error}\n\nRewrite {draft_path.as_posix()} as '
                    f'valid JSON matching the required shape. Emit ONLY the JSON object.'
                )
            )
            options = ClaudeCliOptions(
                model=model,
                effort=effort,
                session_id=sidecar_session if first else None,
                resume_session_id=None if first else sidecar_session,
                name=f'sidecar-topic-{topic.id}',
                idle_timeout_s=idle_timeout_s,
                seat_owner=seat_owner,
                on_event=on_event,
                add_dirs=(dirs.output('synthesis'), *brief_dirs, *context_dirs),
                allowed_tools=('Read', 'Write'),
            )
            transcript = dirs.transcripts() / f'{stem}-{ts}-sidecar-{attempt + 1}.log'
            result = await self._adapter.run(
                prompt=prompt, options=options, transcript_path=transcript
            )
            if not result.success:
                last_error = result.error or 'sidecar turn failed'
                continue
            # File read / validate / merge / publish is synchronous, kept out of
            # this async method (blocking Path I/O belongs in a sync helper).
            err = self._validate_and_merge(
                draft_path, sidecar_path, topic, dirs, synthesis_path, briefs, state
            )
            if err is None:
                return None
            last_error = err
            log.info('sidecar invalid, re-asking', topic_id=topic.id, attempt=attempt + 1)
        log.warning('sidecar failed after retries', topic_id=topic.id, error=last_error)
        gave_up = f'sidecar not valid after {_SIDECAR_MAX_ATTEMPTS} attempts: '
        if isinstance(last_error, ForeignText):
            return last_error.after(gave_up)
        return f'{gave_up}{last_error}'

    @classmethod
    def _validate_and_merge(
        cls,
        draft_path: Path,
        sidecar_path: Path,
        topic: TopicConfig,
        dirs: RunDirs,
        synthesis_path: Path,
        briefs: _Briefs,
        state: SynthesisState,
    ) -> str | None:
        """Validate the model's draft and publish the merged document.

        Returns None on success, or an error string to feed back to the next
        re-ask. Synchronous (Path I/O).

        The draft and the published path are deliberately different files. The
        model used to write straight to the published path, so between its Write
        and this merge the sidecar existed on disk with `sources: []` and
        `provenance: {}` — and a watcher keyed on the file's presence read that
        as finished. The published path is now written exactly once, by the
        runner, by rename.
        """
        if not draft_path.exists():
            return 'sidecar file not written'
        try:
            sc = ResearchSidecar.from_model_json(draft_path.read_text(encoding='utf-8'))
        except ValidationError as exc:
            return ForeignText(str(exc), 'the draft does not match the sidecar schema')
        merged = cls._fill_runner_fields(sc, topic, dirs, synthesis_path, briefs, state)
        # Gate the publish on the runner-authored zone (MANT-B06). This raises
        # rather than returning an error string, because the missing field is
        # ours: a re-ask would spend a Claude turn to produce the same gap.
        merged.require_complete()
        _publish(sidecar_path, merged.to_json())
        draft_path.unlink(missing_ok=True)
        return None

    @staticmethod
    def _fill_runner_fields(
        sc: ResearchSidecar,
        topic: TopicConfig,
        dirs: RunDirs,
        synthesis_path: Path,
        briefs: _Briefs,
        state: SynthesisState,
    ) -> ResearchSidecar:
        """Merge runner-authored identity + provenance onto the model's sidecar."""
        # Load the OpenRouter state once: it feeds both the per-source model ids
        # (empty subsessions when absent → Claude/Gemini-only run) and the cost
        # aggregation below.
        or_state = OpenRouterResearchState.load_or_create(
            dirs.state('openrouter'), topic.id, topic.slug
        )
        model_by_subslug = {s.subslug: s.model for s in or_state.subsessions}
        # Paths are recorded relative to the run root (v3, T4b), so a sidecar
        # copied to another directory or machine still resolves them. Every
        # brief and the synthesis are built from that root by `RunDirs`.
        run_root = run_root_of(synthesis_path)

        def _source_ref(label: str, path: Path) -> SourceRef:
            # The label is the resolved list's, the one the sidecar prompt
            # listed (T30a). An OpenRouter brief is `openrouter:<subslug>` and
            # carries its resolved model id, so an agent can attribute the brief
            # to the model that produced it. Claude/Gemini briefs keep their
            # stage label; their model is not tracked in state, so model_id
            # stays None.
            stage, _, subslug = label.partition(':')
            return SourceRef(
                label=label,
                path=path.relative_to(run_root).as_posix(),
                model_id=model_by_subslug.get(subslug) if stage == 'openrouter' else None,
                bytes=path.stat().st_size,
            )

        sources = [_source_ref(label, p) for label, p in briefs.labelled()]

        provenance = Provenance.from_subsessions(
            or_state.subsessions, synthesis_duration_s=state.turn_1_duration_s
        )
        return sc.model_copy(
            update={
                # The runner writes today's schema version regardless of what the
                # model emitted: the merged document carries the runner-authored
                # fields this version adds.
                'sidecar_version': SIDECAR_VERSION,
                # The question, verbatim. A topic's title IS the question for a
                # request-level run (`build_config` sets it from the question) and
                # is the closest thing a batch topic has to one.
                'question': topic.title,
                'topic_id': topic.id,
                'slug': topic.slug,
                'batch_name': dirs.batch_name,
                'synthesis_path': synthesis_path.relative_to(run_root).as_posix(),
                'generated_at': datetime.now(UTC).isoformat(),
                'sources': sources,
                # Overlap membership is recomputed from the model's citation
                # inventory rather than trusted as written: which substrates
                # cited a source is data, not judgement (MANT-B07).
                'source_overlaps': derive_source_overlaps(
                    sc.source_citations, judgements=sc.source_overlaps
                ),
                'provenance': provenance,
            }
        )
