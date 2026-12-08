"""Click-less PreToolUse hook entry-point.

Registered in pyproject.toml `[project.scripts]` as `keepsail-hook`.
PreToolUse hook script invokes this binary; the click-less import chain
saves ~10ms of cold-start cost vs invoking `keepsail gate check`
(per sensor-gate-architecture §3.6 #5 / daemon-architecture §3.5).

Three invocation modes share ONE decision core (`_decide`); only input
parsing + the block signalling differ:

  1. Positional (default — generic / shell PreToolUse scripts):
        keepsail-hook <tool> [file]
            argv[0] = tool name (e.g. "Edit", "Write")
            argv[1] = file path (optional; some tools have no file argument)
     Exit codes: 0 = ALLOW, 1 = BLOCK (reason on stderr).

  2. Claude Code shim:
        keepsail-hook --agent claude-code
     Reads a JSON object from STDIN (Claude Code delivers PreToolUse input
     as JSON on stdin, not argv) with keys `tool_name` + `tool_input.file_path`.
     Exit codes: 0 = ALLOW, **2 = BLOCK**. Claude Code treats exit 2 as a
     block (stderr is fed back to the model) and exit 1 as a NON-blocking
     error (the tool would proceed!) — so the shim MUST exit 2, not 1, on
     block, else blocking silently fails open.

  3. Codex shim:
        keepsail-hook --agent codex
     Reads a JSON object from STDIN (Codex delivers PreToolUse input as JSON
     on stdin) with keys `tool_name` + `tool_input.command`. Codex blocks via
     a stdout JSON `hookSpecificOutput.permissionDecision: "deny"` (the
     decision lives in the JSON, NOT the exit code) — so this shim ALWAYS
     exits 0 and prints the deny object on block, nothing on allow. Codex
     gives a `command`, not a `file_path`, so the gate decides on lifecycle
     state with `file=None`.

env KEEPSAIL_CHANGE_ID  optional override (all modes); default derives
                              the active (most recently active non-terminal) change
                              from the `changes` map in .harness/state.yaml.

Legacy modes fail open (Axiom 1: prevent, don't punish — never block on a call
shape we don't understand): empty argv, no .harness/, malformed stdin, corrupt
state, and an unknown --agent ALL ALLOW. The decision is pure and in-process
(design 2026-07-03): one state.yaml snapshot → the pure PreToolUseGate; there is
no daemon on the decision path. The explicit Claude `--context` mode instead
reports unavailable selected edit prerequisites as exit 2; read/diagnostic events
remain nonblocking. Host-skipped hooks or host-enforced timeouts are outside the
process's control and require separate activation/latency evidence.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from keepsail.adapters import AgentAdapter
    from keepsail.core.state import ChangeState
    from keepsail.gates import GateResult

from keepsail.core.active_change import read_active_change_id
from keepsail.core.paths import (
    HarnessNotInitialized,
    canonical_relpath,
    find_harness_root,
)

_HALT_HINT = (
    "Stop and tell the human — run `keepsail status` for the next valid step. "
    "Do NOT bypass the gate yourself."
)


def _format_block(reason: str, suggested: str | None) -> str:
    """Build the BLOCK message: WHY (reason) + the state's what-to-do-next line
    (suggested_action, F8 — previously dropped by the daemon dispatch) + the halt
    hint. `suggested` is None for allowing states / no-active-change."""
    next_step = f" {suggested}" if suggested else ""
    return f"keepsail: BLOCK ({reason}).{next_step} {_HALT_HINT}"


def main() -> None:  # console_script entry
    # One hook invocation is one operation: reuse immutable Git facts within it,
    # exactly as every CLI subcommand does (``cli.__init__``).
    from keepsail.core.git_facts import git_fact_scope

    with git_fact_scope():
        _main()


def _main() -> None:
    argv = sys.argv[1:]
    # Optional `--event <name>` selects the hook event (default: pre-tool-use). Strip it
    # first so the existing `--agent` dispatch is unchanged when it is absent.
    event = "pre-tool-use"
    if "--event" in argv:
        i = argv.index("--event")
        event = argv[i + 1] if i + 1 < len(argv) else event
        argv = argv[:i] + argv[i + 2 :]
    if argv[:1] == ["--agent"]:
        agent = argv[1] if len(argv) > 1 else ""
        if agent == "claude-code":
            if event == "stop":
                from keepsail.adapters.agent.claude_code import ClaudeCodeAdapter
                _run_stop(ClaudeCodeAdapter())
            elif "--context" in argv:
                from keepsail.daemon.context_hook import run_context_hook
                cli_index = argv.index("--cli") + 1 if "--cli" in argv else len(argv)
                cli = argv[cli_index] if cli_index < len(argv) else None
                run_context_hook(event, cli)
            elif event == "pre-tool-use":
                _run_claude_code_shim()
            return
        if agent == "codex":
            if event == "stop":
                from keepsail.adapters.agent.codex import CodexAdapter
                _run_stop(CodexAdapter())
            elif "--context" in argv:
                from keepsail.daemon.codex_context_hook import run_context_hook
                cli_index = argv.index("--cli") + 1 if "--cli" in argv else len(argv)
                cli = argv[cli_index] if cli_index < len(argv) else None
                run_context_hook(event, cli)
            elif event == "pre-tool-use":
                _run_codex_shim()
            return
        # Fail-open: never block on a shim contract we don't understand.
        sys.stderr.write(f"keepsail-hook: unknown --agent {agent!r}\n")
        sys.exit(0)
    _run_positional(argv)


def _run_positional(argv: list[str]) -> None:
    """Generic positional mode: exit 0 = ALLOW, exit 1 = BLOCK."""
    if not argv:
        # No tool name → permissive (Axiom 1: harness must not block tools it
        # doesn't understand).
        sys.exit(0)
    tool = argv[0]
    file = argv[1] if len(argv) > 1 else None

    decision, reason, suggested = _decide(tool, file)
    if decision == "block":
        sys.stderr.write(_format_block(reason, suggested) + "\n")
        sys.exit(1)
    sys.exit(0)


def _run_claude_code_shim() -> None:
    """Claude Code mode: stdin JSON in, exit 0 = ALLOW, exit 2 = BLOCK.

    Claude Code feeds PreToolUse input as a JSON object on stdin and treats
    exit 2 (only) as a block. Malformed / non-object stdin fails open.
    """
    import json

    try:
        data = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        sys.exit(0)  # malformed input → fail-open ALLOW
    if not isinstance(data, dict):
        sys.exit(0)
    tool = data.get("tool_name") or ""
    if not tool:
        sys.exit(0)
    tool_input = data.get("tool_input")
    file = tool_input.get("file_path") if isinstance(tool_input, dict) else None

    decision, reason, suggested = _decide(tool, file)
    if decision == "block":
        sys.stderr.write(_format_block(reason, suggested) + "\n")
        sys.exit(2)  # Claude Code: exit 2 = block + stderr → model
    sys.exit(0)


def _run_codex_shim() -> None:
    """Codex mode: stdin JSON in; deny via stdout JSON `permissionDecision`.

    Codex feeds PreToolUse input as a JSON object on stdin (`tool_name`,
    `tool_input.command`) and treats `hookSpecificOutput.permissionDecision:
    "deny"` printed on stdout as a block (the decision lives in the JSON, not the
    exit code — so we exit 0). Malformed / non-object / missing tool → fail-open
    ALLOW (exit 0, no output). Codex gives a `command`, not a `file_path`, so the
    gate decides on lifecycle state with `file=None`.
    """
    import json

    try:
        data = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        sys.exit(0)
    if not isinstance(data, dict):
        sys.exit(0)
    tool = data.get("tool_name") or ""
    if not tool:
        sys.exit(0)

    decision, reason, suggested = _decide(tool, None)
    if decision == "block":
        json.dump(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": _format_block(reason, suggested),
                }
            },
            sys.stdout,
        )
        sys.exit(0)
    sys.exit(0)


def decide_codex_patch(root: Path, session: str, turn: str, patch: str,
                       change: str | None = None) -> tuple[GateResult, ChangeState | None]:
    """One selected multi-path I/O seam, shared by the Codex hook and gate CLI."""
    return decide_codex_edit(root, session, turn, "apply_patch", {"command": patch}, change)


def decide_codex_edit(root: Path, session: str, turn: str, tool: str,
                      tool_input: dict[str, Any], change: str | None = None
                      ) -> tuple[GateResult, ChangeState | None]:
    """Use each selected tool's actual paths with the same context and lifecycle gate."""
    from keepsail.core.context import (
        codex_patch_paths,
        codex_root_turn,
        context_gate_inputs,
        session_entry,
    )
    from keepsail.core.plan_paths import patterns_for_state
    from keepsail.gates import GateDecision, GateResult, ProposedAction
    from keepsail.gates.decisions import PLAN_PATH_ALLOW_STATES
    from keepsail.gates.pre_tool_use import PreToolUseGate

    try:
        if tool not in {"apply_patch", "Edit", "Write"}:
            raise ValueError("selected edit tool unavailable")
        if (root / ".harness/gate-disabled").exists():
            _record_bypass(root, tool=tool, file=None)
            return GateResult(decision=GateDecision.ALLOW, reason="gate disabled (disclosed)"), None
        entry = session_entry(root, session)
        if entry.get("harness") != "codex" or (change and entry["change_id"] != change):
            raise ValueError("selected Codex Change/session mismatch")
        codex_root_turn(root, entry["entry_id"], {"session_id": session, "turn_id": turn})
        if tool == "apply_patch":
            paths = codex_patch_paths(root, tool_input.get("command"))
        else:
            file = tool_input.get("file_path")
            if not isinstance(file, str) or not file:
                raise ValueError("selected edit file path unavailable")
            path = canonical_relpath(root, file)
            if path is None or path == ".":
                raise ValueError("selected edit path outside workspace or unresolved")
            paths = [path]
        state, readiness = context_gate_inputs(root, entry["change_id"], session, paths)
        patterns = patterns_for_state(root, state, PLAN_PATH_ALLOW_STATES)
        gate = PreToolUseGate(plan_path_patterns=patterns, entry_context=readiness)
        for path in paths:
            result = gate.decide(ProposedAction(kind="edit", file=path, resolved_path=path),
                                 state, [])
            if result.decision is GateDecision.BLOCK:
                return result, state
        return result, state
    except (ValueError, KeyError, TypeError, OSError) as exc:
        return GateResult(
            decision=GateDecision.BLOCK, reason="Codex context unavailable: " + str(exc),
            suggested_action="Retrieve the current explicitly bound task context.",
        ), None


