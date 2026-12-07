"""Derived per-Change summaries and the small state.yaml (plan C1.2).

Each Change keeps a derived cache next to its log,
`.harness/changes/<id>/summary.json`: the log size it was folded at, the
Change's state summary (its full derived state while unfinished, a slim summary
once terminal), its report facts (`core.report_facts`) and its latest
required-check conclusions per checked product tree (what `status` shows). It is rewritten,
atomically, only when that Change's log is re-folded, which happens only when
the log size differs from the recorded one (or the summary is missing,
unreadable or of another version: cache repair).

`.harness/state.yaml` holds only what the PreToolUse hook and the active-Change
pick read: the full derived state of every UNFINISHED Change, in the
`changes` map the hook parses (`core.state_snapshot`). Terminal Changes are
not in it, so its size does not grow with them.

A command about one Change (every emit path, `status <change>`) reads and
writes only that Change's log, its summary.json and state.yaml. Listing
commands (`change list`, `status` without a Change, `report`) read every
Change's summary.json, re-fold only a missing or stale one, and bring
state.yaml in line with the unfinished summaries. `state rebuild` rebuilds
every summary and state.yaml.

Concurrency: an exclusive lock on `.harness/.state.lock` serializes refreshes.
Lock order is events-before-state (emit releases a Change's `.events.lock`
before the caller refreshes); never nested.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, fields
from pathlib import Path
from typing import Any

import yaml

from keepsail.core.file_lock import exclusive_file_lock
from keepsail.core.log_switch import ensure_switched
from keepsail.core.paths import (
    change_dir,
    change_events_path,
    change_log_paths,
    lock_path,
    state_path,
)
from keepsail.core.state import TERMINAL_STATES, ChangeState
from keepsail.core.state_yaml import read_state_yaml, write_state_index

# The fields a terminal Change keeps in its summary (and `status --all` shows for it).
SUMMARY_FIELDS = ("change_id", "current_state", "framework", "last_event_id", "last_event_type",
         "last_event_at", "description", "pr_url", "merge_commit_sha")

SUMMARY_VERSION = "change-summary/v1"
SUMMARY_FILE = "summary.json"


def state_record(cs: ChangeState) -> dict[str, Any]:
    """The state summary of one Change: full while unfinished, slim when terminal."""
    full = asdict(cs)
    if cs.current_state in TERMINAL_STATES:
        return {k: full[k] for k in SUMMARY_FIELDS}
    return full


def _unfinished(record: object) -> bool:
    return isinstance(record, dict) and record.get("current_state") not in TERMINAL_STATES


def summary_path(workspace_root: Path, change_id: str) -> Path:
    """`.harness/changes/<id>/summary.json` — that Change's derived summary."""
    return change_dir(workspace_root, change_id) / SUMMARY_FILE


def index_state(record: dict[str, Any]) -> ChangeState:
    """The ChangeState of one state summary (slim for a terminal Change)."""
    names = {f.name for f in fields(ChangeState)}
    return ChangeState(**{k: v for k, v in record.items() if k in names})


def _read_summary(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_bytes().decode("utf-8"))
    except (OSError, ValueError):
        return None
    if (not isinstance(data, dict) or data.get("version") != SUMMARY_VERSION
            or not isinstance(data.get("log_size"), int)
            or not (data.get("state") is None or isinstance(data.get("state"), dict))
            or not isinstance(data.get("report"), dict)
            or not isinstance(data.get("checks"), dict)):
        return None
    return data


