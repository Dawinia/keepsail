"""Commands that were not told which Change they are about ask one question, and give
its three answers (#179): the Change, "none", and "it cannot be established"."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner, Result

from keepsail.cli import main
from keepsail.store import _layout, changes
from tests.change_logs import append_raw, seed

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
