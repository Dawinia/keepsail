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
    record = switch_abandoning(tmp_path, confirmed=["open-one"],
                               confirmation="interactive 'abandon 1'")
    assert record["abandoned"] == ["open-one"]
    assert record["owner_confirmation"] == "interactive 'abandon 1'"
    ensure_switched(tmp_path)  # switched from now on


def test_abandoning_refuses_when_open_changes_differ_from_the_confirmed_list(
        tmp_path: Path) -> None:
    legacy = _legacy(tmp_path, ("open-one", "intent_declared"))
    # Another (older-release) process opens a Change after the owner confirmed.
    EventWriter(legacy).emit(_make_event("open-two", "intent_declared"))
    with pytest.raises(LogSwitchError, match="changed since the owner confirmed"):
        switch_abandoning(tmp_path, confirmed=["open-one"],
                          confirmation="interactive 'abandon 1'")
    assert not switch_record_path(tmp_path).exists()


def test_abandoning_with_an_empty_confirmation_refuses_when_something_is_open(
        tmp_path: Path) -> None:
    _legacy(tmp_path, ("open-one", "intent_declared"))
    with pytest.raises(LogSwitchError, match="changed since the owner confirmed"):
        switch_abandoning(tmp_path, confirmed=[], confirmation="")
    assert not switch_record_path(tmp_path).exists()


