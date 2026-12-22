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

env KEEPSAIL_CHANGE_ID  optional (all modes): the Change to decide on while it
                              is unfinished; otherwise the most recently active
                              unfinished one (`keepsail.store.governing`).

The decision is pure and in-process (design 2026-07-03): one answer to "which
unfinished Change governs, in what state", then the pure PreToolUseGate; there is no
daemon on the decision path.

- No unfinished Change: ALLOW. One: the decision table. An answer that cannot be
  established, or any error on the way to it: BLOCK, in every mode, saying why and
  the way out (a missing answer is not "no constraint").
- A file that is not in this repository: by where it really is, in every state
  (`gates.decisions.LOCATION_DECISIONS`).
- A call shape we don't understand still ALLOWs (Axiom 1: prevent, don't punish):
  empty argv, no .harness/, stdin that is not a JSON object and an unknown --agent.
  Input that could not be read is not one: it is an error on the way and BLOCKs.
- With `.harness/gate-disabled` everything is allowed and the bypass is recorded in
  the governing Change; when it could not be recorded, the caller is told.

The explicit `--context` modes decide on the Change their session is bound to and
report unavailable selected edit prerequisites as a block; read/diagnostic events
remain nonblocking. Host-skipped hooks or host-enforced timeouts are outside the
process's control and require separate activation/latency evidence.
"""
from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, NamedTuple

if TYPE_CHECKING:
    from keepsail.adapters import AgentAdapter
    from keepsail.core.state import ChangeState
    from keepsail.gates import GateResult

from keepsail.core.paths import (
    HarnessNotInitialized,
    canonical_relpath,
    find_harness_root,
    gate_disabled_path,
)

_HALT_HINT = (
    "Stop and tell the human — run `keepsail status` for the next valid step. "
    "Do NOT bypass the gate yourself."
)
_OVERRIDE_HINT = "A human may override with .harness/gate-disabled (recorded)."


def read_call() -> Any:
    """The JSON value the agent sent on stdin. Agents write UTF-8 whatever the console's
    encoding is, so the bytes are decoded here and not by `sys.stdin`.

    Raises `json.JSONDecodeError` for text that is not JSON; anything else that is
    raised means the input could not be read."""
    import json

    raw = getattr(sys.stdin, "buffer", sys.stdin).read()
    return json.loads(raw)


class Verdict(NamedTuple):
    """One decision, as the invocation modes signal it."""

    decision: Literal["allow", "block"]
    reason: str
    suggested: str | None = None
    notice: str | None = None  # something the caller must be told although it is allowed


def _format_block(reason: str, suggested: str | None) -> str:
    """Build the BLOCK message: WHY (reason) + the state's what-to-do-next line
    (suggested_action, F8 — previously dropped by the daemon dispatch) + the halt
    hint. `suggested` is None for allowing states / no-active-change."""
    next_step = f" {suggested}" if suggested else ""
    # A suggestion that ends in a command line keeps that line to itself.
    separator = "\n" if suggested and "\n" in suggested else " "
    return f"keepsail: BLOCK ({reason}).{next_step}{separator}{_HALT_HINT}"


def _tell_merge(root: Path, result: GateResult, state: ChangeState | None) -> GateResult:
    """The same block; when the Change was already merged, its next step is to archive it."""
    from keepsail.gates.decisions import SUGGESTIONS

    if (state is None or state.current_state != "READY_TO_MERGE"
            or result.suggested_action != SUGGESTIONS["READY_TO_MERGE"]):
        return result
    from keepsail.core.merged_change import find_merge, merge_notice

    finding = find_merge(root, state)
    notice = merge_notice(root, finding) if finding is not None else None
    return replace(result, suggested_action=notice) if notice else result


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
        # Agents read UTF-8 whatever the system code page is; a message may name a path.
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8")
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

    verdict = _decide(tool, file)
    if verdict.decision == "block":
        sys.stderr.write(_format_block(verdict.reason, verdict.suggested) + "\n")
        sys.exit(1)
    if verdict.notice:
        sys.stderr.write(verdict.notice + "\n")
    sys.exit(0)


def tell_claude(notice: str) -> None:
    """Tell the user and the model something about a call that goes ahead: Claude Code
    reads this from stdout on exit 0 and shows stderr to neither."""
    import json

    json.dump({"systemMessage": notice,
               "hookSpecificOutput": {"hookEventName": "PreToolUse",
                                      "additionalContext": notice}}, sys.stdout)


def tell_codex(notice: str) -> None:
    """The same for Codex, whose versions all show a PreToolUse `systemMessage`."""
    import json

    json.dump({"systemMessage": notice}, sys.stdout)


def _decide_call(*, with_file: bool) -> Verdict:
    """Decide on the call described on stdin; WITH_FILE when the agent names the file."""
    import json

    try:
        data = read_call()
    except json.JSONDecodeError:
        return Verdict("allow", "stdin is not JSON")
    except Exception as exc:
        return _decide("(unreadable call)", None, unread=exc)
    tool = data.get("tool_name") if isinstance(data, dict) else None
    if not tool:
        return Verdict("allow", "no tool named")
    tool_input = data.get("tool_input")
    file = tool_input.get("file_path") if with_file and isinstance(tool_input, dict) else None
    return _decide(tool, file)


def _run_claude_code_shim() -> None:
    """Claude Code mode: stdin JSON in, exit 0 = ALLOW, exit 2 = BLOCK.

    Claude Code feeds PreToolUse input as a JSON object on stdin and treats
    exit 2 (only) as a block. Stdin that is not a JSON object fails open.
    """
    verdict = _decide_call(with_file=True)
    if verdict.decision == "block":
        sys.stderr.write(_format_block(verdict.reason, verdict.suggested) + "\n")
        sys.exit(2)  # Claude Code: exit 2 = block + stderr → model
    if verdict.notice:
        tell_claude(verdict.notice)
    sys.exit(0)


def _run_codex_shim() -> None:
    """Codex mode: stdin JSON in; deny via stdout JSON `permissionDecision`.

    Codex feeds PreToolUse input as a JSON object on stdin (`tool_name`,
    `tool_input.command`) and treats `hookSpecificOutput.permissionDecision:
    "deny"` printed on stdout as a block (the decision lives in the JSON, not the
    exit code — so we exit 0). Not a JSON object / missing tool → fail-open ALLOW
    (exit 0, no output). Codex gives a `command`, not a `file_path`, so the gate
    decides on lifecycle state with `file=None`.
    """
    import json

    verdict = _decide_call(with_file=False)
    if verdict.decision == "block":
        json.dump(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": _format_block(
                        verdict.reason, verdict.suggested),
                }
            },
            sys.stdout,
        )
    elif verdict.notice:
        tell_codex(verdict.notice)
    sys.exit(0)


def decide_codex_patch(root: Path, session: str, turn: str, patch: str,
                       change: str | None = None) -> tuple[GateResult, ChangeState | None]:
    """One selected multi-path I/O seam, shared by the Codex hook and gate CLI."""
    return decide_codex_edit(root, session, turn, "apply_patch", {"command": patch}, change)


def decide_codex_edit(root: Path, session: str, turn: str, tool: str,
                      tool_input: dict[str, Any], change: str | None = None
                      ) -> tuple[GateResult, ChangeState | None]:
    """Use each selected tool's actual paths with the same context and lifecycle gate."""
    from keepsail.core.plan_paths import patterns_for_state
    from keepsail.gates import GateDecision, GateResult, ProposedAction
    from keepsail.gates.decisions import PLAN_PATH_ALLOW_STATES
    from keepsail.gates.pre_tool_use import PreToolUseGate, decide_location
    from keepsail.store.context import (
        codex_patch_paths,
        codex_root_turn,
        context_gate_inputs,
        session_entry,
    )

    try:
        if tool not in {"apply_patch", "Edit", "Write"}:
            raise ValueError("selected edit tool unavailable")
        if gate_disabled_path(root).exists():
            # Whatever the agent sent as its session, this mode never records elsewhere.
            notice = _record_bypass(root, session=session if isinstance(session, str) else "")
            return GateResult(decision=GateDecision.ALLOW, reason="gate disabled (disclosed)",
                              notice=notice), None
        entry = session_entry(root, session)
        if entry.get("harness") != "codex" or (change and entry["change_id"] != change):
            raise ValueError("selected Codex Change/session mismatch")
        codex_root_turn(root, entry["entry_id"], {"session_id": session, "turn_id": turn})
        if tool == "apply_patch":
            files = codex_patch_paths(tool_input.get("command"))
        else:
            file = tool_input.get("file_path")
            if not isinstance(file, str) or not file:
                raise ValueError("selected edit file path unavailable")
            files = [file]
        # The files that are not in this repository are judged by where they are, and
        # take no part in the context prerequisites of those that are.
        paths: list[str] = []
        blocked = outside = None
        for file in files:
            located = decide_location(root, file)
            if located is None:
                path = canonical_relpath(root, file)
                if path is None or path == ".":
                    raise ValueError("selected edit path outside workspace or unresolved")
                if path not in paths:
                    paths.append(path)
            elif located.decision is GateDecision.BLOCK:
                blocked = blocked or located
            else:
                outside = located
        if outside is not None and blocked is None and not paths:
            return outside, None  # no state and no context is asked for
        state, readiness = context_gate_inputs(root, entry["change_id"], session, paths)
        if blocked is not None:
            return blocked, state
        patterns = patterns_for_state(root, state, PLAN_PATH_ALLOW_STATES)
        gate = PreToolUseGate(plan_path_patterns=patterns, entry_context=readiness,
                              bound_change=entry["change_id"])
        for path in paths:
            result = gate.decide(ProposedAction(kind="edit", file=path, resolved_path=path),
                                 state, [])
            if result.decision is GateDecision.BLOCK:
                return _tell_merge(root, result, state), state
        return (replace(result, notice=outside.notice) if outside else result), state
    except Exception as exc:  # no failure on the way to a decision may allow the edit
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
    try:
        data = read_call()
    except Exception:
        sys.exit(0)
    if not isinstance(data, dict):
        sys.exit(0)
    try:
        root = find_harness_root(Path.cwd())
    except HarnessNotInitialized:
        sys.exit(0)
    if gate_disabled_path(root).exists():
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


