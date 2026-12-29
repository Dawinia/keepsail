"""Unit tests for `keepsail gate check` (Phase 5 Task 5.2).

`gate check pre-tool-use` is the manual/CI/debug entry to the pre-tool-use gate
decision. It decides **in-process**, through the same function as the
`keepsail-hook` binary. These tests seed real Change logs and invoke `gate check`
via CliRunner.

Coverage:
  1. allow: PLAN_APPROVED → exit 0, human output contains "allow:"
  2. block: INTENT_DECLARED → exit 2, output mentions the state/reason
  3. --json: frozen `data` schema {gate_name, decision, change_id, current_state,
     reason, suggested_action, notice} with correct values
  4. --quiet: allow case → no stdout, still exit 0
  5. cold-path (pre-commit) → exit 1 (EXIT_GENERIC), NOT a click usage error
  6. no harness (.harness/ absent) → EXIT_NO_CONFIG (3)
  7. change_id resolution: no unfinished Change → ALLOW exit 0; one that cannot be
     read → BLOCK exit 2, naming it
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from keepsail.cli import main
from keepsail.exit_codes import (
    EXIT_GENERIC,
    EXIT_NO_CONFIG,
    EXIT_OK,
    EXIT_VALIDATION,
)
from keepsail.store import history
from tests.change_logs import seed


@pytest.fixture(autouse=True)
def _no_named_change(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KEEPSAIL_CHANGE_ID", raising=False)


def test_gate_check_allow(tmp_path: Path) -> None:
    seed(tmp_path, "c1", "PLAN_APPROVED")
    r = CliRunner().invoke(
        main,
        ["--workspace", str(tmp_path), "gate", "check", "pre-tool-use",
         "--tool", "Edit", "--file", "a.py"],
    )
    assert r.exit_code == EXIT_OK
    assert "allow:" in r.output


def test_gate_check_block_exit_2(tmp_path: Path) -> None:
    seed(tmp_path, "c1", "INTENT_DECLARED")
    r = CliRunner().invoke(
        main,
        ["--workspace", str(tmp_path), "gate", "check", "pre-tool-use",
         "--tool", "Edit", "--file", "a.py"],
    )
    assert r.exit_code == EXIT_VALIDATION
    assert "INTENT_DECLARED" in r.output


def test_gate_check_json_block_schema(tmp_path: Path) -> None:
    seed(tmp_path, "c1", "INTENT_DECLARED")
    r = CliRunner().invoke(
        main,
        ["--workspace", str(tmp_path), "--json", "gate", "check", "pre-tool-use",
         "--tool", "Edit", "--file", "a.py"],
    )
    assert r.exit_code == EXIT_VALIDATION
    payload = json.loads(r.output)
    assert payload["command"] == "gate check"
    assert payload["status"] == "fail"
    assert payload["exit_code"] == EXIT_VALIDATION
    data = payload["data"]
    assert set(data) == {
        "gate_name",
        "decision",
        "change_id",
        "current_state",
        "reason",
        "suggested_action",
        "notice",
    }
    assert data["change_id"] == "c1"
    assert data["gate_name"] == "pre-tool-use"
    assert data["decision"] == "block"
    assert data["current_state"] == "INTENT_DECLARED"
    assert data["reason"]
    assert data["suggested_action"] is not None


def test_gate_check_json_allow_schema(tmp_path: Path) -> None:
    seed(tmp_path, "c1", "PLAN_APPROVED")
    r = CliRunner().invoke(
        main,
        ["--workspace", str(tmp_path), "--json", "gate", "check", "pre-tool-use"],
    )
    assert r.exit_code == EXIT_OK
    payload = json.loads(r.output)
    assert payload["status"] == "pass"
    data = payload["data"]
    assert set(data) == {
        "gate_name",
        "decision",
        "change_id",
        "current_state",
        "reason",
        "suggested_action",
        "notice",
    }
    assert data["change_id"] == "c1"
    assert data["decision"] == "allow"
    assert data["current_state"] == "PLAN_APPROVED"


def test_gate_check_quiet_suppresses_human_output(tmp_path: Path) -> None:
    seed(tmp_path, "c1", "PLAN_APPROVED")
    r = CliRunner().invoke(
        main,
        ["--workspace", str(tmp_path), "--quiet", "gate", "check", "pre-tool-use"],
    )
    assert r.exit_code == EXIT_OK
    assert r.output == ""


def test_gate_check_cold_path_not_implemented(tmp_path: Path) -> None:
    (tmp_path / ".harness").mkdir()
    r = CliRunner().invoke(
        main, ["--workspace", str(tmp_path), "gate", "check", "pre-commit"]
    )
    assert r.exit_code == EXIT_GENERIC  # NOT a click usage error (exit 2 from Choice)
    combined = r.output + (r.stderr or "")
    assert "not yet implemented" in combined


def test_gate_check_when_no_harness(tmp_path: Path) -> None:
    # Mirrors test_gate.py::test_list_when_no_harness — no `.harness/` → EXIT_NO_CONFIG.
    r = CliRunner().invoke(
        main, ["--workspace", str(tmp_path), "gate", "check", "pre-tool-use"]
    )
    assert r.exit_code == EXIT_NO_CONFIG
    combined = r.output + (r.stderr or "")
    assert "No .harness/" in combined


def test_gate_check_no_active_change_allows(tmp_path: Path) -> None:
    # Only a finished Change → "no active change" → ALLOW.
    seed(tmp_path, "c1", "ARCHIVED")
    r = CliRunner().invoke(
        main, ["--workspace", str(tmp_path), "gate", "check", "pre-tool-use"]
    )
    assert r.exit_code == EXIT_OK
    assert "allow:" in r.output


def test_gate_check_workspace_without_changes_allows(tmp_path: Path) -> None:
    (tmp_path / ".harness").mkdir()
    r = CliRunner().invoke(
        main, ["--workspace", str(tmp_path), "gate", "check", "pre-tool-use"]
    )
    assert r.exit_code == EXIT_OK
    assert "allow:" in r.output


def test_gate_check_blocks_when_the_change_cannot_be_read(tmp_path: Path) -> None:
    """Like the hook: not "no active change", but a block naming the Change."""
    log = seed(tmp_path, "c1", "IMPLEMENTATION_IN_PROGRESS")
    history.load_summaries(tmp_path)
    log.unlink()
    argv = ["gate", "check", "pre-tool-use", "--tool", "Edit", "--file", "a.py"]
    r = CliRunner().invoke(main, ["--workspace", str(tmp_path), *argv])
    assert r.exit_code == EXIT_VALIDATION
    assert "block:" in r.output and "'c1'" in r.output and "Restore the log" in r.output
    r = CliRunner().invoke(main, ["--workspace", str(tmp_path), "--json", *argv])
    data = json.loads(r.output)["data"]
    assert (data["decision"], data["change_id"], data["current_state"]) == ("block", "c1", None)


def test_gate_check_change_id_names_the_change(tmp_path: Path,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    """A Change on the command line wins over the environment, and a finished or
    unknown one counts as not named."""
    seed(tmp_path, "working", "IMPLEMENTATION_IN_PROGRESS", at="2026-07-02T00:00:00Z")
    seed(tmp_path, "frozen", "READY_TO_MERGE", at="2026-07-01T00:00:00Z")
    seed(tmp_path, "done", "ARCHIVED", at="2026-07-03T00:00:00Z")
    monkeypatch.setenv("KEEPSAIL_CHANGE_ID", "working")

    def decided_on(*named: str) -> str:
        r = CliRunner().invoke(main, ["--workspace", str(tmp_path), "--json", "gate", "check",
                                      "pre-tool-use", "--file", "a.py", *named])
        return str(json.loads(r.output)["data"]["change_id"])

    assert decided_on() == "working"
    assert decided_on("--change-id", "frozen") == "frozen"
    assert decided_on("--change-id", "done") == "working"
    assert decided_on("--change-id", "nope") == "working"


def test_gate_check_allows_recorded_plan_artifact(tmp_path: Path) -> None:
    """HG-PLAN-AUTHORING: gate_check wires resolved_path, so PLAN_REJECTED + a
    recorded marked-.md artifact ALLOWs; a source file BLOCKs."""
    seed(tmp_path, "c1", "PLAN_REJECTED", plan_artifacts=["docs/plans/c.md"])
    allow = CliRunner().invoke(
        main,
        ["--workspace", str(tmp_path), "gate", "check", "pre-tool-use",
         "--tool", "Edit", "--file", "docs/plans/c.md"],
    )
    block = CliRunner().invoke(
        main,
        ["--workspace", str(tmp_path), "gate", "check", "pre-tool-use",
         "--tool", "Edit", "--file", "src/x.py"],
    )
    assert allow.exit_code == EXIT_OK and "allow:" in allow.output
    assert block.exit_code != EXIT_OK and "block:" in block.output
