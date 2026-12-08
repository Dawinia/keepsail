"""`status` spells out each required check's state, naming a timeout (plan C6.3)."""

from __future__ import annotations

import click
from click.testing import CliRunner

from keepsail.cli.status import _echo_required_checks


def test_each_required_check_is_listed_with_its_failure_status() -> None:
    details = {"candidate_commit": "c" * 40, "checks": [
        {"source": "user", "id": "pytest", "origin": "local", "state": "failed",
         "status": "timeout"},
        {"source": "user", "id": "ruff", "origin": "ci", "state": "no conclusion",
         "status": "no_conclusion"},
        {"source": "user", "id": "mypy", "origin": "ci", "state": "passed", "status": "pass"},
        {"source": "user", "id": "docs", "origin": "local", "state": "not checked",
         "status": None},
    ]}

    @click.command()
    def show() -> None:
        _echo_required_checks(details)

    out = CliRunner().invoke(show).output
    assert "user/pytest [local]: failed (timeout)" in out
    assert "user/ruff [ci]: no conclusion" in out
    assert "user/mypy [ci]: passed" in out
    assert "user/docs [local]: not checked" in out