def decide_edit(
    root: Path, file: str | None, *, designated: str | None = None,
    context_session: str | None = None, context_change: str | None = None,
) -> tuple[GateResult, str | None, ChangeState | None]:
    """The decision on one edited path, shared by the hook and `gate check`: (result,
    the Change it was made on, that Change's state).

    Without a session the governing Change is asked for (DESIGNATED: one named on a
    command line). With one, the Change that session is bound to is used, and naming
    another (CONTEXT_CHANGE) blocks; a session that is bound to none is decided on
    CONTEXT_CHANGE, as not ready. Whatever goes wrong on the way to the answer blocks.

    A file that is not in this repository is decided by where it is, whatever the state
    is and also when it cannot be established. Two answers come before that: a session
    whose binding cannot be read or does not fit the named Change blocks, and when no
    unfinished Change governs everything is allowed.
    """
    # Function-local: keeps the `keepsail-hook` cold start light when no decision is
    # reached (empty argv / unknown --agent return before this point).
    from keepsail.core.plan_paths import patterns_for_state
    from keepsail.gates import GateDecision, GateResult, ProposedAction
    from keepsail.gates.decisions import PLAN_PATH_ALLOW_STATES
    from keepsail.gates.pre_tool_use import PreToolUseGate, decide_location
    from keepsail.store.governing import NotEstablished, governing_change

    change_id, state, entry_context = context_change, None, None
    located: GateResult | None = None
    try:
        resolved = canonical_relpath(root, file)
        action = ProposedAction(kind="edit", file=file, resolved_path=resolved)
        if context_session is not None:
            # Whose session this is comes first: a location allows nothing until it fits.
            from keepsail.store.context import bound_change, context_gate_inputs

            bound = bound_change(root, context_session)
            if bound is not None:
                change_id = bound
                if context_change and context_change != bound:
                    return PreToolUseGate(bound_change=bound).decide_unestablished(
                        action, f"this session is bound to Change {bound!r}, but "
                        f"KEEPSAIL_CHANGE_ID names {context_change!r}",
                        "Start a session for the Change you mean."), bound, None
        located = decide_location(root, file)
        if context_session is None:
            try:
                state = governing_change(root, designated=designated)
            except NotEstablished as exc:
                if located is not None:
                    return located, exc.change_id, None
                return PreToolUseGate(bound_change=exc.change_id).decide_unestablished(
                    action, exc.message, f"{exc.hint} {_OVERRIDE_HINT}"), exc.change_id, None
            change_id = state.change_id if state is not None else None
            if located is not None and state is not None:
                return located, change_id, state
        else:
            if located is not None and located.decision is GateDecision.ALLOW:
                return located, change_id, None  # no state and no context is asked for
            state, entry_context = context_gate_inputs(
                root, change_id or "", context_session, resolved)
            if located is not None:
                return located, change_id, state
        # Deferral (design 2026-07-29) lives inside `patterns_for_state` — see its
        # docstring in `core/plan_paths.py`.
        patterns = patterns_for_state(root, state, PLAN_PATH_ALLOW_STATES)
        result = PreToolUseGate(plan_path_patterns=patterns, entry_context=entry_context,
                                bound_change=change_id).decide(action, state, [])
        return _tell_merge(root, result, state), change_id, state
    except Exception as exc:
        # The state is not known then; where the file is may be.
        return located or GateResult(
            decision=GateDecision.BLOCK, reason=_failure_reason(exc),
            suggested_action=_OVERRIDE_HINT), change_id, state


