import json
import os
import subprocess
import sys
import textwrap
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import pytest

from keepsail.core.change_log import ChangeLog
from keepsail.core.events import Actor, Event, serialize_event
from keepsail.core.ulid import new_event_id
from keepsail.store import _layout
from keepsail.store._writer import ChangeWriter, EmitPreconditionError, _remove_staged


def _make_event(change_id: str, event_type: str = "intent_declared") -> Event:
    return Event(
        event_id=new_event_id(),
        type=event_type,
        change_id=change_id,
        timestamp="2026-05-27T10:00:00Z",
        actor=Actor(type="adapter", identifier="test"),
        framework="plain",
        payload={"description": "x"},
    )


def test_only_an_accepted_event_creates_the_directory(tmp_path: Path):
    events_file = _layout.change_log(tmp_path, "c1")
    writer = ChangeWriter(tmp_path, "c1")
    with pytest.raises(EmitPreconditionError, match="illegal as first event"):
        writer.emit(_make_event("c1", "plan_ready"))
    assert writer.recover_completion() is False
    assert not events_file.parent.exists()
    writer.emit(_make_event("c1"))
    assert events_file.is_file()


def test_writer_appends_one_event(tmp_path: Path):
    w = ChangeWriter(tmp_path, "c1")
    events_file = w.path
    after = w.emit(_make_event("c1"))
    lines = events_file.read_text(encoding="utf-8").splitlines()
    assert after.content == events_file.read_bytes()  # returned value == the log after append
    assert len(lines) == 1
    parsed = json.loads(lines[0])
    assert parsed["change_id"] == "c1"
    assert parsed["type"] == "intent_declared"


def test_short_write_is_continued_before_the_value_is_returned(tmp_path: Path, monkeypatch):
    """An ordinary append writes every byte before returning the log value after it."""
    actual_write = os.write

    def short_write(fd, data):
        return actual_write(fd, bytes(data[:5]))

    monkeypatch.setattr("keepsail.store._writer.os.write", short_write)
    w = ChangeWriter(tmp_path, "c1")
    after = w.emit(_make_event("c1"))
    assert after.content == w.path.read_bytes()
    assert len(after.content) > 5 and after.content.endswith(b"\n")


def test_append_without_progress_raises_and_returns_no_value(tmp_path: Path, monkeypatch):
    monkeypatch.setattr("keepsail.store._writer.os.write", lambda _fd, _data: 0)
    w = ChangeWriter(tmp_path, "c1")
    with pytest.raises(OSError, match="append made no progress"):
        w.emit(_make_event("c1"))


@pytest.mark.parametrize("release", [True, False])
def test_journal_staging_retries_windows_sharing_lock(tmp_path, monkeypatch, release):
    journal = tmp_path / "completion-prepared-example.tmp"
    journal.touch()
    original = Path.unlink
    attempts = []

    def unlink(path, *args, **kwargs):
        if path == journal:
            attempts.append(path)
            if not release or len(attempts) == 1:
                error = PermissionError("fixture Windows sharing lock")
                error.winerror = 32
                raise error
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", unlink)
    if release:
        _remove_staged(journal)
        assert len(attempts) == 2
        assert not journal.exists()
    else:
        with pytest.raises(PermissionError) as error:
            _remove_staged(journal)
        assert error.value.winerror == 32
        assert len(attempts) == 4
        assert journal.exists()


@pytest.mark.parametrize("second_type", ["plan_ready", "implementation_started"])
def test_writer_validates_batch_without_staging(tmp_path, monkeypatch, second_type):
    writer = ChangeWriter(tmp_path, "new")
    events = writer.path
    # The Change's own log is empty: the batch starts from no state, so the second
    # event is legal only through the first (still unwritten) candidate.
    events.parent.mkdir(parents=True, exist_ok=True)
    events.write_bytes(b"")
    prefix = events.read_bytes()
    batch = [_make_event("new"), _make_event("new", second_type)]

    def unexpected_staging(*args, **kwargs):
        pytest.fail("ordinary batch validation opened a temporary file")

    monkeypatch.setattr("keepsail.store._writer.tempfile.NamedTemporaryFile", unexpected_staging)
    if second_type == "plan_ready":
        writer.emit_many(batch)
        appended = "".join(serialize_event(event) + "\n" for event in batch).encode("utf-8")
        assert events.read_bytes() == prefix + appended
    else:
        with pytest.raises(EmitPreconditionError, match="INTENT_DECLARED"):
            writer.emit_many(batch)
        assert events.read_bytes() == prefix