def _write_summary(path: Path, summary: dict[str, Any]) -> None:
    """Atomic write (temp file, then replace); called under the state lock."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(json.dumps(summary, sort_keys=True).encode("utf-8"))
    os.replace(tmp, path)


def _fold(log: Path, change_id: str) -> dict[str, Any]:
    """One read of a Change log: its summary (state summary or None, report facts)."""
    from keepsail.core.check_conclusions import conclusions_by_tree
    from keepsail.core.events import effective_event_lines
    from keepsail.core.reducer import derive_state_from_lines
    from keepsail.core.report_facts import report_summary
    from keepsail.core.review_verdict import read_change_events

    data = log.read_bytes()
    lines = data.decode("utf-8").splitlines(keepends=True)
    derived = derive_state_from_lines(lines).get(change_id)
    events = read_change_events(log, change_id, lines=tuple(effective_event_lines(lines)))
    return {"version": SUMMARY_VERSION, "log_size": len(data),
            "state": None if derived is None else state_record(derived),
            "report": report_summary(lines, change_id),
            "checks": conclusions_by_tree(events)}


def _current_summary(workspace_root: Path, log: Path, change_id: str, *,
                     force: bool = False) -> tuple[dict[str, Any], bool]:
    """(the Change's summary, whether its log was re-folded): the stored summary
    when its log size still matches, else a fresh fold written back."""
    path = log.parent / SUMMARY_FILE
    if not force:
        stored = _read_summary(path)
        if stored is not None and stored["log_size"] == log.stat().st_size:
            return stored, False
    summary = _fold(log, change_id)
    _write_summary(path, summary)
    return summary, True


def _read_entries(path: Path) -> dict[str, Any]:
    try:
        existing = read_state_yaml(path) if path.exists() else {}
    except (ValueError, OSError, yaml.YAMLError):
        existing = {}
    changes = existing.get("changes")
    return dict(changes) if isinstance(changes, dict) else {}


def _index_readable(path: Path) -> bool:
    try:
        return isinstance(read_state_yaml(path).get("changes"), dict) if path.is_file() else False
    except (ValueError, OSError, yaml.YAMLError):
        return False


def _write_entries(path: Path, entries: dict[str, Any]) -> None:
    entries = {cid: r for cid, r in entries.items() if _unfinished(r)}
    latest = max(entries.values(), key=lambda r: str(r.get("last_event_at", "")), default=None)
    write_state_index(path, entries,
                      last_reduced_event_id=str((latest or {}).get("last_event_id", "")))


def _refresh_all(workspace_root: Path, *, full: bool) -> tuple[dict[str, dict[str, Any]], int]:
    """Every Change's summary (stale or missing ones re-folded), and state.yaml
    brought in line with the unfinished ones. Caller holds the state lock."""
    summaries: dict[str, dict[str, Any]] = {}
    refolded = 0
    for log in change_log_paths(workspace_root):
        cid = log.parent.name
        summaries[cid], folded = _current_summary(workspace_root, log, cid, force=full)
        refolded += folded
    # Only Changes with a per-Change log exist after the switch (plan C1.4):
    # entries a former state.yaml carried for the single log are dropped.
    entries = {cid: s["state"] for cid, s in summaries.items() if _unfinished(s["state"])}
    path = state_path(workspace_root)
    if full or not path.exists() or _read_entries(path) != entries:
        _write_entries(path, entries)
    return summaries, refolded


def refresh_state_after_emit(workspace_root: Path, change_id: str | None = None, *,
                             full: bool = False) -> int:
    """Bring derived summaries and state.yaml up to date; returns how many logs were re-folded.

    With `change_id`, only that Change's log, summary and state.yaml entry are
    looked at (a command about one Change). Without it, every Change's summary
    is read and a stale one re-folded (a listing command). `full=True` re-folds
    every Change log and rewrites state.yaml (`state rebuild`).
    """
    # The one-time switch takes the state lock itself (to drop former index
    # entries); decide it before holding that non-reentrant lock.
    ensure_switched(workspace_root)
    with exclusive_file_lock(lock_path(workspace_root, "state")):
        if change_id is None or full:
            return _refresh_all(workspace_root, full=full)[1]
        log = change_events_path(workspace_root, change_id)
        path = state_path(workspace_root)
        if not _index_readable(path):
            # A missing or unreadable index is repaired from every Change's summary
            # (the disclosed cache repair); writing back only this Change would
            # hide the other unfinished Changes from the hook.
            return _refresh_all(workspace_root, full=False)[1]
        entries = _read_entries(path)
        if not log.is_file():
            if change_id in entries:
                entries.pop(change_id)
                _write_entries(path, entries)
            return 0
        summary, folded = _current_summary(workspace_root, log, change_id)
        record = summary["state"]
        before = entries.get(change_id)
        if _unfinished(record):
            entries[change_id] = record
        else:
            entries.pop(change_id, None)
        if folded or entries.get(change_id) != before or not path.exists():
            _write_entries(path, entries)
        return int(folded)


def load_summaries(workspace_root: Path) -> dict[str, dict[str, Any]]:
    """Every Change's summary (a listing command): stale or missing ones are
    rebuilt from their own log once; no current summary's log is read."""
    # The one-time switch takes the state lock itself (to drop former index
    # entries); decide it before holding that non-reentrant lock.
    ensure_switched(workspace_root)
    with exclusive_file_lock(lock_path(workspace_root, "state")):
        return _refresh_all(workspace_root, full=False)[0]


def load_index(workspace_root: Path) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """(every Change's state summary, every Change log's report facts), from the
    per-Change summaries."""
    summaries = load_summaries(workspace_root)
    return ({cid: s["state"] for cid, s in summaries.items() if isinstance(s["state"], dict)},
            {cid: s["report"] for cid, s in summaries.items()})


def load_change_index(workspace_root: Path) -> dict[str, ChangeState]:
    """Every Change's current summary state, from the per-Change summaries (no fold
    of a log whose summary is current).

    Unfinished Changes carry their full derived state; terminal ones only the
    slim summary fields (the other fields keep their defaults).
    """
    return {cid: index_state(r) for cid, r in load_index(workspace_root)[0].items()}