def _failure_reason(exc: Exception) -> str:
    return f"the gate could not reach a decision: {type(exc).__name__}: {exc}"


def _decide(
    tool: str, file: str | None, *, context_session: str | None = None,
    context_change: str | None = None, unread: Exception | None = None,
) -> Verdict:
    """Shared in-process decision core for all invocation modes (design 2026-07-03).

    Resolves the workspace root (ALLOW if no .harness/), short-circuits the kill
    switch (ALLOW + audit), and decides (`decide_edit`). Callers map the verdict onto
    the exit code / envelope their agent expects. No daemon, no socket. No exception
    leaves this function: for some agents a crashed hook is a non-blocking error, so
    an error must become the block it means. UNREAD is such an error met before: the
    call itself could not be read.
    """
    try:
        try:
            root = find_harness_root(Path.cwd())
        except HarnessNotInitialized:
            return Verdict("allow", "no .harness in workspace")

        if gate_disabled_path(root).exists():
            notice = _record_bypass(root, session=context_session)
            return Verdict("allow", "gate disabled (.harness/gate-disabled present)",
                           notice=notice)

        if unread is not None:
            raise unread
        from keepsail.gates import GateDecision

        result, change_id, state = decide_edit(
            root, file, context_session=context_session, context_change=context_change)
        if result.decision is GateDecision.BLOCK:
            _record_block(
                root,
                change_id=change_id,
                state=state.current_state if state else "",
                tool=tool,
                file=file,
                reason=result.reason,
            )
            return Verdict("block", result.reason, result.suggested_action)
        return Verdict("allow", result.reason, result.suggested_action, result.notice)
    except Exception as exc:
        return Verdict("block", _failure_reason(exc), _OVERRIDE_HINT)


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
        from keepsail.store.gate_blocks import record_block

        record_block(
            root, change_id=change_id, state=state, tool=tool, file=file, reason=reason
        )
    except Exception:
        pass