def test_ordinary_batch_git_subject_keeps_the_live_knowledge_basis(tmp_path, monkeypatch):
    writer = ChangeWriter(tmp_path, "c1")
    events = writer.path
    writer.emit(_make_event("c1"))
    prefix = events.read_bytes()
    first, second = _make_event("c1"), _make_event("c1")
    validated: list[bytes] = []
    git_knowledge = []

    def observe_authority(log, event, *, ledger_inputs):
        # Nothing hits disk before the whole batch validates.
        assert events.read_bytes() == prefix
        validated.append(log.content)
        inputs = ledger_inputs()
        git_knowledge.append((inputs.revision, inputs.lines))

    monkeypatch.setattr("keepsail.core.emit_validation._validate_authority", observe_authority)
    writer.emit_many([first, second])
    from keepsail.core.knowledge import load_ledger

    # The second candidate is validated against the log including the first ...
    assert validated == [prefix, prefix + (serialize_event(first) + "\n").encode("utf-8")]
    # ... but both Git subjects use the unappended (live) ledger's knowledge basis.
    prefix_log = ChangeLog(tmp_path, "c1", prefix)
    basis = (load_ledger(prefix_log, None)[1], list(prefix_log.lines))
    assert git_knowledge == [basis, basis]


def test_writer_appends_multiple_events(tmp_path: Path):
    w = ChangeWriter(tmp_path, "c1")
    events_file = w.path
    emitted = [_make_event("c1") for _ in range(5)]
    for event in emitted:
        w.emit(event)
    lines = events_file.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 5
    ids = [json.loads(line)["event_id"] for line in lines]
    assert ids == [e.event_id for e in emitted]  # append order preserved


def test_writer_threaded_concurrent_append_no_loss(tmp_path: Path):
    """Multi-thread same-process: 100 threads x 1 event each, 0 loss + 0 torn lines."""
    w = ChangeWriter(tmp_path, "c1")
    events_file = w.path
    n = 100

    def emit_one(i: int) -> None:
        w.emit(_make_event("c1"))  # intent_declared self-loops: every append is legal

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(as_completed([pool.submit(emit_one, i) for i in range(n)]))

    lines = events_file.read_text(encoding="utf-8").splitlines()
    assert len(lines) == n
    parsed = [json.loads(line) for line in lines]  # all parse as valid JSON
    assert len({p["event_id"] for p in parsed}) == n  # no dupes


def test_writer_multi_process_append_no_loss(tmp_path: Path):
    """Multi-PROCESS concurrent append: 4 subprocesses x 25 events.

    Round 2 I-7 fix: same-process ThreadPoolExecutor is GIL-serialized for the
    actual write() syscall, so it doesn't truly exercise spec §3.9 #1
    (multi-agent concurrent append). This spawns real subprocesses.
    """
    events_file = _layout.change_log(tmp_path, "shared")
    worker_script = tmp_path / "worker.py"
    worker_script.write_text(textwrap.dedent(f"""
        import sys
        from pathlib import Path
        from keepsail.core.events import Actor, Event
        from keepsail.core.ulid import new_event_id
        from keepsail.store._writer import ChangeWriter

        wid = sys.argv[1]
        w = ChangeWriter(Path(r"{tmp_path}"), "shared")
        for i in range(25):
            w.emit(Event(
                event_id=new_event_id(),
                type="intent_declared",
                change_id="shared",
                timestamp="2026-05-27T10:00:00Z",
                actor=Actor(type="adapter", identifier=f"worker{{wid}}"),
                framework="plain",
                payload={{"description": "x"}},
            ))
    """), encoding="utf-8")

    procs = [
        subprocess.Popen(
            [sys.executable, str(worker_script), str(i)],
            env={**os.environ},
            stderr=subprocess.PIPE,
        )
        for i in range(4)
    ]
    for p in procs:
        rc = p.wait(timeout=30)
        if rc != 0:
            err = p.stderr.read().decode() if p.stderr else ""
            raise AssertionError(f"worker exited with {rc}: {err}")

    lines = events_file.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 100, f"expected 100 lines, got {len(lines)}"
    # Each line must parse cleanly (no torn writes mid-line)
    parsed = [json.loads(line) for line in lines]
    # All 100 event_ids unique (no event loss, no duplicates)
    assert len({p["event_id"] for p in parsed}) == 100
    # All 4 workers represented
    workers = {p["actor"]["identifier"] for p in parsed}
    assert workers == {"worker0", "worker1", "worker2", "worker3"}


