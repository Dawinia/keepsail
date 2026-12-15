"""Tests for the store's cache refresh (`keepsail.store.changes.refresh`): each Change's
summary and the list of finished Changes.

Every emit site (CLI commands, dispatcher result handler, adapter observe loop) calls
it after writing to a Change's log, so the next reader need not fold that log again.
Listing commands bring every Change's caches up to date.
"""

import builtins
import io
import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from keepsail.cli import main
from keepsail.store import _layout, changes
from tests.unit.store.test_writer import _make_event

finished_path = _layout.finished_changes
summary_path = _layout.change_summary
change_events_path = _layout.change_log


def _state(root: Path, change_id: str) -> dict:
    return json.loads(summary_path(root, change_id).read_text(encoding="utf-8"))["state"]


def _finished(root: Path) -> list[str]:
    return json.loads(finished_path(root).read_text(encoding="utf-8"))["changes"]


def test_refresh_writes_the_summary(tmp_path: Path):
    (tmp_path / ".harness").mkdir()
    changes.emit(tmp_path, _make_event("c1"))
    changes.refresh(tmp_path)
    assert _state(tmp_path, "c1")["current_state"] == "INTENT_DECLARED"
    assert _finished(tmp_path) == []
    assert not (tmp_path / ".harness" / "state.yaml").exists()


def test_refresh_without_any_change(tmp_path: Path):
    """A refresh must not fail when no Change log exists yet (a refused first emit)."""
    (tmp_path / ".harness").mkdir()
    changes.refresh(tmp_path)
    changes.refresh(tmp_path, "c1")
    assert _finished(tmp_path) == []
    assert not summary_path(tmp_path, "c1").exists()


def test_refresh_serializes_multiple_calls(tmp_path: Path):
    """Multiple consecutive refresh calls must produce a stable result.

    No real concurrency test here (covered through the shared lock module); this
    verifies the lock acquire/release cycle works repeatedly in one process.
    """
    (tmp_path / ".harness").mkdir()
    for t in ("intent_declared", "plan_ready", "plan_approved"):
        changes.emit(tmp_path, _make_event("c1", t))
    for _ in range(3):
        changes.refresh(tmp_path)
    assert _state(tmp_path, "c1")["current_state"] == "PLAN_APPROVED"


# --- The list of finished Changes ---

def test_finishing_a_change_adds_it_to_the_list(tmp_path: Path) -> None:
    (tmp_path / ".harness").mkdir()
    for cid in ("a", "b"):
        changes.emit(tmp_path, _make_event(cid))
        changes.refresh(tmp_path, cid)
    changes.emit(tmp_path, _make_event("a", "intent_abandoned"))
    changes.refresh(tmp_path, "a")
    assert _finished(tmp_path) == ["a"]


@pytest.mark.parametrize("damage", [None, b"", b"[]", b"\xff", b'{"version": "other"}',
                                    b'{"version": "finished-changes/v1", "changes": [1]}'])
def test_a_listing_command_completes_a_lost_or_damaged_list(
        tmp_path: Path, damage: bytes | None) -> None:
    _workspace(tmp_path, 3)
    if damage is None:
        finished_path(tmp_path).unlink()
    else:
        finished_path(tmp_path).write_bytes(damage)
    result = CliRunner().invoke(main, ["--workspace", str(tmp_path), "change", "list"])
    assert result.exit_code == 0, result.output
    assert _finished(tmp_path) == ["old-0", "old-1", "old-2"]


def test_a_command_about_one_change_notes_only_that_change(tmp_path: Path) -> None:
    """After the list is lost it fills again one Change at a time, without folding the
    others; what it does not name is simply looked at."""
    _workspace(tmp_path, 3)
    finished_path(tmp_path).unlink()
    changes.refresh(tmp_path, "old-1")
    assert _finished(tmp_path) == ["old-1"]


# --- plan C1.2: per-Change summaries and listing commands ---


