"""Writing the derived caches of the Change records: private to `keepsail.store`.

Public through `keepsail.store.changes` (one Change, the current work) and
`keepsail.store.history` (every Change ever made).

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

Writing an event, and `status <change>`, look only at that Change's log, its summary and
its entry in the list (`note`): the store hands over the log value it just wrote or read,
so the log is not read again when its size still matches. A command about the current work
(`load_unfinished`, also before the governing Change is asked for) leaves every Change on
the list closed and does the same for the others; a finished one the list lacks is added,
so it is read once. A command about past Changes
(`status --all`, `report`, `change list` when it shows finished ones) reads every
Change's summary, re-folds only a missing or stale one, and completes the list.
`state rebuild` rebuilds every summary and the list.

Concurrency: an exclusive lock on the state lock serializes updates. Lock order
is Change-before-state (an append releases its Change lock before the caches are
updated); never nested.
"""
from __future__ import annotations

import contextlib
import json
from collections.abc import Iterator
from dataclasses import asdict, fields
from pathlib import Path
from typing import Any

from keepsail.core.change_log import ChangeLog
from keepsail.core.paths import directory_at, file_at
from keepsail.core.state import TERMINAL_STATES, ChangeState
from keepsail.store import _layout
from keepsail.store._atomic import replace_bytes
from keepsail.store._lock import exclusive_file_lock
from keepsail.store._summary import (
    FINISHED_VERSION,
    SUMMARY_FIELDS,
    SUMMARY_VERSION,
    names_not_finished,
    read_finished,
    read_summary,
    sealed,
    usable_conclusions,
)
from keepsail.store._switch import ensure_switched
from keepsail.store._writer import LogUnreadable, read_log_value
from keepsail.store.governing import read_change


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

def _save(path: Path, value: dict[str, Any], *, strict: bool = False,
          make_folder: bool = False) -> None:
    """Replace one cache file. A cache that cannot be written makes the next reader
    slower and nothing else, so that fails no command but a requested rebuild."""
    try:
        if make_folder:
            path.parent.mkdir(parents=True, exist_ok=True)
        replace_bytes(path, json.dumps(value, sort_keys=True).encode("utf-8"))
    except OSError:
        if strict:
            raise


def _write_finished(root: Path, finished: frozenset[str], *, strict: bool = False) -> None:
    _save(_layout.finished_changes(root),
          {"version": FINISHED_VERSION, "changes": sorted(finished)}, strict=strict,
          make_folder=True)


def _note_finished(root: Path, change_id: str, finished: bool) -> None:
    """Bring one Change's entry in line with its state; the others are kept."""
    known = read_finished(root) or frozenset()
    if finished != (change_id in known):
        _write_finished(root, known | {change_id} if finished else known - {change_id})


# --- Per-Change summaries ---------------------------------------------------------------

def logged_change_ids(root: Path) -> list[str]:
    """Every Change that has a log, sorted by id (no log is read)."""
    folder = _layout.changes_dir(root)
    if not directory_at(folder):
        return []
    return sorted(p.name for p in folder.iterdir()
                  if not p.name.startswith(".") and directory_at(p)
                  and file_at(p / _layout.LOG_FILE))


def fold(log: ChangeLog) -> dict[str, Any]:
    """The summary of one log value: state summary (or None), report facts, checks."""
    from keepsail.core.reducer import derive_state

    states = derive_state(log)
    # A log that also holds another Change's events stands for neither: no state, so
    # the Change is neither listed nor recorded as finished. Before its first event is
    # completely written there is no Change.
    return _summary_with(
        log, states.get(log.change_id) if len(states) == 1 and log.begun else None)


def _summary_with(log: ChangeLog, derived: ChangeState | None) -> dict[str, Any]:
    from keepsail.core.check_conclusions import conclusions_by_tree
    from keepsail.core.report_facts import report_summary
    from keepsail.core.review_verdict import read_change_events

    events = read_change_events(log, log.change_id)
    return sealed({
        "version": SUMMARY_VERSION, "log_size": log.size,
        "state": None if derived is None else state_record(derived),
        "report": report_summary(list(log.lines), log.change_id),
        "checks": {tree: found for tree, found in conclusions_by_tree(events).items()
                   if usable_conclusions(found["check_conclusions"])}})


def _log_size(root: Path, change_id: str) -> int | None:
    try:
        return _layout.change_log(root, change_id).stat().st_size
    except FileNotFoundError:
        return None


def _current_summary(root: Path, change_id: str, *, force: bool = False,
                     after: ChangeLog | None = None,
                     store: bool = True) -> tuple[dict[str, Any], bool] | None:
    """(the Change's summary, whether its log was re-folded): the stored summary
    when its log size still matches, else a fresh fold written back. A fold uses
    `after` (the value an append returned) when it is the whole current log;
    otherwise the log is read once. None when the Change has no log: a summary without
    one would say that its log was lost, so none is written. STORE is false when the caller
    does not hold the state lock: then nothing is written at all."""
    path = _layout.change_summary(root, change_id)
    size = _log_size(root, change_id)
    if size is None:
        return None
    if not force:
        stored = read_summary(root, change_id)
        if stored is not None and stored["log_size"] == size:
            return stored, False
    if after is not None and after.change_id == change_id and after.size == size:
        log = after
    else:
        content = read_log_value(_layout.change_log(root, change_id))
        if content is None:
            return None
        log = ChangeLog(root, change_id, content)
    summary = fold(log)
    if store:
        _save(path, summary, strict=force)
    return summary, True