def test_writer_skip_validation_kwarg_exists(tmp_path: Path):
    """Task 1.5 will add emit-time validation; for now, skip_validation kwarg
    is a no-op pass-through (defaults False). This test pins the API shape so
    Task 1.5 can wire validation without breaking existing callers."""
    w = ChangeWriter(tmp_path, "c1")
    events_file = w.path
    w.emit(_make_event("c1"), skip_validation=True)  # must not raise
    assert events_file.exists()


def test_writer_skip_validation_bypasses_illegal(tmp_path: Path):
    """skip_validation=True must bypass emit-time validation even for illegal events.

    Pins the polarity of the `if not skip_validation` guard so a future
    refactor that flips it would fail loudly. (Without this test, the kwarg
    could be silently inverted and the existing happy-path test would still
    pass.)
    """
    w = ChangeWriter(tmp_path, "c1")
    events_file = w.path
    # plan_ready as first event is illegal (must follow intent_declared);
    # default emit would raise EmitPreconditionError. skip_validation=True bypasses.
    w.emit(_make_event("c1", "plan_ready"), skip_validation=True)
    assert events_file.read_text(encoding="utf-8").count("\n") == 1


def test_writer_skip_validation_cannot_create_authorizing_event(tmp_path: Path):
    """A normal bypass must not manufacture lifecycle authority."""
    w = ChangeWriter(tmp_path, "c1")
    events_file = w.path
    with pytest.raises(EmitPreconditionError, match="authorizing"):
        w.emit(_make_event("c1", "plan_approved"), skip_validation=True)
    assert not events_file.exists() or events_file.read_text(encoding="utf-8") == ""


def test_writer_historical_replay_is_explicit(tmp_path: Path):
    w = ChangeWriter(tmp_path, "c1")
    events_file = w.path
    w.emit(
        _make_event("c1", "plan_approved"),
        skip_validation=True,
        historical_replay=True,
    )
    assert events_file.read_text(encoding="utf-8").count("\n") == 1


# F3 (review 2026-07-02): the writer is the single choke point to disk and does
# NOT round-trip parse_event_line, so it needs its own type-only timestamp
# guard — shape, not a transition precondition, hence independent of
# skip_validation.

def test_writer_rejects_non_string_timestamp(tmp_path: Path):
    import dataclasses
    from datetime import datetime, timezone

    from keepsail.store._writer import EmitPreconditionError

    w = ChangeWriter(tmp_path, "c1")
    events_file = w.path
    for bad_ts in (123, datetime(2026, 5, 27, tzinfo=timezone.utc)):
        ev = dataclasses.replace(_make_event("c1"), timestamp=bad_ts)  # type: ignore[arg-type]
        with pytest.raises(EmitPreconditionError, match="timestamp"):
            w.emit(ev, skip_validation=True)
    assert not events_file.exists() or events_file.read_text(encoding="utf-8") == ""


# F4 (review 2026-07-02): emit takes a process lock on a `.events.lock` sentinel
# spanning validate+append. These pin the sentinel naming (== _layout.change_lock(
# root, change)) and that the lock is engaged even on the skip_validation path.

def test_writer_lock_path_is_events_lock_sibling(tmp_path: Path):
    w = ChangeWriter(tmp_path, "c1")
    events_file = _layout.change_log(tmp_path, "c1")
    assert w._lock_path == events_file.parent / ".events.lock"
    # canonical sentinel path == the Change's lock in the store layout
    assert w._lock_path == _layout.change_lock(tmp_path, "c1")


def test_writer_skip_validation_still_creates_lock_sentinel(tmp_path: Path):
    """skip_validation bypasses validation but the append still holds the process lock,
    so the `.events.lock` sentinel is created next to events.jsonl."""
    w = ChangeWriter(tmp_path, "c1")
    events_file = w.path
    w.emit(_make_event("c1"), skip_validation=True)
    assert (events_file.parent / ".events.lock").exists()


def test_writer_accepts_empty_string_timestamp(tmp_path: Path):
    # type-only guard: "" is a str (the dispatcher stamps blanks before emit)
    import dataclasses

    w = ChangeWriter(tmp_path, "c1")
    events_file = w.path
    w.emit(dataclasses.replace(_make_event("c1"), timestamp=""), skip_validation=True)
    assert events_file.read_text(encoding="utf-8").count("\n") == 1


