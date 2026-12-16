"""One command decides on one view of a Change (plan CHANGE-ACCESS, COST).

`one_view(change)` records every read of that Change's log while it is open: `read`
for a read a command decides on, `lock` for the validation read an append makes
under the Change's lock. A command keeps to one view when it reads the log once and
only appends after that (each append returns the log value after it, so nothing
reads the log again).
"""
from __future__ import annotations

import traceback
from collections.abc import Iterator
from contextlib import contextmanager


@contextmanager
def one_view(change: str) -> Iterator[list[str]]:
    from keepsail.store import _writer

    seen: list[str] = []
    original = _writer.read_log_value

    def read_log_value(path):  # type: ignore[no-untyped-def]
        if path.name == "events.jsonl" and path.parent.name == change:
            in_lock = any(
                frame.filename.replace("\\", "/").endswith("keepsail/store/_writer.py")
                and frame.name not in ("read_log_value", "read_log_bytes")
                for frame in traceback.extract_stack()[:-1])
            seen.append("lock" if in_lock else "read")
        return original(path)

    _writer.read_log_value = read_log_value
    try:
        yield seen
    finally:
        _writer.read_log_value = original


def assert_one_view(seen: list[str]) -> None:
    """At most one decision read, before any append; every other read is in-lock."""
    decisions = [i for i, kind in enumerate(seen) if kind == "read"]
    assert len(decisions) <= 1 and (not decisions or decisions[0] == 0), seen
