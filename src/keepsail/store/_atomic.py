"""Atomic file replacement for runtime stores: private to `keepsail.store`."""
from __future__ import annotations

import os
import time
from pathlib import Path


def replace_bytes(path: Path, data: bytes) -> None:
    """Write `data` to a sibling temp file, then replace `path` with it. The directory
    must be there: making it here could bring back one that was just removed.

    A reader sees either the old or the new content, never a partial one
    (same-filesystem rename; not on network filesystems).
    """
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    _replace(tmp, path)


def _replace(tmp: Path, path: Path) -> None:
    """Windows refuses to replace a file while another process has it open; readers
    (the PreToolUse hook takes no lock) hold one for an instant, so try again."""
    for attempt in range(8):
        try:
            os.replace(tmp, path)
            return
        except PermissionError as exc:
            if getattr(exc, "winerror", None) not in {5, 32} or attempt == 7:
                raise
            time.sleep(0.005 * 2 ** attempt)
