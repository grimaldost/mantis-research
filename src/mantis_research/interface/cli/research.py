"""The `mantis research` one-shot command (spec 0001 §16 / ADR-0004).

A thin typer wrapper over ``run_research`` (``interface/research_service.py``):
it parses CLI options, maps a bad argument to a non-zero exit, calls the shared
orchestrator, prints the result manifest JSON, and exits with the manifest's
status. The orchestration lives in the service module so the MCP ``research``
tool can call the same tested path (spec 0002 §1).

This module deliberately does NOT use ``from __future__ import annotations`` —
typer evaluates annotations at runtime to build option metadata.
"""

import json
from pathlib import Path
from typing import Annotated

import typer

from mantis_research.core.progress import RunEvent
from mantis_research.interface.research_service import (
    _DEFAULT_SUBSTRATES,
    _TIER_STAGES,
    MISSING_PRODUCT_EXIT_CODE,
    build_config,
    missing_product,
    resume_research,
    run_research,
)

# ``build_config`` and ``_TIER_STAGES`` are re-exported here for existing
# importers (tests/integration/test_research_cmd.py, spec 0002 §1 / FM-3).
__all__ = (
    '_DEFAULT_SUBSTRATES',
    '_TIER_STAGES',
    'build_config',
    'research_cmd',
    'resume_research',
    'run_research',
)


def research_cmd(
    question: Annotated[str, typer.Argument(help='The research question')] = '',
    assurance: Annotated[
        str, typer.Option('--assurance', help='research | fast | standard | high')
    ] = 'standard',
    substrates: Annotated[
        str,
        typer.Option('--substrates', help='Comma-separated vendors (default Path B set)'),
    ] = ','.join(_DEFAULT_SUBSTRATES),
    primary: Annotated[
        str,
        typer.Option('--primary', help="Primary brief, e.g. 'openrouter:openai' or 'claude'"),
    ] = '',
    journal: Annotated[bool, typer.Option('--journal/--no-journal')] = False,
    batch_name: Annotated[str, typer.Option('--batch-name')] = '',
    dry_run: Annotated[bool, typer.Option('--dry-run')] = False,
    log_level: Annotated[str, typer.Option('--log-level')] = 'INFO',
    resume: Annotated[
        str,
        typer.Option(
            '--resume',
            help='Re-enter an existing run directory (outputs/<batch_name>), '
            'skipping the stages already done; a dry run stays a dry run',
        ),
    ] = '',
) -> None:
    """Run one research question end-to-end and print a result manifest.

    ``--resume outputs/<batch_name>`` re-enters a run that was interrupted: the
    per-stage state files already record what finished, so only the rest is
    re-attempted. The question and settings come from that run's own record, so
    no argument has to be retyped and none can silently disagree. A resume of a
    dry run is a dry run; to run it for real, give the question again.
    """
    subs = [s.strip() for s in substrates.split(',') if s.strip()]

    def announce(event: RunEvent) -> None:
        # Name the run on stderr the moment it exists, so a Ctrl-C or a killed
        # terminal still leaves the operator with the run's identity. stdout is
        # reserved for the manifest.
        if event.kind == 'run_named':
            typer.echo(
                f'run: {event.data["batch_name"]}  ->  {event.data["outputs_dir"]}', err=True
            )

    try:
        if resume:
            manifest = resume_research(
                Path(resume), dry_run=dry_run, log_level=log_level, on_event=announce
            )
        else:
            if not question.strip():
                msg = 'give a question, or --resume <run-dir> to re-enter an existing run'
                raise ValueError(msg)
            manifest = run_research(
                question,
                assurance=assurance,
                substrates=subs,
                primary=primary,
                journal=journal,
                batch_name=batch_name,
                dry_run=dry_run,
                log_level=log_level,
                on_event=announce,
            )
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=2) from exc
    typer.echo(json.dumps(manifest, indent=2))
    # Two questions, two codes. `ok` reports the stages (ADR-0011), so it is no
    # longer the whole of "did this run deliver an answer" — the sidecar is the
    # product (ADR-0003), and whether one is owed and missing is decided by
    # `missing_product`, the same call the MCP tool refuses on. Reading `ok`
    # alone made this command exit 0 over a run that path refuses.
    missing = missing_product(manifest)
    if missing is not None:
        typer.echo(f'no epistemic sidecar: {missing}', err=True)
    if not manifest['ok']:
        raise typer.Exit(code=1)
    raise typer.Exit(code=MISSING_PRODUCT_EXIT_CODE if missing is not None else 0)
