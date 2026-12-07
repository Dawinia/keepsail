"""Refresh state.yaml after an emit from the per-Change logs that changed.

state.yaml is a derived index of every Change (the gate, `change list` and the
active-Change pick read it). A refresh re-folds only the Change logs whose size
differs from the size recorded at their last fold, so its log reads do not grow
with the number of finished Changes (plan C1.2). Terminal Changes are kept as a
slim summary; unfinished ones carry their full derived state for the gate.

Concurrency: an exclusive lock on `.harness/.state.lock` serializes refreshes.
Lock order is events-before-state (emit releases a Change's `.events.lock`
before the caller refreshes); never nested.
"""
from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any

from keepsail.core.file_lock import exclusive_file_lock
from keepsail.core.paths import change_log_paths, lock_path, state_path
from keepsail.core.reducer import derive_state
from keepsail.core.state import TERMINAL_STATES, ChangeState
from keepsail.core.state_yaml import read_state_yaml, write_state_index

# The fields a terminal Change keeps in state.yaml (and `status --all` shows for it).
SUMMARY_FIELDS = ("change_id", "current_state", "framework", "last_event_id", "last_event_type",
         "last_event_at", "description", "pr_url", "merge_commit_sha")


def state_record(cs: ChangeState) -> dict[str, Any]:
    """The state.yaml entry of one Change: full while unfinished, slim when terminal."""
    full = asdict(cs)
    if cs.current_state in TERMINAL_STATES:
        return {k: full[k] for k in SUMMARY_FIELDS}
    return full


def load_change_index(workspace_root: Path) -> dict[str, ChangeState]:
    """Every Change's current summary from state.yaml, refreshed first (no full folds).

    Unfinished Changes carry their full derived state; terminal ones only the
    slim summary fields (the other fields keep their defaults).
    """
    from dataclasses import fields

    refresh_state_after_emit(workspace_root)
    data = read_state_yaml(state_path(workspace_root))
    records = data.get("changes") if isinstance(data.get("changes"), dict) else {}
    assert isinstance(records, dict)
    names = {f.name for f in fields(ChangeState)}
    return {str(cid): ChangeState(**{k: v for k, v in r.items() if k in names})
            for cid, r in records.items() if isinstance(r, dict)}


def refresh_state_after_emit(workspace_root: Path, *, full: bool = False) -> int:
    """Re-fold changed Change logs into state.yaml; returns how many were re-folded.

    `full=True` re-folds every Change log (`state rebuild`).
    """
    with exclusive_file_lock(lock_path(workspace_root, "state")):
        path = state_path(workspace_root)
        try:
            existing = read_state_yaml(path) if path.exists() else {}
        except (ValueError, OSError):
            existing = {}
        changes = existing.get("changes") if isinstance(existing.get("changes"), dict) else {}
        sizes = existing.get("log_sizes") if isinstance(existing.get("log_sizes"), dict) else {}
        assert isinstance(changes, dict) and isinstance(sizes, dict)
        if full:
            changes, sizes = {}, {}
        refolded = 0
        logs = change_log_paths(workspace_root)
        # Only Changes with a per-Change log exist after the switch (plan C1.4):
        # entries a former state.yaml carried for the single log are dropped, so
        # they are never shown or picked as the active Change.
        present = {log.parent.name for log in logs}
        changes = {cid: r for cid, r in changes.items() if cid in present}
        sizes = {cid: s for cid, s in sizes.items() if cid in present}
        for log in logs:
            cid = log.parent.name
            size = log.stat().st_size
            if not full and sizes.get(cid) == size and cid in changes:
                continue
            derived = derive_state(log).get(cid)
            refolded += 1
            sizes[cid] = size
            if derived is None:
                changes.pop(cid, None)
            else:
                changes[cid] = state_record(derived)
        latest = max((r for r in changes.values() if isinstance(r, dict)),
                     key=lambda r: str(r.get("last_event_at", "")), default=None)
        write_state_index(path, changes, log_sizes=sizes,
                          last_reduced_event_id=str((latest or {}).get("last_event_id", "")))
        return refolded
