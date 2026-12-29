"""Integration tests for the `keepsail-hook` binary — in-process decision
(design 2026-07-03). Drives the installed console-script as a real subprocess;
asserts exit codes and the F8 suggestion in the block message. No daemon.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from keepsail.gates.decisions import SUGGESTIONS
from tests.change_logs import seed as _init


def _run(root: Path, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["keepsail-hook", *args], cwd=str(root), input=stdin,
        capture_output=True, text=True,
        encoding="utf-8",
    )


def test_positional_block_carries_suggestion(tmp_path: Path) -> None:
    _init(tmp_path, "c1", "INTENT_DECLARED")
    res = _run(tmp_path, "Edit", "f.py")
    assert res.returncode == 1
    assert "BLOCK (INTENT_DECLARED" in res.stderr
    assert SUGGESTIONS["INTENT_DECLARED"] in res.stderr


def test_positional_allow(tmp_path: Path) -> None:
    _init(tmp_path, "c1", "IMPLEMENTATION_IN_PROGRESS")
    assert _run(tmp_path, "Edit", "f.py").returncode == 0


def test_no_harness_allows(tmp_path: Path) -> None:
    assert _run(tmp_path, "Edit", "f.py").returncode == 0


def test_claude_code_shim_blocks_exit_2(tmp_path: Path) -> None:
    _init(tmp_path, "c1", "READY_TO_MERGE")
    payload = json.dumps({"tool_name": "Edit", "tool_input": {"file_path": "f.py"}})
    res = _run(tmp_path, "--agent", "claude-code", stdin=payload)
    assert res.returncode == 2
    assert "Open/merge the PR" in res.stderr


def test_codex_shim_deny_json(tmp_path: Path) -> None:
    _init(tmp_path, "c1", "AWAITING_CODE_REVIEW")
    payload = json.dumps({"tool_name": "Shell", "tool_input": {"command": "echo hi"}})
    res = _run(tmp_path, "--agent", "codex", stdin=payload)
    assert res.returncode == 0
    out = json.loads(res.stdout)
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "review" in out["hookSpecificOutput"]["permissionDecisionReason"].lower()


def test_kill_switch_allows(tmp_path: Path) -> None:
    _init(tmp_path, "c1", "INTENT_DECLARED")
    (tmp_path / ".harness" / "gate-disabled").touch()
    assert _run(tmp_path, "Edit", "f.py").returncode == 0


def test_block_records_a_gate_block_line(tmp_path: Path) -> None:
    """Stage 2: a real BLOCK writes one telemetry record with the tool + file +
    lifecycle state that triggered it."""
    from keepsail.store.gate_blocks import read_blocks

    _init(tmp_path, "c1", "INTENT_DECLARED")
    payload = json.dumps({"tool_name": "Write", "tool_input": {"file_path": "src/x.py"}})
    res = _run(tmp_path, "--agent", "claude-code", stdin=payload)
    assert res.returncode == 2  # blocked
    recs = read_blocks(tmp_path)
    assert len(recs) == 1
    r = recs[0]
    assert (r.change_id, r.state, r.tool, r.file) == (
        "c1", "INTENT_DECLARED", "Write", "src/x.py",
    )


def test_allow_records_nothing(tmp_path: Path) -> None:
    """An ALLOW (edit-permitted state) writes no telemetry — only BLOCKs count."""
    from keepsail.store._layout import gate_blocks

    _init(tmp_path, "c1", "IMPLEMENTATION_IN_PROGRESS")
    assert _run(tmp_path, "Edit", "f.py").returncode == 0
    assert not gate_blocks(tmp_path).exists()


def test_block_still_blocks_when_recording_fails(tmp_path: Path, monkeypatch) -> None:
    """HEADLINE SAFETY PROPERTY: a failing telemetry write must NOT flip a real
    BLOCK into a fail-open ALLOW (an uncaught hook exception is exit 1 =
    non-blocking for the Claude shim). Recording raises → verdict stays 'block',
    no exception escapes `_decide`."""
    from keepsail.daemon import hook_entry

    _init(tmp_path, "c1", "INTENT_DECLARED")
    monkeypatch.chdir(tmp_path)

    def boom(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr("keepsail.store.gate_blocks.record_block", boom)
    assert hook_entry._decide("Write", "src/x.py").decision == "block"


def test_decide_allows_recorded_plan_artifact_in_rejected(tmp_path: Path, monkeypatch) -> None:
    """HG-PLAN-AUTHORING: in PLAN_REJECTED, an edit to the change's recorded plan
    artifact is ALLOWED (reject-loop revision needs no shell bypass); a source edit
    is still BLOCKED."""
    from keepsail.daemon import hook_entry

    _init(tmp_path, "c1", "PLAN_REJECTED", plan_artifacts=["docs/plans/c.md"])
    (tmp_path / "docs/plans").mkdir(parents=True)
    (tmp_path / "docs/plans/c.md").write_text("---\nchange: c1\n---\n", encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src/x.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert hook_entry._decide("Write", str(tmp_path / "docs/plans/c.md")).decision == "allow"
    assert hook_entry._decide("Write", str(tmp_path / "src/x.py")).decision == "block"


def test_malformed_recorded_artifacts_do_not_open_the_gate(tmp_path: Path, monkeypatch) -> None:
    """A summary whose plan_artifacts is not a list is not used: the log says which
    artifacts were recorded."""
    from keepsail.daemon import hook_entry
    from keepsail.store import _layout, history

    _init(tmp_path, "c1", "PLAN_REJECTED", plan_artifacts=["docs/plans/c.md"])
    history.load_summaries(tmp_path)
    path = _layout.change_summary(tmp_path, "c1")
    summary = json.loads(path.read_text(encoding="utf-8"))
    summary["state"]["plan_artifacts"] = "src/x.py"
    path.write_text(json.dumps(summary), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert hook_entry._decide("Write", str(tmp_path / "docs/plans/c.md")).decision == "allow"
    assert hook_entry._decide("Write", str(tmp_path / "src/x.py")).decision == "block"
