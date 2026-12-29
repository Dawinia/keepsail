import json
import subprocess
import sys

import click
from click.testing import CliRunner

from keepsail.cli import main

COMMAND_NAMES = [
    "adapter",
    "attest",
    "change",
    "checks",
    "doc",
    "done",
    "event",
    "gate",
    "implementation",
    "init",
    "knowledge",
    "observe",
    "on-merge",
    "plan",
    "policy",
    "pr",
    "report",
    "review",
    "sensor",
    "state",
    "status",
    "sync",
    "verification",
    "verify",
]

COMMAND_MODULES = {f"keepsail.cli.{name.replace('-', '_')}" for name in COMMAND_NAMES}

FORBIDDEN_INIT_IMPORTS = {
    "fcntl",
    "keepsail.store._writer",
    "keepsail.store._index",
    "keepsail.daemon.server",
    "keepsail.daemon.supervisor",
}


def test_version_flag():
    result = CliRunner().invoke(main, ["--version"])
    assert result.exit_code == 0
    assert "0.1.0" in result.output


def test_help_flag():
    result = CliRunner().invoke(main, ["--help"])
    assert result.exit_code == 0
    assert "keepsail" in result.output
    assert "--workspace" in result.output  # actual option must appear
    assert "--version" in result.output  # actual option must appear


def test_root_command_order_is_stable() -> None:
    assert main.list_commands(click.Context(main)) == COMMAND_NAMES


def test_root_help_lists_commands_without_importing_command_modules() -> None:
    # A fresh process: removing modules here would leave later tests with stale ones.
    code = """
import json
import sys
from click.testing import CliRunner
from keepsail.cli import main

result = CliRunner().invoke(main, ["--help"])
print(json.dumps([result.exit_code, result.output, list(sys.modules)]))
"""

    probe = subprocess.run(
        [sys.executable, "-c", code], check=True, stdout=subprocess.PIPE, encoding="utf-8"
    )
    exit_code, output, loaded = json.loads(probe.stdout)

    assert exit_code == 0
    positions = [output.index(f"  {name}") for name in COMMAND_NAMES]
    assert positions == sorted(positions)
    assert COMMAND_MODULES.intersection(loaded) == set()


def test_resolving_init_does_not_import_posix_lifecycle_modules() -> None:
    blocked = repr(FORBIDDEN_INIT_IMPORTS)
    code = f"""
import importlib.abc
import sys
import click

blocked = {blocked}

class Blocker(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname in blocked:
            raise AssertionError(f"forbidden import: {{fullname}}")
        return None

sys.meta_path.insert(0, Blocker())
from keepsail.cli import main
assert main.get_command(click.Context(main), "init") is not None
"""

    subprocess.run([sys.executable, "-c", code], check=True)


def test_resolving_adapter_does_not_import_lifecycle_writer_modules() -> None:
    code = """
import importlib.abc
import sys
import click

blocked = {
    "keepsail.store._writer",
    "keepsail.store._index",
}

class Blocker(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname in blocked:
            raise AssertionError(f"forbidden import: {fullname}")
        return None

sys.meta_path.insert(0, Blocker())
from keepsail.cli import main
assert main.get_command(click.Context(main), "adapter") is not None
"""

    subprocess.run([sys.executable, "-c", code], check=True)


def test_help_short_flag():
    result = CliRunner().invoke(main, ["-h"])
    assert result.exit_code == 0
    assert "keepsail" in result.output
    assert "--workspace" in result.output
    assert "--version" in result.output