def _run_stop(adapter: AgentAdapter) -> None:
    """Agent-agnostic turn-end (Stop) authoring-check orchestrator. ALWAYS exits 0 (the
    turn's edits stand). The adapter owns the agent-specific Stop protocol: the
    re-entrancy guard (`adapter.stop_should_check`) and the feedback envelope
    (`adapter.format_stop_feedback`). This function contains NO agent field names.
    Fail-open on any error / no harness / kill switch (Axiom 1 — never let the check
    break the agent)."""
    import json

    try:
        data = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        sys.exit(0)
    if not isinstance(data, dict):
        sys.exit(0)
    try:
        root = find_harness_root(Path.cwd())
    except HarnessNotInitialized:
        sys.exit(0)
    if (root / ".harness" / "gate-disabled").exists():
        sys.exit(0)  # kill switch → allow
    try:
        # Inside the try so a buggy adapter guard fails open (allow), not break the agent.
        if not adapter.stop_should_check(data):
            sys.exit(0)  # continuation turn (or adapter opts out) → allow
        from keepsail.core.authoring_check import run_authoring_check

        verdict = run_authoring_check(root)
        out = adapter.format_stop_feedback(verdict)
    except Exception:
        sys.exit(0)  # fail-open: never let the check break the agent
    if out:
        sys.stdout.write(out)
    sys.exit(0)


