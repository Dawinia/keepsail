"""Unit tests for core.review_verdict: reading one Change's events."""
from __future__ import annotations

from pathlib import Path


def test_read_change_events_filters_and_tolerates(tmp_path: Path) -> None:
    from keepsail.core.review_verdict import read_change_events
    from tests.change_logs import as_log

    f = tmp_path / "events.jsonl"
    f.write_text(
        '{"event_id":"e1","type":"intent_declared","change_id":"c",'
        '"timestamp":"2026-06-23T00:00:00Z",'
        '"actor":{"type":"human","identifier":"t"},"framework":"plain","payload":{}}\n'
        "this is not json\n"
        '{"event_id":"e2","type":"code_review_failed","change_id":"other",'
        '"timestamp":"2026-06-23T00:00:01Z",'
        '"actor":{"type":"human","identifier":"t"},"framework":"plain","payload":{}}\n'
        '{"event_id":"e3","type":"code_review_failed","change_id":"c",'
        '"timestamp":"2026-06-23T00:00:02Z",'
        '"actor":{"type":"human","identifier":"t"},"framework":"plain","payload":{}}\n',
        encoding="utf-8",
    )
    evs = read_change_events(as_log(f), "c")
    assert [e.event_id for e in evs] == ["e1", "e3"]  # malformed skipped, "other" filtered


def test_read_change_events_missing_file_returns_empty(tmp_path: Path) -> None:
    from keepsail.core.review_verdict import read_change_events
    from tests.change_logs import as_log

    assert read_change_events(as_log(tmp_path / "nope.jsonl"), "c") == []
