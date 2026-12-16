"""The workspace's runtime area at `init`: whether it exists, and creating it.

This is the light face of the Change records' owner for `init` (the former single
log is a Change-record file); the other stores create their own
areas (`verification_results.ensure_area`, `operation_log.ensure_area`). It imports
only light modules: `init` and its plan load it without the Change writer, the index
or the file locks.
"""
from __future__ import annotations

from pathlib import Path

from keepsail.core.paths import directory_at, file_at
from keepsail.store import _layout, operation_log, verification_results


def has_runtime_area(root: Path) -> bool:
    """Whether this workspace already holds Change records (former or per-Change)."""
    return file_at(_layout.legacy_log(root)) or directory_at(_layout.changes_dir(root))


def init_runtime_area(root: Path) -> None:
    """Create the runtime area for a new workspace (`keepsail init`).

    Creates the empty former single log, as before, so the one-time switch finds
    no history to carry over; the verification-results and operation-logs owners
    create their own directories.
    """
    _layout.harness(root).mkdir(parents=True, exist_ok=True)
    _layout.legacy_log(root).touch()
    verification_results.ensure_area(root)
    operation_log.ensure_area(root)


def init_display_text() -> str:
    """For `init`'s plan display: the former log as workspace-relative display text."""
    return _layout.legacy_log(Path(".")).as_posix()


def init_preview(root: Path) -> dict[str, bytes]:
    """The current bytes of the file `init_display_text` names, keyed by that text;
    empty when the file is absent."""
    path = _layout.legacy_log(root)
    return {init_display_text(): path.read_bytes()} if file_at(path) else {}
