"""Writing the derived caches of the Change records: private to `keepsail.store`.

Public through `keepsail.store.changes` (plan C1.2 of the delivery-cost redesign).

Each Change keeps a derived cache next to its log (its summary): the log size it
was folded at, the Change's state summary (its full derived state while
unfinished, a slim summary once terminal), its report facts
(`core.report_facts`) and its latest required-check conclusions per checked
product tree (what `status` shows). It is rewritten, atomically, only when that
Change's log is re-folded, which happens only when the log size differs from the
recorded one (or the summary is not exactly what is written now: cache repair).

The list of finished Changes lets the PreToolUse hook and the active-Change pick
(`keepsail.store.governing`) leave those Changes' files closed. It records only
what cannot stop being true, so losing it or missing an entry costs time, never an
answer. How both are read is `_summary`'s.

A command about one Change (every emit path, `status <change>`) reads and writes
only that Change's log, its summary and its entry in the list; after an append the
caller hands over the log value the append returned, so the log is not read again
when its size still matches. Listing commands (`change list`, `status` when no Change
is named, `report`) read every Change's summary, re-fold only a missing or stale
one, and complete the list. `state rebuild` rebuilds every summary and the list.

Concurrency: an exclusive lock on the state lock serializes refreshes. Lock order
is Change-before-state (an append releases its Change lock before the caller
refreshes); never nested.
"""
from __future__ import annotations

import json
from dataclasses import asdict, fields
from pathlib import Path
from typing import Any

from keepsail.core.change_log import ChangeLog
from keepsail.core.state import TERMINAL_STATES, ChangeState
from keepsail.store import _layout
from keepsail.store._atomic import replace_bytes
from keepsail.store._lock import exclusive_file_lock
from keepsail.store._summary import (
    FINISHED_VERSION,
    SUMMARY_FIELDS,
    SUMMARY_VERSION,
    read_finished,
    read_summary,
)
from keepsail.store._switch import ensure_switched
from keepsail.store._writer import read_log_bytes


def state_record(cs: ChangeState) -> dict[str, Any]:
    """The state summary of one Change: full while unfinished, slim when terminal."""
    full = asdict(cs)
    if cs.current_state in TERMINAL_STATES:
        return {k: full[k] for k in SUMMARY_FIELDS}
    return full


def _finished(record: object) -> bool:
    return isinstance(record, dict) and record.get("current_state") in TERMINAL_STATES


def index_state(record: dict[str, Any]) -> ChangeState:
    """The ChangeState of one state summary (slim for a terminal Change)."""
    names = {f.name for f in fields(ChangeState)}
    return ChangeState(**{k: v for k, v in record.items() if k in names})


# --- The list of finished Changes -------------------------------------------------------

def _write_finished(root: Path, finished: frozenset[str]) -> None:
    replace_bytes(_layout.finished_changes(root), json.dumps(
        {"version": FINISHED_VERSION, "changes": sorted(finished)}).encode("utf-8"))


def _note_finished(root: Path, change_id: str, finished: bool) -> None:
    """Bring one Change's entry in line with its state; the others are kept."""
    known = read_finished(root) or frozenset()
    if finished != (change_id in known):
        _write_finished(root, known | {change_id} if finished else known - {change_id})


# --- Per-Change summaries ---------------------------------------------------------------

def logged_change_ids(root: Path) -> list[str]:
    """Every Change that has a log, sorted by id (no log is read)."""
    folder = _layout.changes_dir(root)
    if not folder.is_dir():
        return []
    return sorted(p.name for p in folder.iterdir()
                  if p.is_dir() and not p.name.startswith(".")
                  and (p / _layout.LOG_FILE).is_file())


def fold(log: ChangeLog) -> dict[str, Any]:
    """The summary of one log value: state summary (or None), report facts, checks."""
    from keepsail.core.check_conclusions import conclusions_by_tree
    from keepsail.core.reducer import derive_state
    from keepsail.core.report_facts import report_summary
    from keepsail.core.review_verdict import read_change_events

    states = derive_state(log)
    # A log that also holds another Change's events stands for neither: no state, so
    # the Change is neither listed nor recorded as finished.
    derived = states.get(log.change_id) if len(states) == 1 else None
    events = read_change_events(log, log.change_id)
    return {"version": SUMMARY_VERSION, "log_size": log.size,
            "state": None if derived is None else state_record(derived),
            "report": report_summary(list(log.lines), log.change_id),
            "checks": {tree: found for tree, found in conclusions_by_tree(events).items()
                       if _usable_conclusions(found["check_conclusions"])}}


def _usable_conclusions(value: object) -> bool:
    """Whether `status` can show these conclusions; kept ones always are, so a summary
    with others was not written by this code and is folded again."""
    from keepsail.core.approval import ApprovalError
    from keepsail.core.check_conclusions import validate_conclusions

    try:
        validate_conclusions(value)
    except ApprovalError:
        return False
    return True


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
        stored = read_summary(root, change_id)
        if (stored is not None and stored["log_size"] == size and all(
                _usable_conclusions(found["check_conclusions"])
                for found in stored["checks"].values())):
            return stored, False
    if after is not None and after.change_id == change_id and after.size == size:
        log = after
    else:
        log = ChangeLog(root, change_id, read_log_bytes(_layout.change_log(root, change_id)))
    summary = fold(log)
    replace_bytes(path, json.dumps(summary, sort_keys=True).encode("utf-8"))
    return summary, True


def _refresh_all(root: Path, *, full: bool) -> tuple[dict[str, dict[str, Any]], int]:
    """Every Change's summary (stale or missing ones re-folded), and the list of
    finished Changes completed from them. Caller holds the state lock."""
    summaries: dict[str, dict[str, Any]] = {}
    refolded = 0
    for cid in logged_change_ids(root):
        summaries[cid], folded = _current_summary(root, cid, force=full)
        refolded += folded
    finished = frozenset(cid for cid, s in summaries.items() if _finished(s["state"]))
    if read_finished(root) != finished:
        _write_finished(root, finished)
    return summaries, refolded


def refresh(root: Path, change_id: str | None = None, *, full: bool = False,
            after: ChangeLog | None = None) -> int:
    """Bring the derived caches up to date; returns how many logs were re-folded.

    With `change_id`, only that Change's log, summary and list entry are looked at
    (a command about one Change); `after` is the log value its append returned.
    Without it, every Change's summary is read and a stale one re-folded (a listing
    command). `full=True` re-folds every Change log.
    """
    ensure_switched(root)
    with exclusive_file_lock(_layout.state_lock(root)):
        if change_id is None or full:
            return _refresh_all(root, full=full)[1]
        if _log_size(root, change_id) is None:
            return 0
        summary, folded = _current_summary(root, change_id, after=after)
        _note_finished(root, change_id, _finished(summary["state"]))
        return int(folded)


def load_summaries(root: Path, change_id: str | None = None) -> dict[str, dict[str, Any]]:
    """Every Change's summary (a listing command): stale or missing ones are
    rebuilt from their own log once; no current summary's log is read. With
    CHANGE_ID only that Change's files are looked at."""
    ensure_switched(root)
    with exclusive_file_lock(_layout.state_lock(root)):
        if change_id is None:
            return _refresh_all(root, full=False)[0]
        if _log_size(root, change_id) is None:
            return {}
        return {change_id: _current_summary(root, change_id)[0]}
