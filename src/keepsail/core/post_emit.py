"""Refresh state.yaml after an emit from the per-Change logs that changed.

state.yaml is a derived index of every Change (the gate, `change list` and the
active-Change pick read it). A refresh re-folds only the Change logs whose size
differs from the size recorded at their last fold, so its log reads do not grow
with the number of finished Changes (plan C1.2). Terminal Changes are kept as a
slim summary; unfinished ones carry their full derived state for the gate.
Beside the entries, state.yaml keeps each Change log's report summary
(`report_summaries`, `core.report_facts`), so `report` reads state.yaml
instead of every Change log.

A command about one Change (every emit path, `status <change>`) refreshes
only that Change's entry (`change_id=`); only listing commands (`change list`,
`status` without a Change, `report`, `state rebuild`) look at every log.

Concurrency: an exclusive lock on `.harness/.state.lock` serializes refreshes.
Lock order is events-before-state (emit releases a Change's `.events.lock`
before the caller refreshes); never nested.
"""
from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any

from keepsail.core.file_lock import exclusive_file_lock
from keepsail.core.paths import change_events_path, change_log_paths, lock_path, state_path
from keepsail.core.state import TERMINAL_STATES, ChangeState
from keepsail.core.state_yaml import read_state_yaml, write_state_index

# The fields a terminal Change keeps in state.yaml (and `status --all` shows for it).
SUMMARY_FIELDS = ("change_id", "current_state", "framework", "last_event_id", "last_event_type",
         "last_event_at", "description", "pr_url", "merge_commit_sha")


REPORTS_KEY = "report_summaries"


def state_record(cs: ChangeState) -> dict[str, Any]:
    """The state.yaml entry of one Change: full while unfinished, slim when terminal."""
    full = asdict(cs)
    if cs.current_state in TERMINAL_STATES:
        return {k: full[k] for k in SUMMARY_FIELDS}
    return full


def load_index(workspace_root: Path) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """(every Change's state.yaml entry, every Change log's report summary),
    refreshed first from the logs that changed."""
    refresh_state_after_emit(workspace_root)
    data = read_state_yaml(state_path(workspace_root))
    records = data.get("changes") if isinstance(data.get("changes"), dict) else {}
    reports = data.get(REPORTS_KEY) if isinstance(data.get(REPORTS_KEY), dict) else {}
    assert isinstance(records, dict) and isinstance(reports, dict)
    return ({str(cid): r for cid, r in records.items() if isinstance(r, dict)},
            {str(cid): s for cid, s in reports.items()})


def index_state(record: dict[str, Any]) -> ChangeState:
    """The ChangeState of one state.yaml entry (slim for a terminal Change)."""
    from dataclasses import fields

    names = {f.name for f in fields(ChangeState)}
    return ChangeState(**{k: v for k, v in record.items() if k in names})


def load_change_index(workspace_root: Path) -> dict[str, ChangeState]:
    """Every Change's current summary from state.yaml, refreshed first (no full folds).

    Unfinished Changes carry their full derived state; terminal ones only the
    slim summary fields (the other fields keep their defaults).
    """
    return {cid: index_state(r) for cid, r in load_index(workspace_root)[0].items()}


def _fold(log: Path, change_id: str) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """One read of a Change log: (its index entry or None, its report summary)."""
    from keepsail.core.reducer import derive_state_from_lines
    from keepsail.core.report_facts import report_summary

    lines = log.read_bytes().decode("utf-8").splitlines(keepends=True)
    derived = derive_state_from_lines(lines).get(change_id)
    return (None if derived is None else state_record(derived),
            report_summary(lines, change_id))


def refresh_state_after_emit(workspace_root: Path, change_id: str | None = None, *,
                             full: bool = False) -> int:
    """Re-fold changed Change logs into state.yaml; returns how many were re-folded.

    With `change_id`, only that Change's log is looked at (a command about one
    Change). Without it, every Change log whose size changed is re-folded (a
    listing command). `full=True` re-folds every Change log (`state rebuild`).
    """
    with exclusive_file_lock(lock_path(workspace_root, "state")):
        path = state_path(workspace_root)
        try:
            existing = read_state_yaml(path) if path.exists() else {}
        except (ValueError, OSError):
            existing = {}
        changes = existing.get("changes") if isinstance(existing.get("changes"), dict) else {}
        sizes = existing.get("log_sizes") if isinstance(existing.get("log_sizes"), dict) else {}
        reports = (existing.get(REPORTS_KEY) if isinstance(existing.get(REPORTS_KEY), dict)
                   else {})
        assert isinstance(changes, dict) and isinstance(sizes, dict) and isinstance(reports, dict)
        if full:
            changes, sizes, reports = {}, {}, {}
        refolded = 0
        if change_id is not None and not full:
            log = change_events_path(workspace_root, change_id)
            logs = [log] if log.is_file() else []
            if not logs:
                changes.pop(change_id, None)
                sizes.pop(change_id, None)
                reports.pop(change_id, None)
        else:
            logs = change_log_paths(workspace_root)
            # Only Changes with a per-Change log exist after the switch (plan C1.4):
            # entries a former state.yaml carried for the single log are dropped, so
            # they are never shown or picked as the active Change.
            present = {log.parent.name for log in logs}
            changes = {cid: r for cid, r in changes.items() if cid in present}
            sizes = {cid: s for cid, s in sizes.items() if cid in present}
            reports = {cid: s for cid, s in reports.items() if cid in present}
        for log in logs:
            cid = log.parent.name
            size = log.stat().st_size
            # A log folded by this version has its report summary; one folded
            # before it (no summary yet) is folded again once.
            if not full and sizes.get(cid) == size and cid in reports:
                continue
            record, reports[cid] = _fold(log, cid)
            refolded += 1
            sizes[cid] = size
            if record is None:
                changes.pop(cid, None)
            else:
                changes[cid] = record
        latest = max((r for r in changes.values() if isinstance(r, dict)),
                     key=lambda r: str(r.get("last_event_at", "")), default=None)
        write_state_index(path, changes, log_sizes=sizes, report_summaries=reports,
                          last_reduced_event_id=str((latest or {}).get("last_event_id", "")))
        return refolded