def _track_opens(root: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[set[str], object]:
    """Record every file under ROOT opened through io.open / builtins.open."""
    opened: set[str] = set()
    real_io, real_builtin = io.open, builtins.open

    def tracking(real):  # type: ignore[no-untyped-def]
        def _open(file, *args, **kwargs):  # type: ignore[no-untyped-def]
            if isinstance(file, (str, Path)):
                try:
                    opened.add(Path(str(file)).resolve().relative_to(root.resolve()).as_posix())
                except ValueError:
                    pass
            return real(file, *args, **kwargs)

        return _open

    # Python 3.10's pathlib bound io.open at import time; track Path.open too.
    real_path_open = Path.open

    def path_open(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        return tracking(lambda _f, *a, **k: real_path_open(self, *a, **k))(self, *args, **kwargs)

    monkeypatch.setattr(io, "open", tracking(real_io))
    monkeypatch.setattr(builtins, "open", tracking(real_builtin))
    monkeypatch.setattr(Path, "open", path_open)

    def stop() -> None:
        monkeypatch.setattr(io, "open", real_io)
        monkeypatch.setattr(builtins, "open", real_builtin)
        monkeypatch.setattr(Path, "open", real_path_open)

    return opened, stop


def _workspace(root: Path, finished: int) -> None:
    (root / ".harness").mkdir(parents=True)
    for n in range(finished):
        changes.emit(root, _make_event(f"old-{n}"))
        changes.emit(root, _make_event(f"old-{n}", "intent_abandoned"))
    changes.emit(root, _make_event("x"))
    changes.refresh(root)  # a listing refresh: every summary is current


def _work_on_x(root: Path, monkeypatch: pytest.MonkeyPatch) -> set[str]:
    opened, stop = _track_opens(root, monkeypatch)
    try:
        changes.emit(root, _make_event("x", "plan_ready"))
        changes.refresh(root, "x")
        result = CliRunner().invoke(main, ["--workspace", str(root), "status", "x"])
    finally:
        stop()  # type: ignore[operator]
    assert result.exit_code == 0, result.output
    return opened


def test_emit_and_status_of_one_change_do_not_grow_with_terminal_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Plan C1.2: with 0 or 50 terminal Changes, emit + refresh + `status x` open
    the same files: x's log and summary, and the list of finished Changes."""
    _workspace(tmp_path / "zero", 0)
    _workspace(tmp_path / "fifty", 50)
    zero = _work_on_x(tmp_path / "zero", monkeypatch)
    fifty = _work_on_x(tmp_path / "fifty", monkeypatch)
    assert zero == fifty
    assert {
        ".harness/changes/x/events.jsonl",
        ".harness/changes/x/summary.json",
        ".harness/changes/.finished.json",
    } <= fifty
    assert not any("old-" in path for path in fifty)
    summary = json.loads(summary_path(tmp_path / "fifty", "old-0").read_text(encoding="utf-8"))
    assert summary["state"]["current_state"] == "ABANDONED"
    assert summary["log_size"] == change_events_path(tmp_path / "fifty", "old-0").stat().st_size


def _logs_opened(opened: set[str]) -> set[str]:
    return {path.split("/")[2] for path in opened if path.endswith("/events.jsonl")}


def _listing(root: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[set[str], list[str]]:
    """The logs opened by the listing commands, and their outputs.

    `status` without a Change first asks which Change governs: that opens the log of
    every unfinished Change (a summary never stands in for a log that cannot be read),
    never a finished one's; its openings are checked here and not returned."""
    logs: set[str] = set()
    outputs = []
    for argv in (
        ["change", "list"],
        ["status"],
        ["--json", "status"],
        ["status", "--all"],
        ["--json", "report"],
    ):
        opened, stop = _track_opens(root, monkeypatch)
        try:
            result = CliRunner().invoke(main, ["--workspace", str(root), *argv])
        finally:
            stop()  # type: ignore[operator]
        assert result.exit_code == 0, (argv, result.output)
        outputs.append(result.output)
        if argv[-1] == "status":
            assert not any(name.startswith("old-") for name in _logs_opened(opened))
        else:
            logs |= _logs_opened(opened)
    return logs, outputs


def test_listing_commands_read_no_change_log_while_summaries_are_current(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _workspace(tmp_path, 3)
    changes.emit(tmp_path, _make_event("y"))
    changes.emit(tmp_path, _make_event("y", "plan_ready"))
    changes.refresh(tmp_path, "y")
    opened, outputs = _listing(tmp_path, monkeypatch)
    assert opened == set()
    # No-argument status shows the active Change's full stored state.
    active = json.loads(outputs[2])["data"]["changes"]
    assert [c["change_id"] for c in active] == ["y"]
    assert active[0]["current_state"] == "AWAITING_PLAN_REVIEW"
    assert active[0]["event_counts"] == {"intent_declared": 1, "plan_ready": 1}


def test_listing_commands_read_no_change_log_for_historical_review_progress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Plan C1.2: with historical review governance configured, a Change awaiting
    review without new-contract evidence still reads no log in no-argument
    `status` / `status --all`; `status <change>` keeps the historical progress."""
    _workspace(tmp_path, 3)
    changes.emit(tmp_path, _make_event("y"))
    changes.emit(tmp_path, _make_event("y", "plan_ready"))
    changes.refresh(tmp_path, "y")
    (tmp_path / ".harness/review-governance.yaml").write_text(
        "version: 1\nreview:\n  sources:\n    human:\n      kind: human\n"
        "  roles:\n    plan-reviewer:\n      participants: [human]\n      min_independent: 1\n",
        encoding="utf-8",
    )
    opened, outputs = _listing(tmp_path, monkeypatch)
    assert opened == set()
    assert "status y" in outputs[1]
    active = json.loads(outputs[2])["data"]["changes"]
    assert active[0]["reviewer"] == "plan-reviewer"
    assert "review_progress" not in active[0]
    one = CliRunner().invoke(main, ["--workspace", str(tmp_path), "--json", "status", "y"])
    assert one.exit_code == 0, one.output
    assert json.loads(one.output)["data"]["changes"][0]["review_progress"]["reviewer"] == (
        "plan-reviewer"
    )


def test_a_deleted_or_stale_summary_is_rebuilt_from_its_log_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _workspace(tmp_path, 3)
    _, before = _listing(tmp_path, monkeypatch)
    summary_path(tmp_path, "old-1").unlink()
    # Appended without a refresh: x's summary is stale.
    changes.emit(tmp_path, _make_event("x", "plan_ready"))
    opened, _ = _listing(tmp_path, monkeypatch)
    assert opened == {"old-1", "x"}
    assert summary_path(tmp_path, "old-1").is_file()
    assert _state(tmp_path, "x")["current_state"] == "AWAITING_PLAN_REVIEW"
    again, after = _listing(tmp_path, monkeypatch)
    assert again == set()
    assert after[0] != before[0]  # `change list` shows x's new state


def test_state_rebuild_rebuilds_every_summary_and_the_list(tmp_path: Path) -> None:
    _workspace(tmp_path, 2)
    for cid in ("old-0", "old-1", "x"):
        summary_path(tmp_path, cid).unlink()
    finished_path(tmp_path).unlink()
    result = CliRunner().invoke(main, ["--workspace", str(tmp_path), "state", "rebuild"])
    assert result.exit_code == 0, result.output
    assert all(summary_path(tmp_path, cid).is_file() for cid in ("old-0", "old-1", "x"))
    assert _finished(tmp_path) == ["old-0", "old-1"]


def test_summary_keeps_the_latest_check_conclusions_per_tree(tmp_path: Path) -> None:
    from keepsail.core.check_conclusions import conclusions_by_tree
    from keepsail.core.events import Actor, Event

    def verification(event_id: str, kind: str, tree: str) -> Event:
        return Event(
            event_id=event_id,
            type=kind,
            change_id="c",
            timestamp="t",
            actor=Actor(type="cli", identifier="t"),
            framework="plain",
            payload={"check_conclusions": {"product_tree": tree, "records": []}},
        )

    found = conclusions_by_tree(
        [
            verification("e1", "verification_failed", "t1"),
            verification("e2", "verification_passed", "t1"),
            verification("e3", "verification_failed", "t2"),
        ]
    )
    assert {tree: row["event_id"] for tree, row in found.items()} == {"t1": "e2", "t2": "e3"}
