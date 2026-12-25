"""``mantis`` CLI entry point — typer-based subcommand dispatcher.

Subcommands::

    mantis run claude          <config>  [--force --only IDS --parallel N --dry-run]
    mantis run gemini          <config>  [...]
    mantis run openrouter      <config>  [...]
    mantis run synthesis       <config>  [...]
    mantis run journal-passes  <config>  [...]
    mantis run falsification   <config>  [...]
    mantis run claude-prior    <config>  [...]
    mantis run evaluation      <config>  [...]
    mantis research            <question> [--assurance TIER --substrates LIST ...]
    mantis research            --resume <run-dir>
    mantis monitor             <stage>   [--poll-seconds N]
    mantis monitor             --snapshot <config>
    mantis version
    mantis --version

``mantis status <config>`` was folded into ``mantis monitor --snapshot
<config>`` — one progress surface rather than two competing for the job
(ADR-0010).
"""

from __future__ import annotations

from typing import Annotated

import typer

from mantis_research.interface.cli.monitor import monitor_cmd
from mantis_research.interface.cli.research import research_cmd
from mantis_research.interface.cli.run import app as run_app

app = typer.Typer(
    name='mantis',
    no_args_is_help=True,
    help=(
        'Multi-model research pipeline harness - Claude + Gemini + OpenRouter, '
        'with synthesis, journal-augmentation, falsification, and evaluation stages.'
    ),
)

app.add_typer(run_app, name='run')
app.command(name='research')(research_cmd)
app.command(name='monitor')(monitor_cmd)


def _version_line() -> str:
    from mantis_research import __version__

    return f'mantis-research {__version__}'


def _print_version(requested: bool) -> None:
    if requested:
        typer.echo(_version_line())
        raise typer.Exit


# No docstring: it would replace the application's help text above.
@app.callback()
def _root(
    show_version: Annotated[
        bool,
        typer.Option(
            '--version',
            callback=_print_version,
            is_eager=True,
            help='Print the package version and exit.',
        ),
    ] = False,
) -> None:
    pass


@app.command(name='version')
def version() -> None:
    """Print the package version."""
    typer.echo(_version_line())


if __name__ == '__main__':
    app()
