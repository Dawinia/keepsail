"""The workspace's runtime area as a whole: whether it exists, and creating it at `init`.

Deliberately light (it imports only the private layout): `init` and its plan load it
without the Change writer, the index or the file locks.
"""
from __future__ import annotations

from pathlib import Path

from keepsail.store import _layout


def has_runtime_area(root: Path) -> bool:
    """Whether this workspace already holds Change records (former or per-Change)."""
    return _layout.legacy_log(root).is_file() or _layout.changes_dir(root).is_dir()


def init_runtime_area(root: Path) -> None:
    """Create the runtime area for a new workspace (`keepsail init`).

    Creates the empty former single log, as before, so the one-time switch finds
    no history to carry over, and the verification-results and operation-logs
    directories.
    """
    _layout.harness(root).mkdir(parents=True, exist_ok=True)
    _layout.legacy_log(root).touch()
    _layout.verification_results(root).mkdir(exist_ok=True)
    _layout.operation_logs(root).mkdir(exist_ok=True)


def init_display_texts() -> tuple[str, str]:
    """For `init`'s plan display: the former log and the state index as
    workspace-relative display text."""
    here = Path(".")
    return (_layout.legacy_log(here).as_posix(), _layout.state_index(here).as_posix())


def init_preview(root: Path) -> dict[str, bytes]:
    """The current bytes of the files `init_display_texts` names, keyed by that
    text; an absent file is left out."""
    found: dict[str, bytes] = {}
    for text, path in zip(init_display_texts(),
                          (_layout.legacy_log(root), _layout.state_index(root)), strict=True):
        if path.is_file():
            found[text] = path.read_bytes()
    return found
