"""Plan C1 acceptance: per-Change logs and the one-time switch (C1.4)."""
from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from keepsail.cli import main
from keepsail.core.log_switch import (
    LogSwitchError,
    ensure_switched,
    switch_abandoning,
    switch_record_path,
)
from keepsail.core.paths import change_events_path, change_log_paths
from keepsail.core.post_emit import load_change_index, refresh_state_after_emit
from keepsail.core.writer import EventWriter
from tests.unit.core.test_writer import _make_event


def _legacy(root: Path, *events: tuple[str, str]) -> Path:
    path = root / ".harness" / "events.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    writer = EventWriter(path)
    for change_id, event_type in events:
        writer.emit(_make_event(change_id, event_type))
    return path


def _record(root: Path) -> dict:
    return json.loads(switch_record_path(root).read_text(encoding="utf-8"))


def test_no_former_log_switches_at_first_use(tmp_path: Path) -> None:
    (tmp_path / ".harness").mkdir()
    path = change_events_path(tmp_path, "c1")
    assert path == tmp_path / ".harness" / "changes" / "c1" / "events.jsonl"
    record = _record(tmp_path)
    assert record["legacy_sha256"] is None
    assert record["abandoned"] == []


def test_former_log_with_only_finished_changes_switches_and_is_not_read_again(
        tmp_path: Path) -> None:
    legacy = _legacy(tmp_path, ("old", "intent_declared"), ("old", "intent_abandoned"))
    ensure_switched(tmp_path)
    assert _record(tmp_path)["abandoned"] == []
    # After the switch the former log is never consulted: even an unfinished
    # Change appended to it later does not refuse anything.
    EventWriter(legacy).emit(_make_event("late", "intent_declared"))
    ensure_switched(tmp_path)
    EventWriter(change_events_path(tmp_path, "c1")).emit(_make_event("c1"))
    assert "late" not in {p.parent.name for p in change_log_paths(tmp_path)}


def test_former_log_with_unfinished_changes_refuses_every_command(tmp_path: Path) -> None:
    _legacy(tmp_path, ("open-one", "intent_declared"), ("done", "intent_declared"),
            ("done", "intent_abandoned"))
    with pytest.raises(LogSwitchError) as excinfo:
        change_events_path(tmp_path, "c1")
    assert excinfo.value.open_changes == ["open-one"]
    assert not switch_record_path(tmp_path).exists()
    result = CliRunner().invoke(main, ["--workspace", str(tmp_path), "status", "c1"])
    assert result.exit_code == 2, result.output
    assert "unfinished Changes: open-one" in result.output
    assert "state switch --abandon-open" in result.output


def test_unreadable_former_log_refuses_and_changes_nothing(tmp_path: Path) -> None:
    legacy = tmp_path / ".harness" / "events.jsonl"
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(b"\xff\xfe not utf-8\n")
    with pytest.raises(LogSwitchError, match="cannot be read"):
        ensure_switched(tmp_path)
    assert not switch_record_path(tmp_path).exists()
    assert legacy.read_bytes() == b"\xff\xfe not utf-8\n"


def test_malformed_line_in_former_log_refuses_instead_of_being_skipped(
        tmp_path: Path) -> None:
    legacy = _legacy(tmp_path, ("done", "intent_declared"), ("done", "intent_abandoned"))
    with legacy.open("a", encoding="utf-8") as fh:
        fh.write('{"change_id": "open-one", "type": "intent_declared", "trunc\n')
    with pytest.raises(LogSwitchError, match="cannot be read"):
        ensure_switched(tmp_path)
    assert not switch_record_path(tmp_path).exists()


def test_abandon_open_after_the_switch_does_not_read_the_former_log(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    legacy = _legacy(tmp_path, ("done", "intent_declared"), ("done", "intent_abandoned"))
    ensure_switched(tmp_path)
    before = _record(tmp_path)
    legacy.write_bytes(b"\xff\xfe not utf-8\n")  # unreadable now; must not matter

    def _no_read(root: Path) -> None:
        raise AssertionError("the former log was read after the switch")

    import keepsail.core.log_switch as log_switch

    monkeypatch.setattr(log_switch, "open_legacy_changes", _no_read)
    result = CliRunner().invoke(
        main, ["--workspace", str(tmp_path), "state", "switch", "--abandon-open"])
    assert result.exit_code == 0, result.output
    assert _record(tmp_path) == before


def test_owner_abandoning_open_changes_is_recorded(tmp_path: Path) -> None:
    _legacy(tmp_path, ("open-one", "intent_declared"))
    record = switch_abandoning(tmp_path, confirmation="interactive 'abandon 1'")
    assert record["abandoned"] == ["open-one"]
    assert record["owner_confirmation"] == "interactive 'abandon 1'"
    ensure_switched(tmp_path)  # switched from now on


def test_abandoning_needs_the_owner_at_a_terminal(tmp_path: Path) -> None:
    _legacy(tmp_path, ("open-one", "intent_declared"))
    result = CliRunner().invoke(
        main, ["--workspace", str(tmp_path), "state", "switch", "--abandon-open"], input="x\n")
    assert result.exit_code == 2, result.output
    assert "needs the owner at a terminal" in result.output
    assert not switch_record_path(tmp_path).exists()


def test_writer_refuses_another_changes_event(tmp_path: Path) -> None:
    (tmp_path / ".harness").mkdir()
    from keepsail.core.writer import EmitPreconditionError

    with pytest.raises(EmitPreconditionError):
        EventWriter(change_events_path(tmp_path, "c1")).emit(_make_event("c2"))


def _logs_opened_while_working_on(root: Path, monkeypatch: pytest.MonkeyPatch) -> set[str]:
    opened: set[str] = set()
    real_open = io.open

    def tracking_open(file, *args, **kwargs):  # type: ignore[no-untyped-def]
        path = Path(str(file))
        if path.name == "events.jsonl":
            opened.add(path.parent.name)
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(io, "open", tracking_open)
    try:
        EventWriter(change_events_path(root, "x")).emit(_make_event("x", "plan_ready"))
        refresh_state_after_emit(root)
        assert load_change_index(root)["x"].current_state == "AWAITING_PLAN_REVIEW"
    finally:
        monkeypatch.setattr(io, "open", real_open)
    return opened


@pytest.mark.parametrize("finished_changes", [0, 50])
def test_work_on_one_change_reads_only_its_own_log(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, finished_changes: int) -> None:
    (tmp_path / ".harness").mkdir()
    for n in range(finished_changes):
        writer = EventWriter(change_events_path(tmp_path, f"old-{n}"))
        writer.emit(_make_event(f"old-{n}"))
        writer.emit(_make_event(f"old-{n}", "intent_abandoned"))
    EventWriter(change_events_path(tmp_path, "x")).emit(_make_event("x"))
    refresh_state_after_emit(tmp_path)
    assert _logs_opened_while_working_on(tmp_path, monkeypatch) <= {"x"}