def _refresh_all(root: Path, *, full: bool) -> tuple[dict[str, dict[str, Any]], int]:
    """Every Change's summary (stale or missing ones re-folded), and the list of
    finished Changes completed from them. Caller holds the state lock."""
    summaries: dict[str, dict[str, Any]] = {}
    refolded = 0
    for cid in logged_change_ids(root):
        current = _current_summary(root, cid, force=full)
        if current is not None:
            summaries[cid] = current[0]
            refolded += current[1]
    finished = frozenset(cid for cid, s in summaries.items() if _finished(s["state"]))
    if read_finished(root) != finished:
        _write_finished(root, finished, strict=full)
    return summaries, refolded


def note(root: Path, log: ChangeLog) -> None:
    """Bring the caches of LOG's Change up to date: its summary and its entry in the list
    of finished Changes. LOG is what an append left or a read found; the log is read again
    only when another append came after it.

    A cache left behind makes the next reader slower and nothing else, so no failure here
    reaches the caller: the append is done, and the read has its answer."""
    with contextlib.suppress(Exception), exclusive_file_lock(_layout.state_lock(root)):
        current = _current_summary(root, log.change_id, after=log)
        if current is not None:
            _note_finished(root, log.change_id, _finished(current[0]["state"]))


@contextlib.contextmanager
def _asking(root: Path) -> Iterator[bool]:
    """Hold the state lock for a question about Changes; yields whether it is held. Where
    it cannot be had (nothing can be written there), the caches are only read, so the
    answer takes longer and is the same."""
    with contextlib.ExitStack() as held:
        try:
            held.enter_context(exclusive_file_lock(_layout.state_lock(root)))
        except OSError:
            locked = False
        else:
            locked = True
        yield locked


def load_summary(root: Path, change_id: str) -> dict[str, Any] | None:
    """One Change's summary, None when it has no log; only that Change's files are looked
    at. A stale or missing summary is rebuilt from its log."""
    ensure_switched(root)
    with _asking(root) as locked:
        current = _current_summary(root, change_id, store=locked)
        return None if current is None else current[0]


def _summary_of(root: Path, log: ChangeLog, state: ChangeState | None, *,
                store: bool) -> dict[str, Any]:
    """The summary of a log just read and folded to STATE: the stored one when it is
    current, else a new one, stored unless STORE is false."""
    stored = read_summary(root, log.change_id)
    if stored is not None and stored["log_size"] == log.size:
        return stored
    summary = _summary_with(log, state)
    if store:
        _save(_layout.change_summary(root, log.change_id), summary)
    return summary


def load_unfinished(root: Path, *, named: str | None = None
                    ) -> tuple[dict[str, dict[str, Any]], dict[str, Exception]]:
    """(the summary of every Change not known to be finished, why the others among them
    cannot be read), both sorted by id: what a command about the current work asks.

    What each Change is, and whether NAMED is the only one to look at, is told by the rule
    of the edit gate (`governing.read_change`): no file of a Change on the list of finished
    ones is opened or looked at, and one that cannot be read may be unfinished, so it is
    reported, never dropped. A log that can be read and does not tell one Change's state
    (it holds another Change's events), and a summary whose log is gone, are no listing
    entry here, as before; the gate blocks because of them. Unlike the gate this brings the
    caches up to date from what it read, so that is read once: one that turns out to be
    finished is added to the list."""
    ensure_switched(root)
    unfinished: dict[str, dict[str, Any]] = {}
    unreadable: dict[str, Exception] = {}
    with _asking(root) as locked:
        known = read_finished(root) or frozenset()
        finished = set(known)
        names = names_not_finished(root, known)
        for change_id in sorted(names, key=lambda name: name != named):
            reading = read_change(root, change_id)
            if isinstance(reading.error, OSError):
                unreadable[change_id] = LogUnreadable(change_id, reading.error)
            elif reading.error is not None:
                unreadable[change_id] = reading.error
            elif reading.finished:
                finished.add(change_id)
            elif reading.log is not None:
                unfinished[change_id] = _summary_of(root, reading.log, reading.state,
                                                     store=locked)
            elif reading.summary is not None:
                unfinished[change_id] = reading.summary
            if change_id == named and reading.settles:
                break
        if locked and finished != known:
            _write_finished(root, frozenset(finished))
    return unfinished, unreadable


def load_summaries(root: Path) -> dict[str, dict[str, Any]]:
    """Every Change's summary, finished ones included: for a command about past Changes.
    Stale or missing ones are rebuilt from their own log once; no current summary's log
    is read."""
    ensure_switched(root)
    with exclusive_file_lock(_layout.state_lock(root)):
        return _refresh_all(root, full=False)[0]


def rebuild(root: Path) -> int:
    """Fold every Change's log again and rewrite its summary and the list of finished
    Changes; returns how many logs were folded."""
    ensure_switched(root)
    with exclusive_file_lock(_layout.state_lock(root)):
        return _refresh_all(root, full=True)[1]
