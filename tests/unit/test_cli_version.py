"""``mantis --version`` and ``mantis version`` report the same thing."""

from __future__ import annotations

import re

from typer.testing import CliRunner

from mantis_research import __version__
from mantis_research.interface.cli import app

_ANSI = re.compile(r'\x1b\[[0-9;]*m')


def _plain(output: str) -> str:
    """Help output without the colour and box wrapping a terminal adds."""
    return ' '.join(_ANSI.sub('', output).replace('│', ' ').split())


def test_the_option_prints_what_the_subcommand_prints() -> None:
    option = CliRunner().invoke(app, ['--version'])
    command = CliRunner().invoke(app, ['version'])
    assert (option.exit_code, command.exit_code) == (0, 0), option.output
    assert option.output == command.output == f'mantis-research {__version__}\n'


def test_help_keeps_the_description_and_lists_the_option() -> None:
    result = CliRunner().invoke(app, ['--help'])
    assert result.exit_code == 0
    assert 'Multi-model research pipeline harness' in _plain(result.output)
    assert '--version' in _plain(result.output)


def test_no_argument_still_shows_the_help() -> None:
    result = CliRunner().invoke(app, [])
    assert result.exit_code == 2
    assert 'Multi-model research pipeline harness' in _plain(result.output)
