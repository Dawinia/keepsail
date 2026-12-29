"""E2E: the pre-tool-use gate blocks/allows Edit via the Claude Code path.

This is the payoff test for Phase 5. It drives the **production** entry points
(subprocesses the installed ``keepsail`` / ``keepsail-hook`` binaries
— they must be on PATH) end-to-end:

  1. ``keepsail init``                  → scaffolds a real ``.harness/``
  2. ``keepsail adapter install claude-code``
                                             → registers the PreToolUse gate hook
                                                in ``.claude/settings.local.json``
  3. the **exact command string** registered in ``.claude/settings.local.json`` is
     invoked with a Claude-Code-shaped JSON payload on stdin, and we assert it
     BLOCKS (exit 2) in a blocking state (``INTENT_DECLARED``) and ALLOWS
     (exit 0) once the state advances (``PLAN_APPROVED``).

Why exit 2 (not a JSON ``deny`` decision): Claude Code treats a PreToolUse
hook's exit 2 as a hard block (stderr is fed back to the model) and exit 1 as a
*non-blocking* error (the tool would still proceed). The ``--agent claude-code``
shim therefore exits 2 on block. The gate decides in-process (design 2026-07-03),
so no host is needed for a deterministic BLOCK.

MANUAL SCOPE NOTE (plan Step 2): that exit-2 *actually* halts an ``Edit`` inside
a live Claude Code session is verified MANUALLY by a human in a real CC session
(it needs a live agent + a specific CC version) and is intentionally OUT OF
SCOPE for this automated test. This test proves the binary contract — that the
registered command emits exit 2 then exit 0 across the state flip — which is the
mechanism CC's exit-2-blocks behaviour relies on (we use exit 2, not JSON-deny,
precisely because of the upstream Edit-deny caveat above).
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from keepsail.store import _layout, changes, history
from tests.change_logs import append_raw, event_line, seed
from tests.conftest import fake_claude_cli_env
from tests.e2e.conftest import _wait_for_returncode

# Claude-Code-shaped PreToolUse payload for an Edit on a source file. The shim
# reads `tool_name` + `tool_input.file_path` from stdin (Claude Code delivers
# PreToolUse input as JSON on stdin, not argv).
_PAYLOAD = json.dumps(
    {
        "hook_event_name": "PreToolUse",
        "tool_name": "Edit",
        "tool_input": {"file_path": "src/foo.py"},
    }
)


def _registered_argv(ws: Path) -> list[str]:
    """Extract the keepsail PreToolUse hook's exec-form argv from settings.local.json.

    Claude Code spawns an exec-form handler (`command` + `args`) directly, with no
    shell. Running EXACTLY that argument vector proves the adapter wrote a runnable
    hook and that we invoke precisely what Claude Code would.
    """
    data = json.loads((ws / ".claude" / "settings.local.json").read_text(encoding="utf-8"))
    for entry in data["hooks"]["PreToolUse"]:
        for hook in entry["hooks"]:
            if hook.get("args", [])[:2] == ["--agent", "claude-code"]:
                return [hook["command"], *hook["args"]]
    raise AssertionError("keepsail PreToolUse hook not registered in settings.local.json")


def test_pre_tool_use_blocks_then_allows(tmp_path: Path) -> None:
    ws = tmp_path

    # 1. Real keepsail workspace (creates .harness/ + skeleton files).
    subprocess.run(
        ["keepsail", "--workspace", str(ws), "init"],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert (ws / ".harness").is_dir(), "init did not create .harness/"

    # 2. Install the claude-code adapter (registers the hook in settings.local.json).
    #    The real host preflight runs against a fake `claude` at the minimum version.
    subprocess.run(
        ["keepsail", "--workspace", str(ws), "adapter", "install", "claude-code"],
        check=True,
        capture_output=True,
        text=True,
        env=fake_claude_cli_env(tmp_path / "fake-claude-bin"),
        encoding="utf-8",
    )
    argv = _registered_argv(ws)

    def run_hook() -> subprocess.CompletedProcess[str]:
        # Spawn the EXACT registered argv (no shell, as Claude Code does) with the
        # Claude-Code JSON payload on stdin, from inside the workspace so the hook
        # walks up to .harness/.
        return subprocess.run(
            argv,
            input=_PAYLOAD,
            text=True,
            capture_output=True,
            cwd=ws,
            encoding="utf-8",
        )

    # Blocking state → exit 2 (Claude Code BLOCK) — decided in-process, no host.
    changes.ensure_switched(ws)
    seed(ws, "c1", "INTENT_DECLARED")
    assert _wait_for_returncode(run_hook, 2) == 2, "expected BLOCK (exit 2) in INTENT_DECLARED"

    # Advance to an allowing state → exit 0 (ALLOW).
    append_raw(ws, "c1", event_line("c1", "plan_ready") + event_line("c1", "plan_approved"))
    assert _wait_for_returncode(run_hook, 0) == 0, "expected ALLOW (exit 0) in PLAN_APPROVED"


def _break_nothing(ws: Path) -> None:
    pass


def _unknown_field(ws: Path) -> None:
    path = _layout.change_summary(ws, "c1")
    summary = json.loads(path.read_text(encoding="utf-8"))
    summary["state"]["unknown_field"] = 1
    path.write_text(json.dumps(summary), encoding="utf-8")


def _no_summary(ws: Path) -> None:
    _layout.change_summary(ws, "c1").unlink()


def _broken_summary(ws: Path) -> None:
    _layout.change_summary(ws, "c1").write_text('{"version": "change-summ', encoding="utf-8")


def _no_list(ws: Path) -> None:
    _layout.finished_changes(ws).unlink()


def _broken_list(ws: Path) -> None:
    _layout.finished_changes(ws).write_text("[]", encoding="utf-8")


def _former_state_yaml(ws: Path) -> None:
    """The file older releases decided on, as issue #179 found it."""
    (ws / ".harness" / "state.yaml").write_text(
        "changes:\n  c1:\n    change_id: c1\n    current_state: PLAN_REJECTED\n"
        "    unknown_field: 1\n", encoding="utf-8")


@pytest.mark.parametrize("fault", [
    _break_nothing, _unknown_field, _no_summary, _broken_summary, _no_list, _broken_list,
    _former_state_yaml])
def test_a_broken_cache_does_not_open_the_gate(tmp_path: Path, fault: object) -> None:
    """Issue #179: a Change in PLAN_REJECTED keeps blocking source edits, and keeps
    allowing its own plan document, whatever happens to what is derived from its log."""
    seed(tmp_path, "c1", "PLAN_REJECTED", plan_artifacts=["docs/plans/c.md"])
    seed(tmp_path, "done", "ARCHIVED", at="2026-07-03T00:00:00Z")
    history.load_summaries(tmp_path)
    (tmp_path / "docs" / "plans").mkdir(parents=True)
    (tmp_path / "docs" / "plans" / "c.md").write_text("plan\n", encoding="utf-8")
    fault(tmp_path)  # type: ignore[operator]

    def hook(file: str) -> subprocess.CompletedProcess[str]:
        payload = {"tool_name": "Edit", "tool_input": {"file_path": str(tmp_path / file)}}
        return subprocess.run(["keepsail-hook", "--agent", "claude-code"], cwd=tmp_path,
                              input=json.dumps(payload), text=True, capture_output=True,
                              encoding="utf-8")

    source = hook("src/foo.py")
    assert source.returncode == 2
    assert "PLAN_REJECTED" in source.stderr
    assert hook("docs/plans/c.md").returncode == 0
