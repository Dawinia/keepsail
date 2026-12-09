"""Test helpers for per-Change event logs (plan C1).

Every Change's events live in `.harness/changes/<id>/events.jsonl`, owned by
`keepsail.store`. Tests that build fixtures may reach the store's private layout
here (tests are not product code); assertions should prefer the log values the store
returns.
"""
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

from keepsail.core.change_log import ChangeLog
from keepsail.core.events import Event
from keepsail.core.reducer import derive_state
from keepsail.store import _layout, changes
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


def write_lines(root: Path, lines: Iterable[str]) -> None:
    """Append raw JSONL lines, routed by their `change_id` (raw text kept as is).

    A line without a parseable `change_id` goes to the log of the Change named by
    the previous routed line (or `unparsed` when none) so malformed-line tests keep
    the line in the same file as its neighbours.
    """
    import json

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
    for one in changes.read_all(root):
        states.update(derive_state(one))
    return states


def all_lines(root: Path) -> list[str]:
    """Every non-blank line of every Change log, one log after another."""
    out: list[str] = []
    for one in changes.read_all(root):
        out.extend(line.rstrip("\r\n") for line in one.lines if line.strip())
    return out


def all_bytes(root: Path) -> bytes:
    """The concatenated bytes of every Change log (for `unchanged` assertions)."""
    return b"".join(one.content for one in changes.read_all(root))
