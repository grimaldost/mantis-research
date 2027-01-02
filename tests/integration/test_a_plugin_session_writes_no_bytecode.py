"""Once a plugin's server serves, importing a module writes no bytecode.

The environment ``uv`` makes sits in the plugin's folder, and its libraries import
some of their own modules late: the HTTP client, at the first connection.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
#: Opens the server and imports ``late`` where it would start to serve.
_PROBE = """
import importlib
from mantis_research.interface.mcp import __main__ as entry, server

server.MCPServer.run = lambda *_, **__: importlib.import_module('late')
entry.main()
"""


@pytest.mark.parametrize(('flags', 'written'), [(['--plugin'], 0), ([], 1)], ids=str)
def test_a_late_import(tmp_path: Path, flags: list[str], written: int) -> None:
    (tmp_path / 'late.py').write_text('', encoding='utf-8')
    bytecode = tmp_path / 'bytecode'
    env = {name: value for name, value in os.environ.items() if name != 'PYTHONDONTWRITEBYTECODE'}
    env['PYTHONPATH'] = os.pathsep.join([str(tmp_path), str(_ROOT / 'src')])
    # In a folder of its own, so that the test writes none in the repository.
    env['PYTHONPYCACHEPREFIX'] = str(bytecode)
    done = subprocess.run(  # noqa: S603 — this interpreter, on a script of this module
        [sys.executable, '-c', _PROBE, *flags],
        env=env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert list(bytecode.rglob('paths*.pyc')), 'the opening wrote none, so the test shows nothing'
    assert len(list(bytecode.rglob('late*.pyc'))) == written
