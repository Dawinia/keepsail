"""Which unfinished Change governs the work here, and what state it is in.

The one place this question is answered, for the edit gate (the PreToolUse hook and
`gate check`), for recording a gate bypass, and for every command that was not told
which Change it is about. There are exactly three answers:

- a Change and its state, equal to what its log folds to;
- none: no unfinished Change exists (`None`);
- it cannot be established (`NotEstablished`), saying what could not be read, why,
  and the way out. It never appears as one of the other two.

A Change is what has a log. A directory no event was ever completely written to (a
refused command, an interrupted first write) is not one.

Which one governs: the Change `KEEPSAIL_CHANGE_ID` names while it is unfinished,
and then only that one is looked at; otherwise the most recently active one
(`core.active_change`). When nothing is named, one Change that cannot be read makes
the whole answer "cannot be established": it may be the one that governs.

No lock is taken and nothing is written; what was read along the way and is missing from
the caches is handed to a caller that asks for it (`Found`). The answer held at one instant of the
call, the start of the last listing of the Changes: a Change already read as
finished still is (no event leaves a terminal state); every other reading is
compared, after that instant, with the log's size then, and a log only ever grows;
a Change created meanwhile shows up in that listing. Anything that moved is read
again, a bounded number of times.

Listing the directory costs time proportional to all Changes ever made here (an
accepted cost); no file of a Change known to be finished is opened.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING

from keepsail.core.active_change import pick_active_change
from keepsail.core.paths import file_at, path_mode
from keepsail.core.state import TERMINAL_STATES, ChangeState
from keepsail.store import _layout, _summary

if TYPE_CHECKING:
    from keepsail.core.change_log import ChangeLog

__all__ = ["Found", "NotEstablished", "governing_change"]

_ROUNDS = 8


class NotEstablished(RuntimeError):
    """Which unfinished Change governs cannot be told. `change_id` names the Change
    whose records could not be read, when it is one Change."""

    def __init__(self, why: str, hint: str, change_id: str | None = None) -> None:
        self.message = f"which unfinished Change governs cannot be established: {why}"
        self.hint = hint
        self.change_id = change_id
        super().__init__(f"{self.message}. {hint}")


@dataclass
class Found:
    """What the query read that the caches lack: Changes that are finished but not on the
    list, and the logs of unfinished ones that had no current summary."""

    finished: set[str] = field(default_factory=set)
    folded: dict[str, ChangeLog] = field(default_factory=dict)

    def note(self, change_id: str, reading: _Reading) -> None:
        if reading.finished:
            self.finished.add(change_id)
        elif reading.folded is not None:
            self.folded[change_id] = reading.folded


@dataclass(frozen=True)
class _Reading:
    """What one Change's records said, and the size of the log content they said it for."""

    size: int | None  # None: it has no log
    state: ChangeState | None = None  # None: no event was completely written
    problem: NotEstablished | None = None
    folded: ChangeLog | None = None  # the log, when an unfinished Change's was folded

    @property
    def finished(self) -> bool:
        return self.state is not None and self.state.current_state in TERMINAL_STATES


def governing_change(root: Path, *, designated: str | None = None,
                     found: Found | None = None) -> ChangeState | None:
    """The unfinished Change that governs the work in ROOT, with its state; None when
    there is none. Raises `NotEstablished` when that cannot be told.

    DESIGNATED is a Change named on a command line; it wins over
    `KEEPSAIL_CHANGE_ID`. A named Change that is finished or unknown counts as not
    named. FOUND, when given, receives what the caches lack, also when this raises.
    """
    found = Found() if found is None else found
    named = designated or os.environ.get("KEEPSAIL_CHANGE_ID")
    _require_switched(root)
    finished = _summary.read_finished(root) or frozenset()
    readings: dict[str, _Reading] = {}
    for _ in range(_ROUNDS):
        names = _names(root, finished)
        if named in names:
            assert named is not None
            if named not in readings:
                readings[named] = _read(root, named)
                found.note(named, readings[named])
            reading = readings[named]
            if reading.problem is not None:
                raise reading.problem
            if reading.state is not None and not reading.finished:
                return reading.state
        for name in names:
            if name not in readings:
                readings[name] = _read(root, name)
                found.note(name, readings[name])
        # The instant the answer is for: every reading below is checked against it.
        present = _names(root, finished)
        moved = [name for name in present
                 if name not in readings or _moved(root, name, readings[name])]
        if not moved:
            return _pick([readings[name] for name in present])
        for name in moved:
            readings.pop(name, None)
    raise NotEstablished("the Changes kept changing while they were read", "Try again.")


