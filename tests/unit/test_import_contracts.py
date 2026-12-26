"""Every contract in .importlinter holds, so a required check (pytest) guards them all."""

import configparser
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONTRACTS = {"core-is-base", "core-without-store", "store-private", "core-acyclic",
             "daemon-without-cli"}


def test_import_contracts_hold():
    config = configparser.ConfigParser()
    config.read(ROOT / ".importlinter", encoding="utf-8")
    declared = {name.rsplit(":", 1)[1] for name in config.sections() if ":contract:" in name}
    assert declared == CONTRACTS
    run = subprocess.run(
        [sys.executable, "-c", "from importlinter.cli import lint_imports_command as c; c()",
         "--config", str(ROOT / ".importlinter"), "--no-cache"],
        cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONUTF8": "1"},
        capture_output=True, text=True, encoding="utf-8")
    assert run.returncode == 0, run.stdout + run.stderr