def test_abandon_open_cli_refuses_when_the_former_log_changes_after_confirmation(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import keepsail.core.log_switch as log_switch

    legacy = _legacy(tmp_path, ("done", "intent_declared"), ("done", "intent_abandoned"))
    real = log_switch.open_legacy_changes
    calls = {"n": 0}

    def racing(root: Path):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        if calls["n"] == 2:  # between the owner's snapshot and the record
            EventWriter(legacy).emit(_make_event("late", "intent_declared"))
        return real(root)

    monkeypatch.setattr(log_switch, "open_legacy_changes", racing)
    result = CliRunner().invoke(
        main, ["--workspace", str(tmp_path), "state", "switch", "--abandon-open"])
    assert result.exit_code == 2, result.output
    assert "changed since the owner confirmed" in result.output
    assert not switch_record_path(tmp_path).exists()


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
    # Python 3.10's pathlib bound io.open at import time; track Path.open too.
    real_path_open = Path.open

    def tracking_path_open(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        if self.name == "events.jsonl":
            opened.add(self.parent.name)
        return real_path_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", tracking_path_open)
    try:
        EventWriter(change_events_path(root, "x")).emit(_make_event("x", "plan_ready"))
        refresh_state_after_emit(root, "x")
    finally:
        monkeypatch.setattr(io, "open", real_open)
        monkeypatch.setattr(Path, "open", real_path_open)
    from keepsail.core.paths import state_path
    from keepsail.core.state_yaml import read_state_yaml

    assert (read_state_yaml(state_path(root))["changes"]["x"]["current_state"]
            == "AWAITING_PLAN_REVIEW")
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


# --- the former log is folded by the previous release's reader (frozen copy) ---

_REPO = Path(__file__).resolve().parents[3]
_FIXTURE = _REPO / "tests" / "fixtures" / "legacy-log" / "recovery-envelope.json"
_V2 = _REPO / ".harness" / "attestations" / "v2" / "2026-11-09-done-verification-preflight.jsonl"


def _committed_text(path: Path) -> str:
    # A Windows checkout may convert line endings; the committed bytes use LF.
    return path.read_bytes().decode("utf-8").replace("\r\n", "\n")


def _recovered_lines() -> tuple[str, list[str]]:
    """A recovered Change: its retained source prefix, then its recovery envelope."""
    from hashlib import sha256

    envelope = json.loads(_FIXTURE.read_text(encoding="utf-8"))
    payload = envelope["payload"]
    source = _committed_text(_REPO / payload["source_path"])
    assert sha256(source.encode("utf-8")).hexdigest() == payload["source_sha256"]
    payload["source_text"] = source
    prefix = [line for line in source.splitlines() if line.strip()][:payload["prefix_count"]]
    return envelope["change_id"], [*prefix, json.dumps(envelope)]


def _v2_lines(*, merged: bool) -> tuple[str, list[str]]:
    """A Change carried as a compact attestation/v2 line (READY_TO_MERGE), maybe merged."""
    line = _committed_text(_V2).strip()
    change = json.loads(line)["change_id"]
    lines = [line]
    if merged:
        lines.append(json.dumps({
            "event_id": "ev_legacy_merged", "type": "merged", "change_id": change,
            "timestamp": "2026-11-10T00:00:00Z", "actor": {"type": "ci", "identifier": "t"},
            "framework": "plain", "payload": {"merge_commit_sha": "0" * 40}}))
    return change, lines


def _legacy_lines(root: Path, lines: list[str]) -> Path:
    path = root / ".harness" / "events.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes("".join(line + "\n" for line in lines).encode("utf-8"))
    return path


def test_former_log_with_v2_lines_and_recovery_envelopes_folds_like_the_former_release(
        tmp_path: Path) -> None:
    from keepsail.core._legacy_log import legacy_states

    recovered, recovery = _recovered_lines()
    attested, v2 = _v2_lines(merged=True)
    legacy = _legacy_lines(tmp_path, [*recovery, *v2])
    before = legacy.read_bytes()
    states = legacy_states(before.decode("utf-8"))
    # The recovery envelope's retained events are folded: the Change is merged.
    assert states[recovered].current_state == "ARCHIVED"
    assert states[recovered].merge_commit_sha is not None
    assert states[attested].current_state == "ARCHIVED"
    ensure_switched(tmp_path)
    assert _record(tmp_path)["abandoned"] == []
    assert legacy.read_bytes() == before


def test_former_log_with_an_open_v2_change_is_refused_and_can_be_abandoned(
        tmp_path: Path) -> None:
    _, recovery = _recovered_lines()
    attested, v2 = _v2_lines(merged=False)
    _legacy_lines(tmp_path, [*recovery, *v2])
    with pytest.raises(LogSwitchError) as excinfo:
        ensure_switched(tmp_path)
    assert excinfo.value.open_changes == [attested]
    assert not switch_record_path(tmp_path).exists()
    record = switch_abandoning(tmp_path, confirmed=[attested],
                               confirmation="interactive 'abandon 1'")
    assert record["abandoned"] == [attested]


def test_former_log_line_the_former_reader_refused_still_refuses(tmp_path: Path) -> None:
    _, v2 = _v2_lines(merged=True)
    damaged = json.loads(v2[0])
    damaged["expected_state"] = "ARCHIVED"  # digest no longer matches
    _legacy_lines(tmp_path, [json.dumps(damaged)])
    with pytest.raises(LogSwitchError, match="cannot be read"):
        ensure_switched(tmp_path)
    assert not switch_record_path(tmp_path).exists()


# --- concurrent first switch ---

def test_concurrent_first_switch_decides_once(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import threading
    import time

    import keepsail.core.log_switch as log_switch
    from keepsail.core.file_lock import exclusive_file_lock

    (tmp_path / ".harness").mkdir()
    lock = tmp_path / ".harness" / "changes" / ".switch.lock"
    holding, done = threading.Event(), threading.Event()
    errors: list[BaseException] = []

    def first() -> None:  # another process deciding the switch right now
        with exclusive_file_lock(lock):
            holding.set()
            time.sleep(0.3)
            log_switch._write_record(tmp_path, {"version": log_switch.SWITCH_VERSION,
                                                "decided_at": "first", "legacy_sha256": None,
                                                "abandoned": [], "owner_confirmation": None})

    def second() -> None:
        try:
            ensure_switched(tmp_path)
        except BaseException as exc:  # pragma: no cover - reported below
            errors.append(exc)
        finally:
            done.set()

    def no_second_decision(root: Path) -> None:
        raise AssertionError("the switch was decided twice")

    monkeypatch.setattr(log_switch, "open_legacy_changes", no_second_decision)
    a = threading.Thread(target=first)
    a.start()
    assert holding.wait(5)
    b = threading.Thread(target=second)
    b.start()
    a.join(10)
    b.join(10)
    assert done.is_set() and errors == []
    assert _record(tmp_path)["decided_at"] == "first"


def test_switch_record_uses_its_own_temporary_file(tmp_path: Path) -> None:
    # A temporary name shared by concurrent writers is occupied here.
    (tmp_path / ".harness" / "changes" / ".switch.json.tmp").mkdir(parents=True)
    ensure_switched(tmp_path)
    assert _record(tmp_path)["abandoned"] == []
    assert [p.name for p in (tmp_path / ".harness" / "changes").iterdir()
            if p.name.endswith(".tmp") and p.is_file()] == []


# --- state.yaml entries of the former single log ---

def test_refresh_drops_index_entries_without_a_change_log(tmp_path: Path) -> None:
    from dataclasses import asdict

    from keepsail.core.paths import state_path
    from keepsail.core.state import ChangeState
    from keepsail.core.state_yaml import write_state_index

    (tmp_path / ".harness").mkdir()
    ghost = asdict(ChangeState(change_id="ghost", current_state="IMPLEMENTATION_IN_PROGRESS",
                               last_event_at="2999-01-01T00:00:00Z"))
    write_state_index(state_path(tmp_path), {"ghost": ghost}, last_reduced_event_id="")
    EventWriter(change_events_path(tmp_path, "x")).emit(_make_event("x"))
    refresh_state_after_emit(tmp_path)
    assert set(load_change_index(tmp_path)) == {"x"}
    result = CliRunner().invoke(main, ["--workspace", str(tmp_path), "--json", "status"])
    assert result.exit_code == 0, result.output
    assert [c["change_id"] for c in json.loads(result.output)["data"]["changes"]] == ["x"]


def _index_with(root: Path, *change_ids: str) -> None:
    from dataclasses import asdict

    from keepsail.core.paths import state_path
    from keepsail.core.state import ChangeState
    from keepsail.core.state_yaml import write_state_index

    entries = {cid: asdict(ChangeState(change_id=cid, current_state="IMPLEMENTATION_IN_PROGRESS",
                                       last_event_at="2999-01-01T00:00:00Z"))
               for cid in change_ids}
    write_state_index(state_path(root), entries, last_reduced_event_id="")


def _indexed(root: Path) -> set[str]:
    from keepsail.core.paths import state_path
    from keepsail.core.state_yaml import read_state_yaml

    return set(read_state_yaml(state_path(root))["changes"])


def test_switch_drops_former_index_entries(tmp_path: Path) -> None:
    """Plan C1.4: once the switch record is written, state.yaml holds no Change
    without a per-Change log, so the hook and the active pick never see one."""
    _legacy(tmp_path, ("old", "intent_declared"), ("old", "intent_abandoned"))
    _index_with(tmp_path, "old", "ghost")
    ensure_switched(tmp_path)
    assert _indexed(tmp_path) == set()
    EventWriter(change_events_path(tmp_path, "x")).emit(_make_event("x"))
    refresh_state_after_emit(tmp_path, "x")  # a per-Change refresh
    assert _indexed(tmp_path) == {"x"}


def test_abandon_open_drops_the_abandoned_index_entries(tmp_path: Path) -> None:
    _legacy(tmp_path, ("open-one", "intent_declared"))
    _index_with(tmp_path, "open-one")
    switch_abandoning(tmp_path, confirmed=["open-one"], confirmation="interactive 'abandon 1'")
    assert _indexed(tmp_path) == set()
    EventWriter(change_events_path(tmp_path, "x")).emit(_make_event("x"))
    refresh_state_after_emit(tmp_path, "x")
    assert _indexed(tmp_path) == {"x"}
    from keepsail.core.state_snapshot import load_state_snapshot

    assert load_state_snapshot(tmp_path).change_id == "x"


def test_former_log_that_cannot_be_opened_refuses_the_switch(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An OSError reading the former log is a switch refusal, also for --abandon-open."""
    legacy = _legacy(tmp_path, ("done", "intent_declared"), ("done", "intent_abandoned"))
    real = Path.read_bytes

    def denied(self: Path) -> bytes:
        if self == legacy:
            raise PermissionError("access denied")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", denied)
    with pytest.raises(LogSwitchError, match="cannot be read"):
        ensure_switched(tmp_path)
    for argv in (["state", "switch"], ["state", "switch", "--abandon-open"]):
        result = CliRunner().invoke(main, ["--workspace", str(tmp_path), *argv])
        assert result.exit_code == 2, (argv, result.output)
        assert "cannot be read" in result.output
    assert not switch_record_path(tmp_path).exists()


def test_status_of_one_change_reads_only_its_own_log(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Plan C1.2: a command about one Change refreshes only that Change's index
    entry, even when state.yaml is missing and other logs are unindexed."""
    from keepsail.core.paths import state_path

    (tmp_path / ".harness").mkdir()
    for n in range(5):
        EventWriter(change_events_path(tmp_path, f"old-{n}")).emit(_make_event(f"old-{n}"))
    EventWriter(change_events_path(tmp_path, "x")).emit(_make_event("x"))
    refresh_state_after_emit(tmp_path)
    state_path(tmp_path).unlink()
    opened: set[str] = set()
    real_open = io.open

    def tracking_open(file, *args, **kwargs):  # type: ignore[no-untyped-def]
        path = Path(str(file))
        if path.name == "events.jsonl":
            opened.add(path.parent.name)
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(io, "open", tracking_open)
    # Python 3.10's pathlib bound io.open at import time; track Path.open too.
    real_path_open = Path.open

    def tracking_path_open(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        if self.name == "events.jsonl":
            opened.add(self.parent.name)
        return real_path_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", tracking_path_open)
    try:
        result = CliRunner().invoke(main, ["--workspace", str(tmp_path), "status", "x"])
        unknown = CliRunner().invoke(main, ["--workspace", str(tmp_path), "status", "nope"])
    finally:
        monkeypatch.setattr(io, "open", real_open)
        monkeypatch.setattr(Path, "open", real_path_open)
    assert result.exit_code == 0, result.output
    assert unknown.exit_code == 2 and "unknown change slug" in unknown.output
    assert opened == {"x"}
    assert set(load_change_index(tmp_path)) == {"x", *(f"old-{n}" for n in range(5))}


def test_emitting_for_one_change_does_not_fold_other_changes(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An interrupted refresh left another Change's log unindexed: the next emit
    path for Change x still reads only x's log."""
    (tmp_path / ".harness").mkdir()
    EventWriter(change_events_path(tmp_path, "x")).emit(_make_event("x"))
    refresh_state_after_emit(tmp_path)
    # Appended without a refresh (an interrupted post-emit refresh).
    EventWriter(change_events_path(tmp_path, "other")).emit(_make_event("other"))
    assert _logs_opened_while_working_on(tmp_path, monkeypatch) <= {"x"}


def test_first_listing_in_an_old_workspace_switches_without_deadlock(tmp_path: Path) -> None:
    """A former state.yaml + finished former log: the first listing command switches,
    drops the former index entries and returns (the state lock is not re-entered)."""
    import threading

    _legacy(tmp_path, ("old", "intent_declared"), ("old", "intent_abandoned"))
    (tmp_path / ".harness" / "state.yaml").write_text(
        "last_reduced_event_id: ''\nchanges: {}\n", encoding="utf-8")
    done: list[int] = []
    worker = threading.Thread(target=lambda: done.append(
        CliRunner().invoke(main, ["--workspace", str(tmp_path), "change", "list"]).exit_code),
        daemon=True)
    worker.start()
    worker.join(timeout=30)
    assert done == [0]
    assert switch_record_path(tmp_path).is_file()


def test_former_index_entries_are_dropped_before_the_record_is_published(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A crash after the cleanup and before the record leaves no record: the next run
    decides again; a crash can never leave a record beside former index entries."""
    import keepsail.core.log_switch as log_switch

    _legacy(tmp_path, ("old", "intent_declared"), ("old", "intent_abandoned"))
    state = tmp_path / ".harness" / "state.yaml"
    state.write_text("last_reduced_event_id: ''\nchanges:\n  ghost:\n"
                     "    change_id: ghost\n    current_state: IMPLEMENTATION_IN_PROGRESS\n",
                     encoding="utf-8")

    def crash(root: Path, record: dict) -> None:
        raise RuntimeError("crash before publishing")

    monkeypatch.setattr(log_switch, "_write_record", crash)
    with pytest.raises(RuntimeError):
        ensure_switched(tmp_path)
    assert not switch_record_path(tmp_path).exists()
    assert "ghost" not in state.read_text(encoding="utf-8")
    monkeypatch.undo()
    ensure_switched(tmp_path)
    assert switch_record_path(tmp_path).is_file()


def test_event_log_keeps_each_changes_append_order(tmp_path: Path) -> None:
    from dataclasses import replace

    (tmp_path / ".harness").mkdir()
    first = replace(_make_event("a"), timestamp="2026-05-27T10:00:05Z")
    second = replace(_make_event("a", "intent_abandoned"), timestamp="2026-05-27T10:00:01Z")
    other = replace(_make_event("b"), timestamp="2026-05-27T10:00:03Z")
    EventWriter(change_events_path(tmp_path, "a")).emit(first)
    EventWriter(change_events_path(tmp_path, "a")).emit(second)
    EventWriter(change_events_path(tmp_path, "b")).emit(other)
    result = CliRunner().invoke(main, ["--workspace", str(tmp_path), "--json", "event", "log"])
    assert result.exit_code == 0, result.output
    ids = [row["event_id"] for row in json.loads(result.output)["data"]["events"]]
    assert ids.index(first.event_id) < ids.index(second.event_id)


def test_former_log_that_is_not_a_regular_file_refuses(tmp_path: Path) -> None:
    (tmp_path / ".harness" / "events.jsonl").mkdir(parents=True)
    with pytest.raises(LogSwitchError, match="not a regular file"):
        ensure_switched(tmp_path)
    assert not switch_record_path(tmp_path).exists()


def test_single_change_refresh_repairs_a_missing_index_completely(tmp_path: Path) -> None:
    (tmp_path / ".harness").mkdir()
    for cid in ("a", "b"):
        EventWriter(change_events_path(tmp_path, cid)).emit(_make_event(cid))
    refresh_state_after_emit(tmp_path)
    state = tmp_path / ".harness" / "state.yaml"
    state.unlink()
    EventWriter(change_events_path(tmp_path, "a")).emit(_make_event("a", "plan_ready"))
    refresh_state_after_emit(tmp_path, "a")
    text = state.read_text(encoding="utf-8")
    assert "\n  a:" in text and "\n  b:" in text


def test_malformed_state_index_is_repaired_from_summaries(tmp_path: Path) -> None:
    (tmp_path / ".harness").mkdir()
    for cid in ("a", "b"):
        EventWriter(change_events_path(tmp_path, cid)).emit(_make_event(cid))
    refresh_state_after_emit(tmp_path)
    state = tmp_path / ".harness" / "state.yaml"
    state.write_text("changes: [unclosed\n", encoding="utf-8")
    refresh_state_after_emit(tmp_path, "a")
    text = state.read_text(encoding="utf-8")
    assert "\n  a:" in text and "\n  b:" in text
