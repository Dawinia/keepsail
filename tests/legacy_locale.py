"""Running keepsail the way a machine whose locale is not UTF-8 runs it."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

SAMPLE = "中文 ✓ → —"
LEGACY = ("gbk", "cp1252")

# Runs an entry point as its console script does, with the standard streams in the
# encoding a legacy locale would have given them.
ENTRY = """
import importlib, sys
encoding, target = sys.argv[1:3]
for stream in (sys.stdin, sys.stdout, sys.stderr):
    stream.reconfigure(encoding=encoding)
module, name = target.split(":")
sys.argv = [name, *sys.argv[3:]]
sys.exit(getattr(importlib.import_module(module), name)())
"""


def plain_env(**extra: str) -> dict[str, str]:
    """This environment without what would hide the locale or forbid prompting."""
    dropped = {"PYTHONIOENCODING", "PYTHONUTF8", "CI"}
    return {**{k: v for k, v in os.environ.items() if k not in dropped}, **extra}


def run(encoding: str, *args: str, target: str = "keepsail.cli:main", cwd: Path | None = None,
        **env: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run([sys.executable, "-X", "utf8=0", "-c", ENTRY, encoding, target, *args],
                          stdin=subprocess.DEVNULL, capture_output=True, cwd=cwd,
                          env=plain_env(**env), timeout=120)
