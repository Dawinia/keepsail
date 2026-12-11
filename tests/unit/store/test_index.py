"""Tests for the store's index refresh (`keepsail.store.changes.refresh`,
formerly `post_emit_refresh`) (Task 1.9 / B-3 fix).

Per keepsail v0.1 Phase 1 plan: every emit site (CLI commands, dispatcher
result handler, adapter observe loop) must call `refresh_state_after_emit`
synchronously after writing to a Change's events.jsonl, so state.yaml never lags the event
stream. v0.1 = full rebuild per lifecycle-event-model §3.8.2.
"""

from pathlib import Path

from keepsail.store import _layout, changes
from keepsail.store._index import read_state_yaml
from tests.unit.store.test_writer import _make_event


def test_refresh_writes_state_yaml(tmp_path: Path):
    harness = tmp_path / ".harness"
    harness.mkdir()
    state = harness / "state.yaml"
    changes.emit(tmp_path, _make_event("c1"))
    changes.refresh(tmp_path)
    assert state.exists()
    data = read_state_yaml(state)
    assert "c1" in data["changes"]
    assert data["changes"]["c1"]["current_state"] == "INTENT_DECLARED"


def test_refresh_with_no_events_file(tmp_path: Path):
    """refresh_state_after_emit must not crash if no Change log exists yet.

    Edge case: first emit fails before writer creates the file, but caller still
    calls refresh. Should be a no-op that produces an empty state.yaml.
    """
    harness = tmp_path / ".harness"
    harness.mkdir()
    changes.refresh(tmp_path)
    state = harness / "state.yaml"
    assert state.exists()
    data = read_state_yaml(state)
    assert data["changes"] == {}
    assert data["last_reduced_event_id"] == ""



def test_an_unreadable_index_is_rewritten_even_when_no_change_is_unfinished(
    tmp_path: Path,
) -> None:
    """Code review 11 (inherited from main; fixed by owner decision 2026-12-11): an
    existing state.yaml whose entries cannot be read is rewritten as a readable index
    even when no entries are due, instead of being compared as empty and kept."""
    harness = tmp_path / ".harness"
    harness.mkdir()
    state = harness / "state.yaml"
    changes.refresh(tmp_path)  # the one-time switch is behind us
    state.write_text("changes: [not a mapping\n", encoding="utf-8")
    changes.refresh(tmp_path)
    assert read_state_yaml(state)["changes"] == {}


def test_refresh_serializes_multiple_calls(tmp_path: Path):
    """Multiple consecutive refresh calls must produce a stable result.

    No real concurrency test here (covered through the shared lock module); this
    verifies the lock acquire/release cycle works repeatedly in one process.
    """
    harness = tmp_path / ".harness"
    harness.mkdir()
    for t in ("intent_declared", "plan_ready", "plan_approved"):
        changes.emit(tmp_path, _make_event("c1", t))
    changes.refresh(tmp_path)
    changes.refresh(tmp_path)  # second call same result
    changes.refresh(tmp_path)  # third too
    data = read_state_yaml(harness / "state.yaml")
    assert data["changes"]["c1"]["current_state"] == "PLAN_APPROVED"


# --- plan C1.2: per-Change summaries, the small state.yaml, listing commands ---

import builtins  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402

import pytest  # noqa: E402
from click.testing import CliRunner  # noqa: E402

from keepsail.cli import main  # noqa: E402

state_path = _layout.state_index
summary_path = _layout.change_summary
change_events_path = _layout.change_log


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


def _work_on_x(root: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[set[str], int]:
    opened, stop = _track_opens(root, monkeypatch)
    try:
        changes.emit(root, _make_event("x", "plan_ready"))
        changes.refresh(root, "x")
        result = CliRunner().invoke(main, ["--workspace", str(root), "status", "x"])
    finally:
        stop()  # type: ignore[operator]
    assert result.exit_code == 0, result.output
    return opened, state_path(root).stat().st_size


def test_emit_and_status_of_one_change_do_not_grow_with_terminal_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Plan C1.2: with 0 or 50 terminal Changes, emit + refresh + `status x` open
    the same files (x's log and summary, state.yaml) and state.yaml has the same size."""
    _workspace(tmp_path / "zero", 0)
    _workspace(tmp_path / "fifty", 50)
    zero, zero_size = _work_on_x(tmp_path / "zero", monkeypatch)
    fifty, fifty_size = _work_on_x(tmp_path / "fifty", monkeypatch)
    assert zero_size == fifty_size
    assert zero == fifty
    assert {
        ".harness/changes/x/events.jsonl",
        ".harness/changes/x/summary.json",
        ".harness/state.yaml",
    } <= fifty
    assert not any("old-" in path for path in fifty)
    data = read_state_yaml(state_path(tmp_path / "fifty"))
    assert set(data) == {"last_reduced_event_id", "last_reduced_at", "changes"}
    assert set(data["changes"]) == {"x"}  # terminal Changes are not in state.yaml
    summary = json.loads(summary_path(tmp_path / "fifty", "old-0").read_text(encoding="utf-8"))
    assert summary["state"]["current_state"] == "ABANDONED"
    assert summary["log_size"] == change_events_path(tmp_path / "fifty", "old-0").stat().st_size


def _logs_opened(opened: set[str]) -> set[str]:
    return {path.split("/")[2] for path in opened if path.endswith("/events.jsonl")}


def _listing(root: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[set[str], list[str]]:
    opened, stop = _track_opens(root, monkeypatch)
    outputs = []
    try:
        for argv in (
            ["change", "list"],
            ["status"],
            ["--json", "status"],
            ["status", "--all"],
            ["--json", "report"],
        ):
            result = CliRunner().invoke(main, ["--workspace", str(root), *argv])
            assert result.exit_code == 0, (argv, result.output)
            outputs.append(result.output)
    finally:
        stop()  # type: ignore[operator]
    return _logs_opened(opened), outputs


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
    assert read_state_yaml(state_path(tmp_path))["changes"]["x"]["current_state"] == (
        "AWAITING_PLAN_REVIEW"
    )
    again, after = _listing(tmp_path, monkeypatch)
    assert again == set()
    assert after[0] != before[0]  # `change list` shows x's new state


def test_state_rebuild_rebuilds_every_summary_and_state_yaml(tmp_path: Path) -> None:
    _workspace(tmp_path, 2)
    for cid in ("old-0", "old-1", "x"):
        summary_path(tmp_path, cid).unlink()
    state_path(tmp_path).unlink()
    result = CliRunner().invoke(main, ["--workspace", str(tmp_path), "state", "rebuild"])
    assert result.exit_code == 0, result.output
    assert all(summary_path(tmp_path, cid).is_file() for cid in ("old-0", "old-1", "x"))
    assert set(read_state_yaml(state_path(tmp_path))["changes"]) == {"x"}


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
