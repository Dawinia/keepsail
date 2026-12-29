"""Every Change ever made, finished ones included: for questions about the past.

Everything here takes time in proportion to all past Changes. A question about the
current work or about one Change is answered by `keepsail.store.changes`, which leaves
finished Changes closed. The import contract `history-by-name` in `.importlinter` names
the command files that may import this module: add one only when its question really is
about past Changes.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from keepsail.core.change_log import ChangeLog
from keepsail.core.state import ChangeState
from keepsail.store import _index, changes
from keepsail.store._index import load_summaries, rebuild

__all__ = [
    "change_ids",
    "load_change_index",
    "load_index",
    "load_summaries",
    "read_all",
    "rebuild",
]


def change_ids(root: Path) -> list[str]:
    """Every Change that has a log, sorted by id (no log is read)."""
    changes.ensure_switched(root)
    return _index.logged_change_ids(root)


def read_all(root: Path) -> list[ChangeLog]:
    """Every Change's log value, sorted by Change id (one read each).

    For tools about the logs themselves (`event` listing, `state verify`); listing
    commands use the summaries instead.
    """
    return [changes.read(root, cid) for cid in change_ids(root)]


def load_index(root: Path) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """(every Change's state summary, every Change log's report facts), from the
    per-Change summaries."""
    summaries = load_summaries(root)
    return ({cid: s["state"] for cid, s in summaries.items() if isinstance(s["state"], dict)},
            {cid: s["report"] for cid, s in summaries.items()})


def load_change_index(root: Path) -> dict[str, ChangeState]:
    """Every Change's current summary state (no fold of a log whose summary is current).

    Unfinished Changes carry their full derived state; terminal ones only the
    slim summary fields (the other fields keep their defaults).
    """
    return {cid: changes.index_state(r) for cid, r in load_index(root)[0].items()}
