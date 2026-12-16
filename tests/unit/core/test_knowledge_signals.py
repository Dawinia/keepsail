"""Signal files and the owner's queue (pure parts)."""

from __future__ import annotations

from datetime import date

import pytest

from keepsail.core.knowledge_signals import (
    Signal,
    build_queue,
    parse_signal_text,
    queue_line,
    serialize_signal,
    signal_name,
    write_signal,
)


def _signal(**extra) -> Signal:
    base = {"record": "database-choice", "kind": "doubt", "change": "change-a",
            "raised_at": "2026-12-01T00:00:00Z", "text_hash": "sha256:00",
            "authority": "constraint", "ref": "op-1", "reason": "may no longer hold"}
    return Signal(**{**base, **extra})


def test_signal_round_trips_and_its_name_follows_its_content():
    s = _signal()
    parsed = parse_signal_text(serialize_signal(s), "x.md")
    assert parsed.fields() == s.fields()
    assert signal_name(s).startswith("database-choice.")
    assert signal_name(s) != signal_name(_signal(reason="other"))


@pytest.mark.parametrize("bad", [
    "no frontmatter",
    "---\nschema_version: other\n---\nr\n",
    "---\nschema_version: knowledge-signal/v1\nrecord: a\nkind: rumor\nchange: c\n"
    "raised_at: t\nref: r\n---\nreason\n",
    "---\nschema_version: knowledge-signal/v1\nrecord: a\nkind: doubt\nchange: c\n"
    "raised_at: t\nref: r\n---\n\n",
])
def test_malformed_signals_are_refused(bad):
    with pytest.raises(ValueError):
        parse_signal_text(bad, "x.md")


def test_queue_groups_signals_by_record_and_reports_the_oldest(tmp_path):
    write_signal(tmp_path, _signal())
    write_signal(tmp_path, _signal(ref="op-2", raised_at="2026-11-01T00:00:00Z"))
    write_signal(tmp_path, _signal(record="other", ref="op-3"))
    queue = build_queue(tmp_path, today=date(2026, 12, 4))
    assert queue["summary"] == {"candidates": 0, "signals": 3, "signal_records": 2,
                                "revisits": 0, "oldest_days": 33}
    assert [s["record"] for s in queue["signals"]] == ["database-choice", "other"]
    line = queue_line(queue["summary"])
    assert line is not None and "3 signals on 2 records" in line


def test_empty_queue_has_no_line(tmp_path):
    assert queue_line(build_queue(tmp_path)["summary"]) is None
