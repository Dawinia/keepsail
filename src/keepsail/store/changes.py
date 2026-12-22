"""Change records: the one owner of every Change's log and of what is derived from it.

Callers name a Change by id and get values:

- `read(root, change)` — one read of that Change's log, as a `ChangeLog` value
  (state, events, knowledge inputs, report facts and check conclusions are all
  derived from it without reading again);
- `append(root, events)` — validates under the Change's lock against what it
  reads there, appends, and returns the log value after the append;
- `governing_change(root)` — which unfinished Change governs the work, and its state
  (`keepsail.store.governing`, which the PreToolUse hook loads on its own);
- `refresh(root, change, after=...)` — brings that Change's derived caches up to
  date from the value an append returned;
- listing (`change_ids`, `read_all`, `load_summaries`, ...) and the one-time
  switch from the former single log.

Where the logs live, how they are locked and how a read stays consistent is
decided only here (and in the private modules of this package). Consistency is
unchanged: an unlocked read sees a complete prefix at one instant (a trailing
incomplete line is handled as before), an append validates and appends under one
lock, and the lock order is Change-before-state, never nested.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from keepsail.core.change_log import ChangeLog
from keepsail.core.emit_validation import EmitPreconditionError
from keepsail.core.events import Event
from keepsail.core.merged_change import MergeFinding, find_merge
from keepsail.core.paths import file_at
from keepsail.core.state import ChangeState
from keepsail.store import _index, _layout, _writer, governing
from keepsail.store._index import index_state, load_summaries, refresh, state_record
from keepsail.store._summary import SUMMARY_FIELDS
from keepsail.store._switch import (
    SWITCH_VERSION,
    LogSwitchError,
    ensure_switched,
    open_legacy_changes,
    read_switch_record,
    switch_abandoning,
    switch_recorded,
)
from keepsail.store._writer import AppendUncertain, LogUnreadable
from keepsail.store.governing import NotEstablished
from keepsail.store.runtime_area import has_runtime_area, init_runtime_area

if TYPE_CHECKING:
    from keepsail.core.knowledge import KnowledgeInputs

__all__ = [
    "SUMMARY_FIELDS",
    "SWITCH_VERSION",
    "AppendUncertain",
    "ChangeLog",
    "EmitPreconditionError",
    "LogSwitchError",
    "LogUnreadable",
    "NotEstablished",
    "append",
    "change_ids",
    "emit",
    "ensure_switched",
    "governing_change",
    "has_log",
    "has_runtime_area",
    "index_state",
    "init_runtime_area",
    "knowledge_inputs",
    "load_change_index",
    "load_index",
    "load_summaries",
    "merged_changes",
    "open_legacy_changes",
    "read",
    "read_all",
    "read_switch_record",
    "recover_completion",
    "refresh",
    "state_record",
    "switch_abandoning",
    "switch_recorded",
    "unchanged_since",
]


# @knowledge:d-events-per-change-append-only-v2
def read(root: Path, change_id: str) -> ChangeLog:
    """One read of the Change's log (an empty value when it has no log yet).

    The first use in a workspace runs the one-time switch decision, which
    refuses while the former single log still holds an unfinished Change. A log that
    is there but cannot be read raises `LogUnreadable`.
    """
    path = _layout.change_log(root, change_id)
    ensure_switched(root)
    content = _writer.read_log_value(path)
    return ChangeLog(root, change_id, content or b"", present=content is not None)


def governing_change(root: Path) -> ChangeState | None:
    """The unfinished Change that governs the work, with its state; None when there is
    none; `NotEstablished` when that cannot be told. For a command that was not told
    which Change it is about: like any first use, it decides the one-time switch."""
    ensure_switched(root)
    return governing.governing_change(root)


def merged_changes(root: Path, *, besides: str | None = None) -> list[MergeFinding]:
    """The unfinished Changes here that are already merged, leaving out BESIDES, which the
    caller shows itself. While `KEEPSAIL_CHANGE_ID` names an unfinished Change, only that
    one is looked at. Writes nothing and never raises: it only adds a hint to other output."""
    named = os.environ.get("KEEPSAIL_CHANGE_ID")
    if besides is not None and named == besides:
        return []
    try:
        states = governing.unfinished_changes(root)
    except (NotEstablished, OSError):
        return []
    states = [state for state in states if state.change_id == named] or states
    found = [find_merge(root, state) for state in states if state.change_id != besides]
    return [finding for finding in found if finding is not None and finding.commit]


def has_log(root: Path, change_id: str) -> bool:
    """Whether the Change has a log, without reading it (raises `ValueError` for an
    invalid id). Like `read`, the first use runs the one-time switch decision."""
    path = _layout.change_log(root, change_id)
    ensure_switched(root)
    try:
        return file_at(path)
    except OSError as exc:
        raise LogUnreadable(change_id, exc) from exc


def unchanged_since(root: Path, log: ChangeLog) -> bool:
    """Whether the Change's log is still exactly `log` (no read: a stat).

    The log is append-only, so it is unchanged exactly when its size still equals
    the size of the value read.
    """
    try:
        size = _layout.change_log(root, log.change_id).stat().st_size
    except FileNotFoundError:
        size = 0
    return size == log.size


def knowledge_inputs(root: Path, change_id: str) -> KnowledgeInputs:
    """The Change's knowledge inputs, from one read of its log."""
    from keepsail.core.knowledge import read_inputs

    return read_inputs(read(root, change_id))


def append(root: Path, events: list[Event], *, skip_validation: bool = False,
           historical_replay: bool = False) -> ChangeLog:
    """Validate and append events of one Change under its lock (one transaction).

    Validation runs against the log as read under the lock; the returned value is
    that read plus exactly the appended bytes. Raises `EmitPreconditionError`
    when validation refuses (nothing is written).
    """
    if not events:
        raise ValueError("append needs at least one event")
    ensure_switched(root)
    writer = _writer.ChangeWriter(root, events[0].change_id)
    return writer.emit_many(events, skip_validation=skip_validation,
                            historical_replay=historical_replay)


def emit(root: Path, event: Event, *, skip_validation: bool = False,
         historical_replay: bool = False) -> ChangeLog:
    """`append` of a single event."""
    return append(root, [event], skip_validation=skip_validation,
                  historical_replay=historical_replay)


def recover_completion(root: Path, change_id: str) -> ChangeLog | None:
    """Resume the Change's interrupted completion transaction, if any; the log value
    after the recovery (None when nothing was pending)."""
    ensure_switched(root)
    return _writer.ChangeWriter(root, change_id).recover_completion_view(change=change_id)


def change_ids(root: Path) -> list[str]:
    """Every Change that has a log, sorted by id (no log is read)."""
    ensure_switched(root)
    return _index.logged_change_ids(root)


def read_all(root: Path) -> list[ChangeLog]:
    """Every Change's log value, sorted by Change id (one read each).

    For whole-history tools (`event` listing, `state verify`); listing commands
    use the summaries instead.
    """
    return [read(root, cid) for cid in change_ids(root)]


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
    return {cid: index_state(r) for cid, r in load_index(root)[0].items()}
