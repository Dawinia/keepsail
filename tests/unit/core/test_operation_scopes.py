"""Every operation entry opens one Git-fact scope (plan C6.2).

A CLI command, a hook invocation and one framework-observer pass each reuse
immutable Git facts and resolve the trusted base once; nothing leaks between
two operations.
"""

from __future__ import annotations

from pathlib import Path

import click
from click.testing import CliRunner

from keepsail.core.git_facts import active_cache


def test_a_cli_command_runs_inside_one_scope_that_ends_with_it(monkeypatch):
    from keepsail.cli import main

    seen = []

    @click.command("probe-scope")
    def probe() -> None:
        seen.append(active_cache())

    monkeypatch.setitem(main.commands, "probe-scope", probe)
    runner = CliRunner()
    assert runner.invoke(main, ["probe-scope"]).exit_code == 0
    assert runner.invoke(main, ["probe-scope"]).exit_code == 0
    assert seen[0] is not None and seen[1] is not None and seen[0] is not seen[1]
    assert active_cache() is None


def test_a_hook_invocation_runs_inside_one_scope(monkeypatch):
    from keepsail.daemon import hook_entry

    seen = []
    monkeypatch.setattr(hook_entry, "_main", lambda: seen.append(active_cache()))
    hook_entry.main()
    assert seen and seen[0] is not None
    assert active_cache() is None


def test_one_framework_observer_pass_runs_inside_one_scope(tmp_path: Path):
    from keepsail.daemon.framework_observer import _observe_and_emit

    seen = []

    class Probe:
        name = "probe"

        def observe(self, root):
            seen.append(active_cache())
            return iter(())

    _observe_and_emit(Probe(), tmp_path)  # type: ignore[arg-type]
    assert seen and seen[0] is not None
    assert active_cache() is None
