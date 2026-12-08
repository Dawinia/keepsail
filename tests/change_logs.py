"""Test helpers for per-Change event logs (plan C1).

Every Change's events live in `.harness/changes/<id>/events.jsonl`. Tests that used
to write or read the single `.harness/events.jsonl` use these instead.
"""
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

from keepsail.core.events import Event
from keepsail.core.paths import change_events_path, change_log_paths
from keepsail.core.reducer import derive_state
from keepsail.core.writer import EventWriter


def log(root: Path, change_id: str) -> Path:
    """The Change's own log path (switching the workspace on first use)."""
    return change_events_path(root, change_id)


def emit(root: Path, *events: Event, **kwargs: Any) -> None:
    """Append each event to its own Change's log, in order."""
    for event in events:
        EventWriter(log(root, event.change_id)).emit(event, **kwargs)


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
            value = json.loads(text)
            if isinstance(value, dict) and isinstance(value.get("change_id"), str):
                current = value["change_id"]
        except ValueError:
            pass
        path = log(root, current)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8", newline="") as handle:
            handle.write(text)


def derive_all(root: Path) -> dict[str, Any]:
    """Every Change's derived state, keyed by Change id."""
    states: dict[str, Any] = {}
    for path in change_log_paths(root):
        states.update(derive_state(path))
    return states


def all_lines(root: Path) -> list[str]:
    """Every non-blank line of every Change log, one log after another."""
    out: list[str] = []
    for path in change_log_paths(root):
        out.extend(line for line in path.read_text(encoding="utf-8").splitlines() if line.strip())
    return out


def all_bytes(root: Path) -> bytes:
    """The concatenated bytes of every Change log (for `unchanged` assertions)."""
    return b"".join(p.read_bytes() for p in change_log_paths(root))
