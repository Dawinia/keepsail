"""One read of one Change's log, as an immutable value.

`ChangeLog` is what `keepsail.store` hands out for a Change: the exact bytes of
that Change's log as they were read once, plus the workspace the Change belongs
to. Everything derived from a log (state, events, knowledge ledger and inputs,
report facts, check conclusions, emit-time validation) is computed from this
value; no derivation reads or locates the log itself. `root` is the workspace
root, used only for Git and owner-configuration reads, never to find a runtime
file.

Decoding and the expansion of completion transactions happen at most once per
value (cached); derivations that return mutable objects (states, events) are
recomputed on each call so callers never share them.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

from keepsail.core.record_lines import record_lines


@dataclass(frozen=True, eq=False)
class ChangeLog:
    """The content of one Change's log at one read (empty when it has no log yet)."""

    root: Path
    change_id: str
    content: bytes = b""
    # Whether the log file existed at the read (None: judged by the content). An
    # existing empty log is a Change log that holds no event yet.
    present: bool | None = None

    @property
    def size(self) -> int:
        return len(self.content)

    @property
    def exists(self) -> bool:
        """Whether the Change's log existed when this value was read."""
        return self.present if self.present is not None else bool(self.content)

    @property
    def begun(self) -> bool:
        """Whether an event was ever completely written: a line is whole only once its
        newline is, also when a write stopped right before it."""
        return b"\n" in self.content

    @cached_property
    def lines(self) -> tuple[str, ...]:
        """The raw lines (newline kept), as stored."""
        try:
            text = self.content.decode("utf-8")
        except UnicodeDecodeError as exc:  # e.g. an append cut off inside a character
            from keepsail.core.events import EventSchemaError

            raise EventSchemaError(
                f"the log of Change {self.change_id!r} is not valid UTF-8 ({exc})") from exc
        return tuple(record_lines(text, keepends=True))

    @cached_property
    def effective_lines(self) -> tuple[str, ...]:
        """The lines with completion transactions expanded into their events."""
        from keepsail.core.effective_events import effective_event_lines

        return tuple(effective_event_lines(self.lines))

    def appended(self, data: bytes) -> ChangeLog:
        """The value this log has after `data` is appended to it."""
        return ChangeLog(self.root, self.change_id, self.content + data, present=True)