def _record_bypass(root: Path, *, session: str | None) -> str | None:
    """Record a `gate_bypassed` audit event in the Change that governs the work: the
    one SESSION is bound to in a `--context` mode, else the governing one.

    Returns None when it was recorded, or when there verifiably is no unfinished
    Change (no constraint was bypassed); otherwise what the caller must be told.
    NEVER raises, and never records in another Change instead: the bypass is the
    human's and goes ahead."""
    try:
        from keepsail.core.clock import utc_now_iso
        from keepsail.core.events import Actor, Event
        from keepsail.core.ulid import new_event_id
        from keepsail.store import changes

        if session is None:
            from keepsail.store.governing import governing_change

            state = governing_change(root)
            if state is None:
                return None
            change_id = state.change_id
        else:
            from keepsail.store.context import session_entry

            change_id = session_entry(root, session)["change_id"]
        ev = Event(
            event_id=new_event_id(),
            type="gate_bypassed",
            change_id=change_id,
            timestamp=utc_now_iso(),
            actor=Actor(type="sensor", identifier="gate"),
            framework="plain",
            payload={},
        )
        try:
            log = changes.emit(root, ev)
        except changes.AppendUncertain as exc:
            return ("keepsail: the gate is disabled, and whether this bypass was recorded in "
                    f"Change {change_id!r} cannot be confirmed ({exc}).")
    except Exception as exc:
        return f"keepsail: the gate is disabled, and this bypass was NOT recorded: {exc}"
    try:
        # Only a cache: without it the next decision folds the log again.
        changes.refresh(root, change_id, after=log)
    except Exception:
        pass
    return None


if __name__ == "__main__":  # pragma: no cover
    main()