def _decide(
    tool: str, file: str | None, *, context_session: str | None = None,
    context_change: str | None = None,
) -> tuple[Literal["allow", "block"], str, str | None]:
    """Shared in-process decision core for all invocation modes (design 2026-07-03).

    Resolves the workspace root (ALLOW if no .harness/), short-circuits the kill
    switch (ALLOW + audit), loads ONE state snapshot (the single I/O seam), and
    runs the pure `PreToolUseGate`. Returns `(decision, reason, suggested_action)`;
    callers map the block onto the exit code / envelope their agent expects. No
    daemon, no socket — the failure set is closed and deterministic.
    """
    try:
        root = find_harness_root(Path.cwd())
    except HarnessNotInitialized:
        return "allow", "no .harness in workspace", None

    if (root / ".harness" / "gate-disabled").exists():
        _record_bypass(root, tool=tool, file=file)
        return "allow", "gate disabled (.harness/gate-disabled present)", None

    import os

    # Function-local (matches every other import in this function): keeps the
    # `keepsail-hook` cold-start light when `_decide` is never reached
    # (empty argv / unknown --agent return before this point).
    from keepsail.core.plan_paths import patterns_for_state
    from keepsail.core.state_snapshot import load_state_snapshot
    from keepsail.gates import GateDecision, ProposedAction
    from keepsail.gates.decisions import PLAN_PATH_ALLOW_STATES
    from keepsail.gates.pre_tool_use import PreToolUseGate

    override = os.environ.get("KEEPSAIL_CHANGE_ID")
    entry_context = None
    if context_session is None:
        snapshot = load_state_snapshot(root, change_id_override=override)
    else:
        from keepsail.core.context import context_gate_inputs
        from keepsail.core.state_snapshot import StateSnapshot

        state, entry_context = context_gate_inputs(
            root, context_change or "", context_session, canonical_relpath(root, file),
        )
        snapshot = StateSnapshot(change_id=context_change, state=state)
    # Deferral (design 2026-07-29) lives inside `patterns_for_state` — see its
    # docstring in `core/plan_paths.py` for the rationale and for why `cli/gate.py`
    # calls the same helper (one policy, all readers).
    patterns = patterns_for_state(root, snapshot.state, PLAN_PATH_ALLOW_STATES)
    result = PreToolUseGate(plan_path_patterns=patterns, entry_context=entry_context).decide(
        ProposedAction(
            kind="edit", file=file, resolved_path=canonical_relpath(root, file)
        ),
        snapshot.state,
        [],
    )
    if result.decision is GateDecision.BLOCK:
        _record_block(
            root,
            change_id=snapshot.change_id,
            state=snapshot.state.current_state if snapshot.state else "",
            tool=tool,
            file=file,
            reason=result.reason,
        )
        return "block", result.reason, result.suggested_action
    return "allow", result.reason, result.suggested_action


