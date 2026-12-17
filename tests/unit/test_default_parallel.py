"""Which pytest runs are spread over several processes by default (`tests/conftest.py`)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from tests.conftest import default_workers


def run(args: list[str], *, xdist: bool = True, environ: dict[str, str] | None = None,
        cpus: int | None = 12, worker: bool = False, **options: Any) -> int | None:
    option = {"usepdb": False, "collectonly": False, "numprocesses": None, "dist": "no",
              "tx": [], "distload": False, **options}
    config = SimpleNamespace(
        args=args, option=SimpleNamespace(**option),
        pluginmanager=SimpleNamespace(hasplugin=lambda name: xdist and name == "xdist"))
    if worker:
        config.workerinput = {}
    return default_workers(config, environ or {}, cpus)


def test_a_directory_runs_in_parallel_and_a_file_does_not(tmp_path) -> None:
    file = tmp_path / "test_a.py"
    file.touch()
    assert run([str(tmp_path)]) == 6
    assert run([str(file), str(tmp_path)]) == 6
    assert run([str(file)]) is None
    assert run([f"{file}::test_x"]) is None


@pytest.mark.parametrize("chosen", [
    {"numprocesses": 0}, {"numprocesses": 4}, {"dist": "loadfile"}, {"tx": ["popen"]},
    {"distload": True}, {"usepdb": True}, {"collectonly": True}, {"xdist": False},
    {"environ": {"GITHUB_ACTIONS": "true"}}, {"worker": True}, {"cpus": 2}, {"cpus": None},
], ids=str)
def test_a_run_that_chose_otherwise_is_left_alone(tmp_path, chosen) -> None:
    assert run([str(tmp_path)], **chosen) is None
