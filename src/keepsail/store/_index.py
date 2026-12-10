"""Derived per-Change summaries and the small state.yaml: private to `keepsail.store`.

Public through `keepsail.store.changes` (plan C1.2 of the delivery-cost redesign).

Each Change keeps a derived cache next to its log (its summary): the log size it
was folded at, the Change's state summary (its full derived state while
unfinished, a slim summary once terminal), its report facts
(`core.report_facts`) and its latest required-check conclusions per checked
product tree (what `status` shows). It is rewritten, atomically, only when that
Change's log is re-folded, which happens only when the log size differs from the
recorded one (or the summary is missing, unreadable or of another version: cache
repair).

The state index (`state.yaml`) holds only what the PreToolUse hook and the
active-Change pick read: the full derived state of every UNFINISHED Change, in
the `changes` map the hook parses (`keepsail.store.state_index`). Terminal
Changes are not in it, so its size does not grow with them.

A command about one Change (every emit path, `status <change>`) reads and writes
only that Change's log, its summary and the index; after an append the caller
hands over the log value the append returned, so the log is not read again when
its size still matches. Listing commands (`change list`, `status` without a
Change, `report`) read every Change's summary, re-fold only a missing or stale
one, and bring the index in line with the unfinished summaries. `state rebuild`
rebuilds every summary and the index.

Concurrency: an exclusive lock on the state lock serializes refreshes. Lock order
is Change-before-state (an append releases its Change lock before the caller
refreshes); never nested.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, fields
from pathlib import Path
from typing import Any

import yaml

from keepsail.core.change_log import ChangeLog
from keepsail.core.clock import utc_now_iso
from keepsail.core.state import TERMINAL_STATES, ChangeState
from keepsail.store import _layout
from keepsail.store._atomic import replace_bytes
from keepsail.store._lock import exclusive_file_lock
from keepsail.store._switch import ensure_switched
from keepsail.store._writer import read_log_bytes

# The fields a terminal Change keeps in its summary (and `status --all` shows for it).
SUMMARY_FIELDS = ("change_id", "current_state", "framework", "last_event_id", "last_event_type",
         "last_event_at", "description", "pr_url", "merge_commit_sha")

SUMMARY_VERSION = "change-summary/v1"

_HEADER = (
    "# .harness/state.yaml\n"
    "# AUTO-GENERATED from .harness/changes/*/events.jsonl. DO NOT EDIT.\n"
    "# Regenerate: `keepsail state rebuild`.\n"
)


def state_record(cs: ChangeState) -> dict[str, Any]:
    """The state summary of one Change: full while unfinished, slim when terminal."""
    full = asdict(cs)
    if cs.current_state in TERMINAL_STATES:
        return {k: full[k] for k in SUMMARY_FIELDS}
    return full


def _unfinished(record: object) -> bool:
    return isinstance(record, dict) and record.get("current_state") not in TERMINAL_STATES


def index_state(record: dict[str, Any]) -> ChangeState:
    """The ChangeState of one state summary (slim for a terminal Change)."""
    names = {f.name for f in fields(ChangeState)}
    return ChangeState(**{k: v for k, v in record.items() if k in names})


# --- state.yaml serialization -----------------------------------------------------------

def write_state_yaml(path: Path, changes: dict[str, ChangeState], *,
                     last_reduced_event_id: str) -> None:
    """Atomically write a full state map (kept for `state` tooling and tests)."""
    _write_index_body(path, {cid: asdict(cs) for cid, cs in changes.items()},
                      last_reduced_event_id=last_reduced_event_id, sort=False)


def write_state_index(path: Path, records: dict[str, dict[str, Any]], *,
                      last_reduced_event_id: str) -> None:
    """Atomically write the derived state of the unfinished Changes."""
    _write_index_body(path, records, last_reduced_event_id=last_reduced_event_id, sort=True)


def _write_index_body(path: Path, records: dict[str, Any], *, last_reduced_event_id: str,
                      sort: bool) -> None:
    body: dict[str, Any] = {
        "last_reduced_event_id": last_reduced_event_id,
        "last_reduced_at": utc_now_iso(),
        "changes": dict(sorted(records.items())) if sort else records,
    }
    # Text mode, as before: the platform's line endings (the hook reads it as text).
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(_HEADER)
        yaml.safe_dump(body, f, sort_keys=False, default_flow_style=False)
    os.replace(tmp, path)  # atomic on the same filesystem


def read_state_yaml(path: Path) -> dict[str, Any]:
    """Load state.yaml and return its parsed dict (empty dict for empty file)."""
    result = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(result, dict):
        raise ValueError(
            f"state.yaml root must be a mapping, got {type(result).__name__}; "
            f"run `keepsail state rebuild` to regenerate"
        )
    return result


def read_entries(path: Path) -> dict[str, Any]:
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


def write_entries(path: Path, entries: dict[str, Any]) -> None:
    entries = {cid: r for cid, r in entries.items() if _unfinished(r)}
    latest = max(entries.values(), key=lambda r: str(r.get("last_event_at", "")), default=None)
    write_state_index(path, entries,
                      last_reduced_event_id=str((latest or {}).get("last_event_id", "")))


# --- Per-Change summaries ---------------------------------------------------------------

def logged_change_ids(root: Path) -> list[str]:
    """Every Change that has a log, sorted by id (no log is read)."""
    folder = _layout.changes_dir(root)
    if not folder.is_dir():
        return []
    return sorted(p.name for p in folder.iterdir()
                  if p.is_dir() and not p.name.startswith(".")
                  and (p / _layout.LOG_FILE).is_file())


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


def fold(log: ChangeLog) -> dict[str, Any]:
    """The summary of one log value: state summary (or None), report facts, checks."""
    from keepsail.core.check_conclusions import conclusions_by_tree
    from keepsail.core.reducer import derive_state
    from keepsail.core.report_facts import report_summary
    from keepsail.core.review_verdict import read_change_events

    derived = derive_state(log).get(log.change_id)
    events = read_change_events(log, log.change_id)
    return {"version": SUMMARY_VERSION, "log_size": log.size,
            "state": None if derived is None else state_record(derived),
            "report": report_summary(list(log.lines), log.change_id),
            "checks": conclusions_by_tree(events)}


def _log_size(root: Path, change_id: str) -> int | None:
    try:
        return _layout.change_log(root, change_id).stat().st_size
    except FileNotFoundError:
        return None


def _current_summary(root: Path, change_id: str, *, force: bool = False,
                     after: ChangeLog | None = None) -> tuple[dict[str, Any], bool]:
    """(the Change's summary, whether its log was re-folded): the stored summary
    when its log size still matches, else a fresh fold written back. A fold uses
    `after` (the value an append returned) when it is the whole current log;
    otherwise the log is read once."""
    path = _layout.change_summary(root, change_id)
    size = _log_size(root, change_id)
    if not force:
        stored = _read_summary(path)
        if stored is not None and stored["log_size"] == size:
            return stored, False
    if after is not None and after.change_id == change_id and after.size == size:
        log = after
    else:
        log = ChangeLog(root, change_id, read_log_bytes(_layout.change_log(root, change_id)))
    summary = fold(log)
    replace_bytes(path, json.dumps(summary, sort_keys=True).encode("utf-8"))
    return summary, True


def _refresh_all(root: Path, *, full: bool, only: str | None = None,
                 after: ChangeLog | None = None) -> tuple[dict[str, dict[str, Any]], int]:
    """Every Change's summary, and the index brought in line with the unfinished ones.
    Caller holds the state lock.

    Without `only` (a listing command), a stale or missing summary is re-folded.
    With `only` (the index repair inside a command about one Change), only that
    Change's summary may be re-folded (from `after` when it is the whole log); every
    other Change contributes its stored summary as it is, stale or not, and one with
    no readable summary is left out, exactly as the ordinary one-Change refresh
    leaves other Changes' entries alone: a command about one Change reads only that
    Change's log (`d-events-per-change-append-only`). The next listing command
    re-folds the others."""
    summaries: dict[str, dict[str, Any]] = {}
    refolded = 0
    for cid in logged_change_ids(root):
        if only is not None and cid != only:
            stored = _read_summary(_layout.change_summary(root, cid))
            if stored is not None:
                summaries[cid] = stored
            continue
        summaries[cid], folded = _current_summary(root, cid, force=full, after=after)
        refolded += folded
    # Only Changes with a per-Change log exist after the switch (plan C1.4):
    # entries a former state.yaml carried for the single log are dropped.
    entries = {cid: s["state"] for cid, s in summaries.items() if _unfinished(s["state"])}
    path = _layout.state_index(root)
    if full or not path.exists() or read_entries(path) != entries:
        write_entries(path, entries)
    return summaries, refolded


def refresh(root: Path, change_id: str | None = None, *, full: bool = False,
            after: ChangeLog | None = None) -> int:
    """Bring derived summaries and the index up to date; returns how many logs were re-folded.

    With `change_id`, only that Change's log, summary and index entry are looked at
    (a command about one Change); `after` is the log value its append returned.
    Without it, every Change's summary is read and a stale one re-folded (a listing
    command). `full=True` re-folds every Change log and rewrites the index.
    """
    # The one-time switch takes the state lock itself (to drop former index
    # entries); decide it before holding that non-reentrant lock.
    ensure_switched(root)
    with exclusive_file_lock(_layout.state_lock(root)):
        if change_id is None or full:
            return _refresh_all(root, full=full)[1]
        path = _layout.state_index(root)
        if not _index_readable(path):
            # A missing or unreadable index is repaired from every Change's stored
            # summary (the disclosed cache repair); writing back only this Change
            # would hide the other unfinished Changes from the hook. Only this
            # Change's log may be folded.
            return _refresh_all(root, full=False, only=change_id, after=after)[1]
        entries = read_entries(path)
        if _log_size(root, change_id) is None:
            if change_id in entries:
                entries.pop(change_id)
                write_entries(path, entries)
            return 0
        summary, folded = _current_summary(root, change_id, after=after)
        record = summary["state"]
        before = entries.get(change_id)
        if _unfinished(record):
            entries[change_id] = record
        else:
            entries.pop(change_id, None)
        if folded or entries.get(change_id) != before or not path.exists():
            write_entries(path, entries)
        return int(folded)


def load_summaries(root: Path) -> dict[str, dict[str, Any]]:
    """Every Change's summary (a listing command): stale or missing ones are
    rebuilt from their own log once; no current summary's log is read."""
    ensure_switched(root)
    with exclusive_file_lock(_layout.state_lock(root)):
        return _refresh_all(root, full=False)[0]