def _record_block(
    root: Path, *, change_id: str | None, state: str, tool: str,
    file: str | None, reason: str,
) -> None:
    """Best-effort Stage-2 telemetry of a BLOCK (out-of-band, as the gate contract
    prescribes). NEVER raises — a failed write must not flip a real BLOCK into a
    fail-open ALLOW (an uncaught hook exception is exit 1 = non-blocking for the
    Claude shim). Skips when no active change (a block with no change has nothing
    to attribute)."""
    try:
        if not change_id:
            return
        from keepsail.core.gate_blocks import record_block

        record_block(
            root, change_id=change_id, state=state, tool=tool, file=file, reason=reason
        )
    except Exception:
        pass


def _record_bypass(root: Path, *, tool: str, file: str | None) -> None:
    """Best-effort record a `gate_bypassed` audit event. NEVER raises — recording
    must not break the safety path. Skips when no active change (a bypass with no
    change has no merge gate to disclose at; design §4)."""
    try:
        import os

        from keepsail.core.clock import utc_now_iso
        from keepsail.core.events import Actor, Event
        from keepsail.core.paths import change_events_path
        from keepsail.core.ulid import new_event_id
        from keepsail.core.writer import EventWriter

        change_id = os.environ.get("KEEPSAIL_CHANGE_ID") or _read_active_change_id(root)
        if not change_id:
            return
        ev = Event(
            event_id=new_event_id(),
            type="gate_bypassed",
            change_id=change_id,
            timestamp=utc_now_iso(),
            actor=Actor(type="sensor", identifier="gate"),
            framework="plain",
            payload={"tool": tool, "file": file or ""},
        )
        EventWriter(change_events_path(root, ev.change_id)).emit(ev, skip_validation=True)
    except Exception:
        pass


def _read_active_change_id(root: Path) -> str | None:
    """Thin delegating alias for `core.active_change.read_active_change_id`.

    Kept as a live callable (the hook's state-resolution is exercised through
    this name by `tests/integration/daemon/test_hook_entry.py`). The shared
    logic now lives in `core.active_change` so the `gate check` CLI resolves
    the same active change.
    """
    return read_active_change_id(root)


if __name__ == "__main__":  # pragma: no cover
    main()
