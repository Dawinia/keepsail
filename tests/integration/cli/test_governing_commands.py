"""Commands that were not told which Change they are about ask one question, and give
its three answers (#179): the Change, "none", and "it cannot be established"."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from click.testing import CliRunner, Result

from keepsail.cli import main
from keepsail.store import _layout, changes, history
from tests.change_logs import append_raw, event_line, seed

NEW_RECORD = ("knowledge", "new", "some-record", "--text", "text", "--authority", "guidance",
              "--global", "--source", "test")


def _run(root: Path, *argv: str) -> Result:
    return CliRunner().invoke(main, ["--workspace", str(root), *argv])


@pytest.fixture(autouse=True)
def _nothing_named(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KEEPSAIL_CHANGE_ID", raising=False)


@pytest.fixture
def unreadable(tmp_path: Path) -> Path:
    """One Change is fine; another's log holds lines that give no state."""
    seed(tmp_path, "fine", "IMPLEMENTATION_IN_PROGRESS")
    changes.ensure_switched(tmp_path)
    append_raw(tmp_path, "broken", "garbage\n")
    return tmp_path


@pytest.mark.parametrize("argv", [("done",), ("verify",), NEW_RECORD],
                         ids=["done", "verify", "knowledge new"])
def test_acting_commands_refuse_and_say_why(unreadable: Path, argv: tuple[str, ...]) -> None:
    before = {p: p.read_bytes() for p in unreadable.rglob("events.jsonl")}
    result = _run(unreadable, *argv)
    assert result.exit_code == 2, result.output
    assert "cannot be established" in result.stderr and "'broken'" in result.stderr
    assert "no active change" not in result.stderr
    assert "Traceback" not in result.output
    assert not (unreadable / "docs" / "knowledge" / "some-record.md").exists()
    assert {p: p.read_bytes() for p in unreadable.rglob("events.jsonl")} == before


def test_status_explains(unreadable: Path) -> None:
    result = _run(unreadable, "status")
    assert result.exit_code == 2
    assert "cannot be established" in result.stdout and "'broken'" in result.stdout
    assert "does not mean there is none" in result.stdout
    envelope = json.loads(_run(unreadable, "--json", "status").stdout)
    assert envelope["status"] == "fail"
    assert envelope["errors"][0]["code"] == "not_established"


def test_a_first_event_cut_off_before_its_line_ended_is_unknown_everywhere(
        tmp_path: Path) -> None:
    changes.ensure_switched(tmp_path)
    append_raw(tmp_path, "c1", event_line("c1", "intent_declared").rstrip("\n"))
    assert _run(tmp_path, "status").exit_code == 0
    assert "c1" not in _run(tmp_path, "change", "list").stdout
    named = _run(tmp_path, "status", "c1")
    assert named.exit_code == 2 and "unknown change slug" in named.stderr


def test_session_start_explains(unreadable: Path) -> None:
    result = _run(unreadable, "change", "resume")
    assert result.exit_code == 0
    assert "active Change is unknown" in result.stdout and "'broken'" in result.stdout


def test_a_command_told_its_change_does_not_ask(unreadable: Path) -> None:
    assert _run(unreadable, "status", "fine").exit_code == 0
    assert _run(unreadable, *NEW_RECORD, "--change", "fine").exit_code == 0