@pytest.mark.parametrize("listed, hint", [(["Foo"], "'Foo'"), (["something"], "another id")])
def test_a_first_event_is_refused_in_a_directory_listed_under_another_name(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, listed: list[str], hint: str) -> None:
    """What a file system that ignores case shows when `foo` is written after `Foo`."""
    writer = ChangeWriter(tmp_path, "foo")
    monkeypatch.setattr("keepsail.store._writer.os.listdir", lambda _path: listed)
    with pytest.raises(EmitPreconditionError, match=hint):
        writer.emit(_make_event("foo"))
    assert not writer.path.exists()


def test_two_changes_never_share_a_log(tmp_path: Path) -> None:
    """On this machine's own file system, whichever kind it is."""
    ChangeWriter(tmp_path, "Foo").emit(_make_event("Foo"))
    other = ChangeWriter(tmp_path, "foo")
    if other.path.exists():
        with pytest.raises(EmitPreconditionError, match="'Foo'"):
            other.emit(_make_event("foo"))
    else:
        other.emit(_make_event("foo"))
    assert b'"foo"' not in ChangeWriter(tmp_path, "Foo").path.read_bytes()


def test_a_failure_before_the_first_byte_is_not_uncertain(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from keepsail.store._writer import AppendUncertain

    writer = ChangeWriter(tmp_path, "c1")

    def denied(*_args: object) -> int:
        raise PermissionError("access denied")

    monkeypatch.setattr("keepsail.store._writer.os.open", denied)
    with pytest.raises(PermissionError) as caught:
        writer.emit(_make_event("c1"))
    assert not isinstance(caught.value, AppendUncertain)


@pytest.mark.parametrize("failing_write, uncertain", [(1, False), (2, True)])
@pytest.mark.parametrize("raises", [True, False])
def test_an_append_is_uncertain_from_its_first_written_byte(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raises: bool, failing_write: int,
        uncertain: bool) -> None:
    from keepsail.store._writer import AppendUncertain

    real, calls = os.write, []

    def failing(fd: int, data: bytes) -> int:
        calls.append(fd)
        if len(calls) < failing_write:
            return real(fd, bytes(data[:5]))
        if raises:
            raise OSError("no space left")
        return 0

    writer = ChangeWriter(tmp_path, "c1")
    monkeypatch.setattr("keepsail.store._writer.os.write", failing)
    with pytest.raises(OSError) as caught:
        writer.emit(_make_event("c1"))
    assert isinstance(caught.value, AppendUncertain) is uncertain
    assert len(writer.path.read_bytes()) == (5 if uncertain else 0)


@pytest.mark.parametrize("completion", [False, True])
def test_an_append_is_refused_when_the_log_it_is_based_on_changed(
        tmp_path: Path, completion: bool) -> None:
    from keepsail.store import changes
    from tests.unit.core.test_completion_transaction import pair

    change = "delivery"
    decided_on = changes.emit(tmp_path, _make_event(change))
    now = changes.emit(tmp_path, _make_event(change, "sensor_crashed"), skip_validation=True)
    events = pair() if completion else [_make_event(change, "plan_ready")]
    with pytest.raises(changes.LogChanged, match="'delivery' changed after it was read"):
        changes.append(tmp_path, events, based_on=decided_on)
    assert changes.read(tmp_path, change).content == now.content
    # No completion journal either: a recovery would write the refused events.
    assert changes.recover_completion(tmp_path, change) is None


def test_an_append_goes_ahead_when_the_log_it_is_based_on_is_unchanged(tmp_path: Path) -> None:
    from keepsail.store import changes

    empty = changes.read(tmp_path, "c1")
    first = changes.emit(tmp_path, _make_event("c1"), based_on=empty)
    again = changes.read(tmp_path, "c1")
    assert again is not first
    after = changes.emit(tmp_path, _make_event("c1", "sensor_crashed"), skip_validation=True,
                         based_on=again)
    assert after.content == changes.read(tmp_path, "c1").content != first.content


def test_the_log_of_another_change_is_no_basis(tmp_path: Path) -> None:
    from keepsail.store import changes

    with pytest.raises(ValueError, match="cannot be the basis"):
        changes.emit(tmp_path, _make_event("c1"), based_on=changes.read(tmp_path, "c2"))
    assert not changes.has_log(tmp_path, "c1")
