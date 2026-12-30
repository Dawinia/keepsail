"""Test helpers for per-Change event logs (plan C1).

Every Change's events live in `.harness/changes/<id>/events.jsonl`, owned by
`keepsail.store`. Tests that build fixtures may reach the store's private layout
here (tests are not product code); assertions should prefer the log values the store
returns.
"""
from __future__ import annotations

import builtins
import io
import json
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

import pytest

from keepsail.core.change_log import ChangeLog
from keepsail.core.events import Actor, Event, serialize_event
from keepsail.core.reducer import derive_state
from keepsail.core.state import TERMINAL_STATES
from keepsail.core.ulid import new_event_id
from keepsail.store import _index, _layout, _summary, changes, history
from keepsail.store._switch import ensure_switched


def log(root: Path, change_id: str) -> Path:
    """The Change's own log file (switching the workspace on first use) — fixtures only."""
    ensure_switched(root)
    return _layout.change_log(root, change_id)


def value(root: Path, change_id: str) -> ChangeLog:
    """The Change's log value, as the store returns it."""
    return changes.read(root, change_id)


def as_log(path: Path, change_id: str = "", *, root: Path | None = None) -> ChangeLog:
    """A log value over an arbitrary file's bytes (empty when absent) for core tests."""
    content = path.read_bytes() if path.is_file() else b""
    return ChangeLog(root if root is not None else path.parent, change_id, content)


def emit(root: Path, *events: Event, **kwargs: Any) -> None:
    """Append each event to its own Change's log, in order."""
    for event in events:
        changes.emit(root, event, **kwargs)


# One event path into every lifecycle state (core.transitions).
_TO_REVIEW = ("intent_declared", "plan_ready")
_TO_WORK = (*_TO_REVIEW, "plan_approved", "implementation_started")
EVENTS_TO: dict[str, tuple[str, ...]] = {
    "INTENT_DECLARED": ("intent_declared",),
    "AWAITING_PLAN_REVIEW": _TO_REVIEW,
    "PLAN_REJECTED": (*_TO_REVIEW, "plan_rejected"),
    "PLAN_APPROVED": (*_TO_REVIEW, "plan_approved"),
    "IMPLEMENTATION_IN_PROGRESS": _TO_WORK,
    "AWAITING_CODE_REVIEW": (*_TO_WORK, "implementation_complete"),
    "CODE_REVIEW_REJECTED": (*_TO_WORK, "implementation_complete", "code_review_failed"),
    "READY_TO_MERGE": (*_TO_WORK, "implementation_complete", "code_review_passed"),
    "ARCHIVED": (*_TO_WORK, "implementation_complete", "code_review_passed", "merged"),
    "ABANDONED": ("intent_declared", "intent_abandoned"),
}


def event_line(change_id: str, event_type: str, *, at: str = "2026-07-02T00:00:00Z",
               payload: dict[str, Any] | None = None) -> str:
    """One complete log line."""
    return serialize_event(Event(
        event_id=new_event_id(), type=event_type, change_id=change_id, timestamp=at,
        actor=Actor(type="human", identifier="seed"), framework="plain",
        payload=payload or {})) + "\n"


def append_raw(root: Path, change_id: str, text: str) -> Path:
    """Append raw text to the Change's log file, without the store (no lock, no cache)."""
    path = _layout.change_log(root, change_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="") as handle:
        handle.write(text)
    return path


def seed(root: Path, change_id: str, state: str, *, at: str = "2026-07-02T00:00:00Z",
         plan_artifacts: Iterable[str] = ()) -> Path:
    """A Change whose log folds to STATE, written straight to its log: no derived cache
    exists yet (`changes.read_and_note` writes it)."""
    artifacts = list(plan_artifacts)
    return append_raw(root, change_id, "".join(
        event_line(change_id, event_type, at=at,
                   payload={"plan_artifacts": artifacts}
                   if event_type == "plan_ready" and artifacts else None)
        for event_type in EVENTS_TO[state]))


def assert_caches_kept(root: Path, change_id: str) -> None:
    """The Change's stored summary is the fold of its log, and the list of finished Changes
    names it exactly when it is finished. Nothing is brought up to date by asking."""
    log = value(root, change_id)
    expected = json.loads(json.dumps(_index.fold(log)))
    assert _summary.read_summary(root, change_id) == expected
    listed = change_id in (_summary.read_finished(root) or ())
    assert listed == (derive_state(log)[change_id].current_state in TERMINAL_STATES)


def write_lines(root: Path, lines: Iterable[str]) -> None:
    """Append raw JSONL lines, routed by their `change_id` (raw text kept as is).

    A line without a parseable `change_id` goes to the log of the Change named by
    the previous routed line (or `unparsed` when none) so malformed-line tests keep
    the line in the same file as its neighbours.
    """
    current = "unparsed"
    for line in lines:
        text = line if line.endswith("\n") else line + "\n"
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict) and isinstance(parsed.get("change_id"), str):
                current = parsed["change_id"]
        except ValueError:
            pass
        path = log(root, current)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8", newline="") as handle:
            handle.write(text)


def derive_all(root: Path) -> dict[str, Any]:
    """Every Change's derived state, keyed by Change id."""
    states: dict[str, Any] = {}
    for one in history.read_all(root):
        states.update(derive_state(one))
    return states


def all_lines(root: Path) -> list[str]:
    """Every non-blank line of every Change log, one log after another."""
    out: list[str] = []
    for one in history.read_all(root):
        out.extend(line.rstrip("\r\n") for line in one.lines if line.strip())
    return out


def all_bytes(root: Path) -> bytes:
    """The concatenated bytes of every Change log (for `unchanged` assertions)."""
    return b"".join(one.content for one in history.read_all(root))


def refuse_to_open(monkeypatch: pytest.MonkeyPatch) -> set[str]:
    """The files whose path is added to the returned set are there, with their size, and
    cannot be opened (file modes do not do that on every platform or for every user)."""
    refused: set[str] = set()

    def refusing(real: Callable) -> Callable:
        def call(path, *args, **kwargs):  # type: ignore[no-untyped-def]
            if str(path) in refused:
                raise PermissionError(13, "Permission denied", str(path))
            return real(path, *args, **kwargs)

        return call

    for owner in (builtins, io, Path):
        monkeypatch.setattr(owner, "open", refusing(owner.open))
    return refused
