"""Reading one Change's events from its log value."""
from __future__ import annotations

from collections.abc import Sequence

from keepsail.core.change_log import ChangeLog
from keepsail.core.events import Event, EventSchemaError, parse_event_line


def read_change_events(log: ChangeLog, change_id: str | None = None, *,
                       lines: Sequence[str] | None = None) -> list[Event]:
    """The parsed events of one change in a log value, in append order (TOLERANT).

    Mirrors the reducer's read-tolerant policy: malformed lines are skipped, never
    raised — a log may carry lines from older tool versions or partial writes, and
    an emit-time check that crashes on those would be fail-open. Empty for a
    Change with no log. ``change_id`` defaults to the log's own Change;
    ``lines`` (already-expanded effective lines) default to the log's.
    """
    if change_id is None:
        change_id = log.change_id
    if lines is None:
        lines = log.effective_lines
    out: list[Event] = []
    for line in lines:
        if not line.strip():
            continue
        try:
            ev = parse_event_line(line)
        except EventSchemaError:
            continue
        if ev.change_id == change_id:
            out.append(ev)
    return out
