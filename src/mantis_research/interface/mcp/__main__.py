"""Entry point: ``python -m mantis_research.interface.mcp`` (spec 0002 §2).

Starts the stdio MCP server so a Claude Code plugin (or any MCP client) can
register the ``research`` tool. In-process Python — never a blocked ``.exe`` shim
(ADR-0004).
"""

from __future__ import annotations

import argparse

from mantis_research.core import paths
from mantis_research.core.logging import configure_logging
from mantis_research.interface.mcp.server import build_server


def main() -> None:
    """Run the MCP server over stdio.

    An argument it does not know stops it before it serves, and is named on
    stderr: a misspelt ``--plugin`` that was ignored, or taken for the real one
    as an abbreviation, would put the data where nobody looks for it.
    """
    parser = argparse.ArgumentParser(
        prog='python -m mantis_research.interface.mcp',
        description='Serve the research tool over stdio.',
        allow_abbrev=False,
    )
    parser.add_argument(
        '--plugin',
        action='store_true',
        help='the server belongs to a plugin: without MANTIS_HOME, keep its data in ~/.mantis '
        'instead of the folder the code runs from',
    )
    if parser.parse_args().plugin:
        paths.open_as_plugin()
    configure_logging()
    build_server().run(transport='stdio')


if __name__ == '__main__':
    main()
