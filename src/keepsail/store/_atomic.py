"""Atomic file replacement for runtime stores: private to `keepsail.store`."""
from __future__ import annotations

import os
from pathlib import Path


def replace_bytes(path: Path, data: bytes) -> None:
    """Write `data` to a sibling temp file, then replace `path` with it.

    A reader sees either the old or the new content, never a partial one
    (same-filesystem rename; not on network filesystems).
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)
