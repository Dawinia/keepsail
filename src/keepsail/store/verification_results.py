"""Verification run archives: the owner of `.harness/verification-results/`.

One run of the verification checks gets one `RunArchive` (`new_run`). The archive
writes each check's captured output and the run's `summary.json`, and computes the
digest of a check's archived output. The path text it returns (`output_path`,
`summary_path`) is for display and for the evidence already recorded in events and
`verify --json`; keepsail code never uses that text to locate or read a file.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from typing import Any

from keepsail.core.clock import utc_now_iso
from keepsail.store import _layout

SUMMARY_NAME = "summary.json"


@dataclass(frozen=True, eq=False)
class RunArchive:
    """One verification run's archive. Its location is private to this module."""

    _dir: Path
    _written: dict[str, list[Path]] = field(default_factory=dict)

    @property
    def text(self) -> str:
        """The archive directory as display text (`capture: both` output path)."""
        return str(self._dir)

    @property
    def summary_text(self) -> str:
        """The run's `summary.json` as display text."""
        return str(self._dir / SUMMARY_NAME)

    def prepare(self) -> None:
        """Create the archive directory (a run's checks write into it)."""
        self._dir.mkdir(parents=True, exist_ok=True)

    def write_output(self, check_id: str, suffix: str, text: str) -> str:
        """Archive one captured output of `check_id` (`<id>.<suffix>`); returns its display text."""
        self.prepare()
        path = self._dir / f"{check_id}.{suffix}"
        path.write_text(text, encoding="utf-8")
        self._written.setdefault(check_id, []).append(path)
        return str(path)

    def write_summary(self, summary: dict[str, Any]) -> None:
        self.prepare()
        (self._dir / SUMMARY_NAME).write_text(json.dumps(summary, indent=2), encoding="utf-8")

    def output_digest(self, check_id: str) -> str | None:
        """sha256 of the check's archived outputs in write order, or None when none was archived."""
        parts = self._written.get(check_id)
        if not parts:
            return None
        digest = sha256()
        for part in parts:
            if part.is_file():
                digest.update(part.name.encode("utf-8") + b"\0" + part.read_bytes() + b"\0")
        return digest.hexdigest()


def new_run(root: Path, change_id: str) -> RunArchive:
    """A fresh archive for one verification run of `change_id` (named by its start time)."""
    _layout.check_change_id(change_id)
    stamp = utc_now_iso().replace(":", "-")
    return RunArchive(_layout.verification_results(root) / change_id / stamp)