def test_the_environment_names_the_change_for_every_command(
        unreadable: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Also when another Change's log cannot even be opened by a listing."""
    _layout.change_log(unreadable, "broken").unlink()
    _layout.change_log(unreadable, "broken").mkdir()
    monkeypatch.setenv("KEEPSAIL_CHANGE_ID", "fine")
    status = _run(unreadable, "status")
    assert status.exit_code == 0, status.output
    assert status.stdout.startswith("fine: IMPLEMENTATION_IN_PROGRESS")
    resumed = _run(unreadable, "change", "resume")
    assert resumed.exit_code == 0 and "fine" in resumed.stdout
    created = _run(unreadable, "--json", *NEW_RECORD)
    assert json.loads(created.stdout)["data"]["change"] == "fine", created.output


def test_status_survives_another_change_whose_log_a_listing_cannot_read(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seed(tmp_path, "fine", "IMPLEMENTATION_IN_PROGRESS")
    other = seed(tmp_path, "other", "PLAN_REJECTED")
    changes.ensure_switched(tmp_path)
    real = Path.read_bytes

    def denied(self: Path) -> bytes:
        if self == other:
            raise PermissionError("access denied")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", denied)
    monkeypatch.setenv("KEEPSAIL_CHANGE_ID", "fine")
    result = _run(tmp_path, "status")
    assert result.exit_code == 0, result.output
    assert result.stdout.startswith("fine: IMPLEMENTATION_IN_PROGRESS")


def _log_content_unreadable(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The Change can be chosen (its summary is current), then its log cannot be read."""
    log = seed(root, "c1", "IMPLEMENTATION_IN_PROGRESS")
    history.load_summaries(root)
    real = Path.read_bytes

    def denied(self: Path) -> bytes:
        if self == log:
            raise PermissionError("access denied")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", denied)


def _switch_undecidable(root: Path, _monkeypatch: pytest.MonkeyPatch) -> None:
    (root / ".harness" / "changes" / ".switch.lock").mkdir(parents=True)


def _switch_record_unreadable(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (root / ".harness").mkdir()
    real = os.stat

    def denied(path: object, *args: object, **kwargs: object) -> object:
        if str(path).endswith(".switch.json"):
            raise PermissionError("access denied")
        return real(path, *args, **kwargs)  # type: ignore[call-overload]

    monkeypatch.setattr(os, "stat", denied)


def _completion_cut_off_meanwhile(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Another process completes the chosen Change and dies before the line's end."""
    from keepsail.core.completion_transaction import encode_completion
    from tests.unit.core.test_completion_transaction import pair

    seed(root, "c1", "IMPLEMENTATION_IN_PROGRESS")
    real = changes.governing_change

    def racing(where: Path) -> object:
        found = real(where)
        append_raw(root, "c1", encode_completion(pair()).decode("utf-8").rstrip("\n"))
        return found

    monkeypatch.setattr(changes, "governing_change", racing)


def _cut_off_inside_a_character(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seed(root, "c1", "IMPLEMENTATION_IN_PROGRESS")
    real = changes.governing_change

    def racing(where: Path) -> object:
        found = real(where)
        with _layout.change_log(root, "c1").open("ab") as log:
            log.write('{"schema_version": "completion-transaction/v1", "x": "中'.encode()[:-1])
        return found

    monkeypatch.setattr(changes, "governing_change", racing)


@pytest.mark.parametrize("fault", [_log_content_unreadable, _switch_undecidable,
                                   _switch_record_unreadable, _completion_cut_off_meanwhile,
                                   _cut_off_inside_a_character])
@pytest.mark.parametrize("argv", [("done",), ("verify",), ("status",), ("change", "resume")],
                         ids=["done", "verify", "status", "change resume"])
def test_files_that_fail_around_the_question_are_explained_too(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, argv: tuple[str, ...],
        fault: object) -> None:
    fault(tmp_path, monkeypatch)  # type: ignore[operator]
    result = _run(tmp_path, *argv)
    if argv == ("status",) and result.exit_code == 0:
        # What failed came after the answer, which held when it was given.
        assert result.stdout.startswith("c1: IMPLEMENTATION_IN_PROGRESS"), result.output
        return
    said = result.stdout if argv[-1] == "resume" else result.stderr
    assert result.exit_code == (0 if argv[-1] == "resume" else 2), result.output
    assert ("cannot be read" in said or "cannot be decided" in said
            or "not a complete single line" in said or "not valid UTF-8" in said)
    assert result.exception is None or isinstance(result.exception, SystemExit)


def test_status_of_a_named_change_leaves_the_others_alone(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("fine", "other"):
        seed(tmp_path, name, "IMPLEMENTATION_IN_PROGRESS")
    history.load_summaries(tmp_path)
    summary = _layout.change_summary(tmp_path, "other")
    summary.unlink()
    monkeypatch.setenv("KEEPSAIL_CHANGE_ID", "fine")
    assert _run(tmp_path, "status").exit_code == 0
    assert not summary.exists()
    monkeypatch.delenv("KEEPSAIL_CHANGE_ID")
    assert _run(tmp_path, "status").exit_code == 0  # about the workspace: completed
    assert summary.exists()


@pytest.mark.parametrize("argv", [("status",), ("status", "c1"), ("change", "list"),
                                  ("change", "resume")])
def test_caches_that_cannot_be_written_fail_no_question(
        tmp_path: Path, argv: tuple[str, ...]) -> None:
    seed(tmp_path, "c1", "IMPLEMENTATION_IN_PROGRESS")
    changes.ensure_switched(tmp_path)
    _layout.change_summary(tmp_path, "c1").mkdir()
    _layout.finished_changes(tmp_path).mkdir()
    result = _run(tmp_path, *argv)
    assert result.exit_code == 0, result.output
    assert "c1" in result.stdout and "IMPLEMENTATION_IN_PROGRESS" in result.stdout


def test_status_answers_when_the_state_lock_cannot_be_taken(tmp_path: Path) -> None:
    seed(tmp_path, "c1", "IMPLEMENTATION_IN_PROGRESS")
    changes.ensure_switched(tmp_path)
    _layout.state_lock(tmp_path).mkdir()
    result = _run(tmp_path, "status")
    assert result.exit_code == 0 and result.stdout.startswith("c1: "), result.output


def test_status_says_none_when_the_state_lock_cannot_be_taken(tmp_path: Path) -> None:
    seed(tmp_path, "c1", "ARCHIVED")
    changes.ensure_switched(tmp_path)
    expected = _run(tmp_path, "status")
    _layout.state_lock(tmp_path).unlink(missing_ok=True)
    _layout.state_lock(tmp_path).mkdir()
    result = _run(tmp_path, "status")
    assert (result.exit_code, result.stdout) == (0, expected.stdout), result.output


def test_a_patch_file_that_is_not_text_is_refused(tmp_path: Path) -> None:
    seed(tmp_path, "c1", "IMPLEMENTATION_IN_PROGRESS")
    patch = tmp_path / "patch.txt"
    patch.write_bytes(b"\xff\xfe")
    result = _run(tmp_path, "gate", "check", "pre-tool-use", "--agent", "codex",
                  "--patch-file", str(patch))
    assert result.exit_code == 2 and "--patch-file cannot be read" in result.stderr


@pytest.mark.parametrize("argv", [("done",), ("verify",)])
def test_none_is_still_said_as_none(tmp_path: Path, argv: tuple[str, ...]) -> None:
    seed(tmp_path, "over", "ARCHIVED")
    result = _run(tmp_path, *argv)
    assert result.exit_code == 2
    assert "no active change found" in result.stderr


def test_a_refused_first_command_changes_no_answer(tmp_path: Path) -> None:
    """`plan ready` on a Change that does not exist is refused and leaves nothing that
    could govern."""
    seed(tmp_path, "c1", "IMPLEMENTATION_IN_PROGRESS")

    def gate() -> dict:
        out = _run(tmp_path, "--json", "gate", "check", "pre-tool-use", "--file", "src/x.py")
        return json.loads(out.stdout)["data"]

    before = gate()
    refused = _run(tmp_path, "plan", "ready", "never-started", "--scope", "[src]")
    assert refused.exit_code != 0
    assert gate() == before
    assert before["change_id"] == "c1" and before["decision"] == "allow"
