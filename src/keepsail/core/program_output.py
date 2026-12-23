"""The text other programs print, decoded the same way on every machine."""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from pathlib import Path


def run_text(args: Sequence[str], *, cwd: Path | None = None,
             check: bool = False) -> subprocess.CompletedProcess[str]:
    """Run a program that prints UTF-8 and capture its output as text.

    Raises `UnicodeDecodeError` when standard output is not UTF-8. Text mode alone cannot
    be relied on for that: on Windows it decodes in a reader thread, where the error is
    lost and the output becomes `None`.
    """
    done = subprocess.run(args, cwd=cwd, capture_output=True, encoding="utf-8",
                          errors="surrogateescape", check=check)
    done.stdout.encode("utf-8", "surrogateescape").decode("utf-8")
    return done
