"""A run that is not found: say where it was looked for, and how to bring it.

The data root depends on how the server was opened, and runs written before it
moved stay where they were written. A caller that sees an empty list, or "no run
record", has no way to tell a lost run from one in another folder.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest

from mantis_research.core import paths
from mantis_research.core.settings import settings
from mantis_research.interface.mcp.server import research_status
from mantis_research.interface.research_service import resolve_resume_dir

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def data_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    root = tmp_path / 'data'
    monkeypatch.setattr(settings, 'MANTIS_HOME', str(root))
    return root


@pytest.fixture
def code(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """The folder the package runs from, which is not where its data goes."""
    folder = tmp_path / 'plugins' / 'mantis-research'
    (folder / '.claude-plugin').mkdir(parents=True)
    (folder / '.claude-plugin' / 'plugin.json').write_text('{}', encoding='utf-8')
    (folder / 'pyproject.toml').write_text('', encoding='utf-8')
    module = folder / 'src' / 'mantis_research' / 'core' / 'paths.py'
    monkeypatch.setattr(paths, '__file__', str(module))
    return folder


def _leave(run_dir: Path, **fields: Any) -> Path:
    run_dir.mkdir(parents=True)
    record = {'batch_name': run_dir.name, 'status': 'complete', 'ok': True, **fields}
    (run_dir / 'run.json').write_text(json.dumps(record), encoding='utf-8')
    return run_dir


def _words(answer: dict[str, Any]) -> str:
    """Everything the answer says in words, with one kind of slash.

    The ``data_root`` and ``outputs_dir`` fields are left out: a path on its own
    does not tell the caller what to do with it.
    """
    told = [v for k, v in answer.items() if isinstance(v, str) and k not in _PATHS]
    return '\n'.join(told).replace('\\', '/')


_PATHS = {'data_root', 'outputs_dir', 'state'}


class TestTheStatusOfARunThatIsNotThere:
    async def test_an_empty_list_says_where_it_looked_and_how_to_bring_a_run(
        self, data_root: Path
    ) -> None:
        listing = await research_status()
        assert listing['runs'] == []
        assert data_root.as_posix() in _words(listing)
        assert 'MANTIS_HOME' in _words(listing)

    @pytest.mark.parametrize('where', ['under-the-root', 'somewhere-else'])
    async def test_an_unknown_directory_says_where_runs_are_and_how_to_bring_one(
        self, data_root: Path, tmp_path: Path, where: str
    ) -> None:
        folder = data_root / 'outputs' if where == 'under-the-root' else tmp_path / 'elsewhere'
        status = await research_status(str(folder / 'research-lost'))
        assert status['state'] == 'unknown'
        assert data_root.as_posix() in _words(status)
        assert 'MANTIS_HOME' in _words(status)


class TestTheStatusOfARunThatIsThere:
    """Passes before the change, and has to keep passing."""

    async def test_a_list_with_runs_carries_no_advice(self, data_root: Path) -> None:
        _leave(data_root / 'outputs' / 'research-here')
        listing = await research_status()
        assert [run['batch_name'] for run in listing['runs']] == ['research-here']
        assert 'MANTIS_HOME' not in json.dumps(listing)

    async def test_a_run_in_the_codes_folder_is_still_reported_by_its_path(
        self, data_root: Path, code: Path
    ) -> None:
        # Reading a record needs no data root: the path names the run.
        status = await research_status(str(_leave(code / 'outputs' / 'research-old')))
        assert status['state'] == 'finished'
        assert 'MANTIS_HOME' not in json.dumps(status)


class TestResumingARunLeftInTheCodesFolder:
    def test_the_refusal_says_where_it_looked_and_both_ways_to_bring_it(
        self, data_root: Path, code: Path
    ) -> None:
        run_dir = _leave(code / 'outputs' / 'research-old')
        with pytest.raises(ValueError, match='not inside the outputs root') as refused:
            resolve_resume_dir(run_dir)
        said = str(refused.value).replace('\\', '/')
        assert data_root.resolve().as_posix() in said
        assert f'MANTIS_HOME={code.resolve().as_posix()}' in said
        for tree in ('outputs', 'state', 'transcripts'):
            assert f'{tree}/research-old' in said

    def test_the_refusal_warns_of_no_deletion(self, data_root: Path, code: Path) -> None:
        # Claude Code deletes old versions from its cache; this folder is not in it.
        run_dir = _leave(code / 'outputs' / 'research-old')
        with pytest.raises(ValueError, match='MANTIS_HOME') as refused:
            resolve_resume_dir(run_dir)
        said = str(refused.value).lower()
        assert 'cache directory' not in said
        assert 'prune' not in said

    def test_another_copy_of_the_plugin_gets_the_same_answer(
        self, data_root: Path, code: Path, tmp_path: Path
    ) -> None:
        # A plugin updated into a new folder leaves its runs in the one before,
        # which is not the folder this code runs from, nor in any cache.
        previous = tmp_path / 'plugins' / 'mantis-research-0.11'
        (previous / '.claude-plugin').mkdir(parents=True)
        (previous / '.claude-plugin' / 'plugin.json').write_text('{}', encoding='utf-8')
        run_dir = _leave(previous / 'outputs' / 'research-old')
        with pytest.raises(ValueError, match='not inside the outputs root') as refused:
            resolve_resume_dir(run_dir)
        said = str(refused.value).replace('\\', '/')
        assert data_root.resolve().as_posix() in said
        assert f'MANTIS_HOME={previous.resolve().as_posix()}' in said
        assert f'MANTIS_HOME={code.resolve().as_posix()}' not in said.split()
        for tree in ('outputs', 'state', 'transcripts'):
            assert f'{tree}/research-old' in said

    def test_a_folder_that_holds_no_code_gets_no_advice(
        self, data_root: Path, code: Path, tmp_path: Path
    ) -> None:
        # Passes before the change: the run is not an old one of this tool's.
        stray = _leave(tmp_path / 'somewhere' / 'outputs' / 'research-old')
        with pytest.raises(ValueError, match='not inside the outputs root') as refused:
            resolve_resume_dir(stray)
        assert 'MANTIS_HOME' not in str(refused.value)

    def test_with_the_data_in_the_codes_folder_the_run_resolves(
        self, code: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Passes before the change: a checkout used by hand keeps its runs.
        monkeypatch.setattr(settings, 'MANTIS_HOME', None)
        run_dir = _leave(code / 'outputs' / 'research-old')
        assert resolve_resume_dir(run_dir) == run_dir.resolve()