def _pick(readings: list[_Reading]) -> ChangeState | None:
    for reading in readings:
        if reading.problem is not None:
            raise reading.problem
    live = {r.state.change_id: r.state for r in readings
            if r.state is not None and not r.finished}
    active = pick_active_change(
        (cid, state.current_state, state.last_event_at) for cid, state in live.items())
    return None if active is None else live[active]


def _require_switched(root: Path) -> None:
    """Refuse while the former single log may still hold Changes nobody decided about.

    The switch itself reads that log once and is a command's business; here only
    whether it is settled is looked at."""
    try:
        if file_at(_layout.switch_record(root)):
            return
        try:
            former = os.lstat(_layout.legacy_log(root))
        except FileNotFoundError:
            return
        import stat

        if stat.S_ISREG(former.st_mode) and former.st_size == 0:
            return
        why = "the former event log .harness/events.jsonl has not been switched from yet"
    except OSError as exc:
        why = f"the former event log .harness/events.jsonl cannot be inspected ({exc})"
    raise NotEstablished(why, "Run `keepsail state switch`.")


def _names(root: Path, finished: frozenset[str]) -> list[str]:
    try:
        return _summary.names_not_finished(root, finished)
    except OSError as exc:
        raise NotEstablished(f".harness/changes cannot be listed ({exc})",
                             "Make the directory readable again.") from exc


def _log_size(path: Path) -> int | None:
    """The size of a log whose content can be read, None when there is none.

    Opening it matters: a current summary must not stand in for a log that can no
    longer be read."""
    try:
        with open(path, "rb") as log:
            log.read(1)
            return os.fstat(log.fileno()).st_size
    except FileNotFoundError:
        return None


def _read(root: Path, change_id: str) -> _Reading:
    """One Change's state from its current summary, else from its log. Writes nothing."""
    shown = f".harness/changes/{change_id}/events.jsonl"
    try:
        path = _layout.change_log(root, change_id)
        size = _log_size(path)
        if size is None:
            if path_mode(_layout.change_summary(root, change_id), follow=False) is None:
                return _Reading(None)
            # A summary is only ever written after its log: look once more, in case
            # both appeared since.
            size = _log_size(path)
            if size is None:
                return _Reading(None, problem=NotEstablished(
                    f"Change {change_id!r} has a summary but its log {shown} is gone",
                    "Restore the log, or remove that Change's directory if it was "
                    "dropped on purpose.", change_id))
        summary = _summary.read_summary(root, change_id)
        if summary is not None and summary["log_size"] == size:
            state = _summary.decode_state(change_id, summary["state"])
            if state is not None:
                return _Reading(size, state)
        from keepsail.core.change_log import ChangeLog
        from keepsail.core.reducer import derive_state

        log = ChangeLog(root, change_id, path.read_bytes(), present=True)
        states = derive_state(log)
    except Exception as exc:  # whatever stops the log from being read or folded
        return _Reading(None, problem=NotEstablished(
            f"the log of Change {change_id!r}, {shown}, cannot be read "
            f"({type(exc).__name__}: {exc})", _way_out(root, change_id), change_id))
    if not log.begun:
        return _Reading(log.size)  # the first write stopped before its line was whole
    state = states.get(change_id)
    if state is None and any(line.strip() for line in log.content.split(b"\n")[:-1]):
        return _Reading(log.size, problem=NotEstablished(
            f"the log of Change {change_id!r}, {shown}, holds complete lines but no "
            "event of that Change",
            "Restore that log; `keepsail state verify` lists what is wrong.", change_id))
    others = sorted(set(states) - {change_id})
    if others:
        return _Reading(log.size, problem=NotEstablished(
            f"the log of Change {change_id!r}, {shown}, also holds events of {others[0]!r}",
            "Two Changes share that log, which can happen where file names ignore case; keep "
            "only the events of one there.", change_id))
    reading = _Reading(log.size, state)
    return reading if state is None or reading.finished else replace(reading, folded=log)


def _way_out(root: Path, change_id: str) -> str:
    try:
        interrupted = file_at(_layout.completion_journal(root, change_id))
    except (OSError, ValueError):
        interrupted = False
    if interrupted:
        return f"Run `keepsail change recover-completion {change_id}`: its completion was cut off."
    return "Make that log readable again or restore it."


def _moved(root: Path, change_id: str, reading: _Reading) -> bool:
    """Whether the Change's log is no longer the content READING is about."""
    if reading.finished or reading.problem is not None:
        return False
    try:
        size: int | None = os.stat(_layout.change_log(root, change_id)).st_size
    except FileNotFoundError:
        size = None
    except OSError:
        return True
    return size != reading.size
