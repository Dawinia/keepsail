"""Change records: the one owner of every Change's log and of what is derived from it.

Callers name a Change by id and get values:

- `read(root, change)` — one read of that Change's log, as a `ChangeLog` value
  (state, events, knowledge inputs, report facts and check conclusions are all
  derived from it without reading again);
- `append(root, events)` — validates under the Change's lock against what it
  reads there, appends, brings that Change's caches up to date, and returns the
  log value after the append; with `based_on`, only if the log is still the value
  the caller decided on;
- `governing_change(root)` — which unfinished Change governs the work, and its state
  (`keepsail.store.governing`, which the PreToolUse hook loads on its own);
- `read_and_note(root, change)` — `read`, for a command that shows this one Change:
  its caches keep what was read;
- `load_unfinished(root)` — every unfinished Change, for commands about the current
  work; it leaves the finished ones closed;
- the one-time switch from the former single log.

What reads or rebuilds every Change ever made is in `keepsail.store.history`, which only
the commands that are asked about past Changes may import. Nothing here does.

Where the logs live, how they are locked and how a read stays consistent is
decided only here (and in the private modules of this package). Consistency is
unchanged: an unlocked read sees a complete prefix at one instant (a trailing
incomplete line is handled as before), an append validates and appends under one
lock, and the lock order is Change-before-state, never nested.

An event that is refused leaves nothing behind for a Change that had nothing. A disk or lock
error while writing is one of two things, and the error says which: `NotWritten`, or
`AppendUncertain` when it is not known whether the event reached the log. The common layer of
the command line reports both, so a command that writes events needs no handling of its own.

The caches are the store's own business: whoever writes an event has nothing more to do,
and there is nothing here to do it with. Once the events are written, a cache that cannot
be updated is no failure of the write: the next reader sees that it is behind.
"""
from __future__ import annotations

import contextlib
import os
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

from keepsail.core.change_log import ChangeLog
from keepsail.core.emit_validation import EmitPreconditionError
from keepsail.core.events import Event
from keepsail.core.paths import file_at
from keepsail.core.state import ChangeState
from keepsail.store import _index, _layout, _writer, governing
from keepsail.store._index import (
    index_state,
    load_summary,
    load_unfinished,
    state_record,
)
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
from keepsail.store._writer import AppendUncertain, LogChanged, LogUnreadable, NotWritten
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
    "LogChanged",
    "LogSwitchError",
    "LogUnreadable",
    "NotEstablished",
    "NotWritten",
    "append",
    "emit",
    "ensure_switched",
    "governing_change",
    "has_log",
    "has_runtime_area",
    "index_state",
    "init_runtime_area",
    "knowledge_inputs",
    "load_summary",
    "load_unfinished",
    "open_legacy_changes",
    "read",
    "read_and_note",
    "read_switch_record",
    "recover_completion",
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


def read_and_note(root: Path, change_id: str) -> ChangeLog:
    """`read`, for a command that shows this one Change: the caches keep what was read."""
    log = read(root, change_id)
    if log.exists:
        _index.note(root, log)
    return log


def governing_change(root: Path) -> ChangeState | None:
    """The unfinished Change that governs the work, with its state; None when there is
    none; `NotEstablished` when that cannot be told. For a command that was not told
    which Change it is about: like any first use, it decides the one-time switch. It first
    brings the caches of the Changes the query will look at up to date (the hook asks the
    query itself, which writes nothing)."""
    ensure_switched(root)
    # Only caches: whatever fails here, the query meets again and says what it means.
    with contextlib.suppress(Exception):
        load_unfinished(root, named=os.environ.get("KEEPSAIL_CHANGE_ID"))
    return governing.governing_change(root)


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


@contextlib.contextmanager
def _write_errors(change_id: str, *, recovering: bool = False) -> Iterator[None]:
    """Give every system error of a write its meaning. For an append the writer names the
    uncertain ones and a log that cannot be read; at any other nothing has been written. While
    RECOVERING a completion that was begun earlier, every one leaves it open."""
    try:
        yield
    except AppendUncertain:
        raise
    except OSError as exc:
        if recovering:
            raise AppendUncertain(change_id, exc, pending=True) from exc
        if isinstance(exc, LogUnreadable):
            raise
        raise NotWritten(change_id, exc) from exc


def append(root: Path, events: list[Event], *, skip_validation: bool = False,
           historical_replay: bool = False, based_on: ChangeLog | None = None) -> ChangeLog:
    """Validate and append events of one Change under its lock (one transaction).

    Validation runs against the log as read under the lock; the returned value is
    that read plus exactly the appended bytes. The Change's caches are up to date with it,
    or could not be updated, which nobody needs to know. Raises `EmitPreconditionError`
    when validation refuses (nothing is written), `NotWritten` or `AppendUncertain` when the
    disk or a lock fails, and `LogUnreadable` when the log cannot be read.

    `based_on` is for a caller that decided from a log value it read earlier: when
    the log under the lock no longer has that content, `LogChanged` (an
    `EmitPreconditionError`) is raised and nothing is written. Without it the log may
    have changed since the caller read it, as long as the events are still valid.
    """
    if not events:
        raise ValueError("append needs at least one event")
    change_id = events[0].change_id
    with _write_errors(change_id):
        ensure_switched(root)
        log = _writer.ChangeWriter(root, change_id).emit_many(
            events, skip_validation=skip_validation, historical_replay=historical_replay,
            based_on=based_on)
    _index.note(root, log)
    return log


def emit(root: Path, event: Event, *, skip_validation: bool = False,
         historical_replay: bool = False, based_on: ChangeLog | None = None) -> ChangeLog:
    """`append` of a single event."""
    return append(root, [event], skip_validation=skip_validation,
                  historical_replay=historical_replay, based_on=based_on)


def recover_completion(root: Path, change_id: str) -> ChangeLog | None:
    """Resume the Change's interrupted completion transaction, if any; the log value
    after the recovery (None when nothing was pending)."""
    with _write_errors(change_id, recovering=True):
        ensure_switched(root)
        log = _writer.ChangeWriter(root, change_id).recover_completion_view(change=change_id)
    if log is not None:
        _index.note(root, log)
    return log
