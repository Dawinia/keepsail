"""Unit tests for the in-process PreToolUse decision core (design 2026-07-03, #179).

No daemon, no socket, no timeout knob: `_decide` resolves the workspace, honours
the kill switch, asks which unfinished Change governs, and runs the pure
PreToolUseGate. Whatever keeps it from an answer is a BLOCK in every invocation mode,
and a bypass that could not be recorded is told to the caller.
"""
from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from keepsail.daemon import hook_entry
from keepsail.gates.decisions import SUGGESTIONS
from keepsail.store import _index, _layout, changes, history
from tests.change_logs import append_raw, seed, value

ISSUE_179_SOURCE = "src/x.py"


@pytest.fixture()
def in_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("KEEPSAIL_CHANGE_ID", raising=False)
    return tmp_path


def _run(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], mode: str,
         file: str = ISSUE_179_SOURCE) -> tuple[int, str, str]:
    """One hook invocation in MODE: (exit code, stdout, stderr)."""
    argv = ["keepsail-hook"]
    stdin = ""
    if mode == "positional":
        argv += ["Edit", file]
    else:
        argv += ["--agent", mode]
        tool_input = {"file_path": file} if mode == "claude-code" else {"command": "patch"}
        stdin = json.dumps({"tool_name": "Edit", "tool_input": tool_input})
    return _call(monkeypatch, capsys, argv, stdin.encode("utf-8"))


def _call(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
          argv: list[str], stdin: bytes) -> tuple[int, str, str]:
    """Stdin is what an agent sends (UTF-8 bytes) to a process whose console encoding
    cannot decode it."""
    monkeypatch.setattr("sys.argv", argv)
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(stdin), encoding="ascii"))
    code = 0
    try:
        hook_entry.main()
    except SystemExit as exc:
        code = int(exc.code or 0)
    out, err = capsys.readouterr()
    return code, out, err


def _blocked(mode: str, result: tuple[int, str, str]) -> str:
    """The block reason, after checking the mode signalled a block its agent honours."""
    code, out, err = result
    if mode == "codex":
        assert code == 0
        output = json.loads(out)["hookSpecificOutput"]
        assert output["permissionDecision"] == "deny"
        return str(output["permissionDecisionReason"])
    assert code == (2 if mode == "claude-code" else 1)
    return err


MODES = ["positional", "claude-code", "codex"]


def test_no_harness_allows(in_workspace: Path) -> None:
    verdict = hook_entry._decide("Edit", "f.py")
    assert verdict.decision == "allow"
    assert verdict.suggested is None


def test_no_unfinished_change_allows(in_workspace: Path) -> None:
    (in_workspace / ".harness").mkdir()
    assert hook_entry._decide("Edit", "f.py").decision == "allow"
    seed(in_workspace, "done", "ARCHIVED")
    assert hook_entry._decide("Edit", "f.py").decision == "allow"


def test_blocking_state_returns_suggestion(in_workspace: Path) -> None:
    seed(in_workspace, "c1", "INTENT_DECLARED")
    verdict = hook_entry._decide("Edit", "f.py")
    assert verdict.decision == "block"
    assert "INTENT_DECLARED" in verdict.reason
    assert verdict.suggested == SUGGESTIONS["INTENT_DECLARED"]


def test_allowing_state_allows(in_workspace: Path) -> None:
    seed(in_workspace, "c1", "IMPLEMENTATION_IN_PROGRESS")
    assert hook_entry._decide("Edit", "f.py").decision == "allow"


def test_env_override_selects_change(in_workspace: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seed(in_workspace, "live", "PLAN_APPROVED", at="2026-07-02T00:00:00Z")
    seed(in_workspace, "frozen", "READY_TO_MERGE", at="2026-07-01T00:00:00Z")
    monkeypatch.setenv("KEEPSAIL_CHANGE_ID", "frozen")
    verdict = hook_entry._decide("Edit", "f.py")
    assert verdict.decision == "block"
    assert verdict.suggested is not None
    assert verdict.suggested.startswith("Open/merge the PR; do not edit further.")
    # The suggestion must name the way back, not only the prohibition: this state used
    # to send the reader to `plan redeclare` and a whole plan cycle for a one-line fix.
    assert "implementation reopen" in verdict.suggested


@pytest.mark.parametrize("named", ["done", "never-existed"])
def test_env_naming_a_finished_or_unknown_change_does_not_allow(
        in_workspace: Path, monkeypatch: pytest.MonkeyPatch, named: str) -> None:
    seed(in_workspace, "done", "ARCHIVED", at="2026-07-03T00:00:00Z")
    seed(in_workspace, "c1", "INTENT_DECLARED")
    monkeypatch.setenv("KEEPSAIL_CHANGE_ID", named)
    assert hook_entry._decide("Edit", "f.py").decision == "block"


# --- What cannot be established, or goes wrong on the way: a block in every mode ---------

@pytest.mark.parametrize("mode", MODES)
def test_a_change_whose_state_cannot_be_established_blocks(
        in_workspace: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str], mode: str) -> None:
    log = seed(in_workspace, "c1", "IMPLEMENTATION_IN_PROGRESS")
    history.load_summaries(in_workspace)
    log.unlink()  # its summary still says it exists
    reason = _blocked(mode, _run(monkeypatch, capsys, mode))
    assert "'c1'" in reason and "cannot be established" in reason
    assert "Restore the log" in reason
    assert ".harness/gate-disabled" in reason  # the human's way out


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("where", [
    "keepsail.store.governing.governing_change",
    "keepsail.gates.pre_tool_use.PreToolUseGate.decide",
    "keepsail.core.plan_paths.patterns_for_state",
])
def test_an_error_on_the_way_to_a_decision_blocks(
        in_workspace: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str], mode: str, where: str) -> None:
    seed(in_workspace, "c1", "IMPLEMENTATION_IN_PROGRESS")

    def boom(*_a: object, **_k: object) -> None:
        raise RuntimeError("broken on purpose")

    monkeypatch.setattr(where, boom)
    reason = _blocked(mode, _run(monkeypatch, capsys, mode))
    assert "could not reach a decision" in reason and "broken on purpose" in reason


@pytest.mark.parametrize("mode", MODES)
def test_a_former_log_not_switched_from_blocks(
        in_workspace: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str], mode: str) -> None:
    former = _layout.legacy_log(in_workspace)
    former.parent.mkdir()
    former.write_text("{}\n", encoding="utf-8")
    reason = _blocked(mode, _run(monkeypatch, capsys, mode))
    assert "keepsail state switch" in reason


def test_scratch_of_the_unreadable_change_stays_writable(in_workspace: Path) -> None:
    log = seed(in_workspace, "c1", "IMPLEMENTATION_IN_PROGRESS")
    history.load_summaries(in_workspace)
    log.unlink()
    scratch = in_workspace / ".harness" / "scratch"
    (scratch / "c1").mkdir(parents=True)

    def decision(path: str) -> str:
        return hook_entry._decide("Write", str(in_workspace / path)).decision

    assert decision(".harness/scratch/c1/notes.md") == "allow"
    assert decision(".harness/scratch/c1-evil/notes.md") == "block"
    assert decision(".harness/scratch/c1/../../../src/x.py") == "block"
    assert decision("src/x.py") == "block"


@pytest.mark.parametrize("argv, stdin", [
    ([], ""),
    (["--agent", "claude-code"], "not json"),
    (["--agent", "claude-code"], "[]"),
    (["--agent", "codex"], "{}"),
    (["--agent", "some-other-agent"], "{}"),
])
def test_call_shapes_the_hook_does_not_understand_still_allow(
        in_workspace: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str], argv: list[str], stdin: str) -> None:
    seed(in_workspace, "c1", "INTENT_DECLARED")
    monkeypatch.setattr("sys.argv", ["keepsail-hook", *argv])
    monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
    code = 0
    try:
        hook_entry.main()
    except SystemExit as exc:
        code = int(exc.code or 0)
    assert code == 0
    assert capsys.readouterr().out == ""


AGENTS = ["claude-code", "codex"]


@pytest.mark.parametrize("mode", AGENTS)
def test_a_path_the_console_encoding_cannot_decode_is_decided_on(
        in_workspace: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str], mode: str) -> None:
    seed(in_workspace, "c1", "INTENT_DECLARED")
    call = {"tool_name": "Edit", "tool_input": {"file_path": "src/模块.py"}}
    reason = _blocked(mode, _call(monkeypatch, capsys, ["keepsail-hook", "--agent", mode],
                                  json.dumps(call, ensure_ascii=False).encode("utf-8")))
    assert "INTENT_DECLARED" in reason


UNREADABLE = {
    "not utf-8": b'{"tool_name": "Edit", "tool_input": {"file_path": "\xc4\xff.py"}}',
    "too deep": b'{"tool_name": "Edit", "tool_input": ' + b"[" * 200_000 + b"]" * 200_000 + b"}",
}


@pytest.mark.parametrize("mode", AGENTS)
@pytest.mark.parametrize("stdin", UNREADABLE)
def test_a_call_that_cannot_be_read_blocks(
        in_workspace: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str], mode: str, stdin: str) -> None:
    """Unlike text that is not JSON at all, this may well be an edit."""
    def run() -> tuple[int, str, str]:
        return _call(monkeypatch, capsys, ["keepsail-hook", "--agent", mode], UNREADABLE[stdin])

    assert run() == (0, "", "")  # no keepsail workspace here
    seed(in_workspace, "c1", "INTENT_DECLARED")
    assert "could not reach a decision" in _blocked(mode, run())
    _disable(in_workspace)
    assert _told(mode, run()) == ""
    assert _bypasses(in_workspace, "c1") == 1


@pytest.mark.parametrize("mode", AGENTS)
def test_stdin_that_fails_blocks(in_workspace: Path, monkeypatch: pytest.MonkeyPatch,
                                 capsys: pytest.CaptureFixture[str], mode: str) -> None:
    seed(in_workspace, "c1", "INTENT_DECLARED")

    def failing() -> object:
        raise OSError("broken pipe")

    monkeypatch.setattr(hook_entry, "read_call", failing)
    assert "broken pipe" in _blocked(mode, _run(monkeypatch, capsys, mode))


# --- The human override ------------------------------------------------------------------

def _bypasses(root: Path, change_id: str) -> int:
    return sum('"gate_bypassed"' in line for line in value(root, change_id).lines)


def _disable(root: Path) -> None:
    (root / ".harness" / "gate-disabled").touch()


def _told(mode: str, result: tuple[int, str, str]) -> str:
    """What an allowed call told its caller, through the channel that caller reads."""
    code, out, err = result
    assert code == 0
    if mode == "positional":
        assert out == ""
        return err
    assert err == ""
    if not out:
        return ""
    said = json.loads(out)
    assert "permissionDecision" not in said.get("hookSpecificOutput", {})
    if mode == "claude-code":
        assert said["hookSpecificOutput"]["additionalContext"] == said["systemMessage"]
    return str(said["systemMessage"])


@pytest.mark.parametrize("mode", MODES)
def test_kill_switch_allows_and_records_bypass(
        in_workspace: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str], mode: str) -> None:
    seed(in_workspace, "c1", "INTENT_DECLARED")  # would block
    _disable(in_workspace)
    assert _told(mode, _run(monkeypatch, capsys, mode)) == ""
    assert _bypasses(in_workspace, "c1") == 1


@pytest.mark.parametrize("links", [False, True])
def test_bypass_public_evidence(knowledge_workspace, monkeypatch, links):
    from keepsail.core.attestation_format import (
        expand_snapshot,
        inactive_knowledge_checkpoint,
        make_snapshot,
    )
    from keepsail.core.attestation_replay import gate_bypass_disclosure
    from keepsail.core.clock import utc_now_iso
    from keepsail.core.events import parse_event_line
    from keepsail.store.context import _approval_lineage
    from tests.change_logs import event_line

    root = knowledge_workspace.root
    monkeypatch.chdir(root)
    _disable(root)
    cases = [
        str(root / "src/example.py"), "sub/../src/example.py",
        str(root.parent / "private-target.txt"), "../private-target.txt",
        None, "", "bad\0private-target.txt", "src/name@example.org",
    ]
    if links:
        import sys

        from tests.unit.core.test_location import link

        link(root / "exit", root.parent)
        link(root / "alias", root)
        if sys.platform == "win32":
            import _winapi

            # CreateJunction needs an existing target. Replace the empty
            # fixture directory with the junction pointing at that name.
            loop = root / "loop"
            loop.mkdir()
            _winapi.CreateJunction(str(loop), str(root / "junction"))
            loop.rmdir()
            (root / "junction").rename(loop)
        else:
            (root / "loop").symlink_to(root / "loop")
        cases = ["exit/private-target.txt", "alias/src/example.py", "loop"]
    for path in cases:
        verdict = hook_entry._decide("private-tool", path)
        assert verdict.decision == "allow" and not verdict.notice

    def events():
        return [parse_event_line(line) for line in value(root, "change-a").lines]

    assert gate_bypass_disclosure(events())["undisclosed"] == len(cases)
    changes.emit(root, parse_event_line(event_line(
        "change-a", "gate_bypass_disclosed", at=utc_now_iso(), payload={"reason": "maintenance"},
    )))
    assert gate_bypass_disclosure(events())["undisclosed"] == 0
    assert hook_entry._decide("Edit", "after.txt").decision == "allow"
    inputs = changes.knowledge_inputs(root, "change-a")
    approval = inputs.states["change-a"].effective_approval
    lineage = _approval_lineage("change-a", approval, inputs.effective_lines)
    snapshot = make_snapshot("change-a", inputs, inactive_knowledge_checkpoint(), lineage)
    # Check the public rows themselves, even if replay ever normalizes payloads.
    payloads = [row["payload"] for row in snapshot["lifecycle"] if row["type"] == "gate_bypassed"]
    assert payloads == [{} for _ in range(len(cases) + 1)]
    restored = [parse_event_line(line) for line in expand_snapshot(snapshot)]
    for stream in (events(), restored):
        assert gate_bypass_disclosure(stream) == {
            "bypassed": len(cases) + 1, "disclosed": 1, "undisclosed": 1,
            "reasons": ["maintenance"],
        }
        assert all(e.payload == {} for e in stream if e.type == "gate_bypassed")
    for public in ("".join(value(root, "change-a").lines), json.dumps(snapshot)):
        for marker in ("private-tool", "private-target.txt", "name@example.org", "after.txt",
                       json.dumps(str(root))[1:-1]):
            assert marker not in public


def test_a_bypass_with_no_unfinished_change_bypasses_nothing(
        in_workspace: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    seed(in_workspace, "done", "ARCHIVED")
    _disable(in_workspace)
    assert _told("claude-code", _run(monkeypatch, capsys, "claude-code")) == ""
    assert _bypasses(in_workspace, "done") == 0


def _target_unknown(root: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    history.load_summaries(root)
    _layout.change_log(root, "c1").unlink()
    return "NOT recorded"


def _log_unreadable(root: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """Its summary is current, so it is the governing Change, but validating the append
    needs the content of its log."""
    history.load_summaries(root)
    real = Path.read_bytes

    def denied(self: Path) -> bytes:
        if self.name == "events.jsonl":
            raise PermissionError("access denied")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", denied)
    found = changes.governing.governing_change(root)
    assert found is not None and found.change_id == "c1"
    return "NOT recorded: the log of Change 'c1'"


def _finished_meanwhile(root: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """Finished between the choice of the Change and the append: refused under its lock."""
    real = changes.emit

    def racing(where: Path, event: object) -> object:
        seed_finished = "".join(line for line in _abandon_lines())
        append_raw(where, "c1", seed_finished)
        return real(where, event)  # type: ignore[arg-type]

    monkeypatch.setattr(changes, "emit", racing)
    return "NOT recorded"


def _abandon_lines() -> list[str]:
    from tests.change_logs import event_line

    return [event_line("c1", "intent_abandoned", at="2026-07-03T00:00:00Z")]


def _sync_fails(root: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    def failing(_fd: int) -> None:
        raise OSError("device error")

    monkeypatch.setattr("keepsail.store._writer.os.fsync", failing)
    return "cannot be confirmed"


def _release_fails(root: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """The event is in the log by then, so "NOT recorded" would be untrue."""
    def failing(_file: object) -> None:
        raise OSError("device error")

    monkeypatch.setattr("keepsail.store._lock._unlock", failing)
    return "cannot be confirmed"


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("fault", [_target_unknown, _log_unreadable, _finished_meanwhile,
                                   _sync_fails, _release_fails])
def test_a_bypass_that_is_not_recorded_is_told_to_the_caller(
        in_workspace: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str], mode: str, fault: object) -> None:
    seed(in_workspace, "c1", "INTENT_DECLARED")
    changes.ensure_switched(in_workspace)
    expected = fault(in_workspace, monkeypatch)  # type: ignore[operator]
    _disable(in_workspace)
    assert expected in _told(mode, _run(monkeypatch, capsys, mode))


def test_a_recorded_bypass_whose_cache_refresh_fails_is_recorded(
        in_workspace: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    seed(in_workspace, "c1", "INTENT_DECLARED")
    _disable(in_workspace)

    def boom(*_a: object, **_k: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(_index, "exclusive_file_lock", boom)
    assert _told("claude-code", _run(monkeypatch, capsys, "claude-code")) == ""
    assert _bypasses(in_workspace, "c1") == 1


def test_the_bypass_is_not_written_to_another_change(
        in_workspace: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    seed(in_workspace, "other", "IMPLEMENTATION_IN_PROGRESS")
    broken = seed(in_workspace, "c1", "INTENT_DECLARED", at="2026-07-03T00:00:00Z")
    history.load_summaries(in_workspace)
    broken.unlink()
    _disable(in_workspace)
    assert "NOT recorded" in _told("claude-code", _run(monkeypatch, capsys, "claude-code"))
    assert _bypasses(in_workspace, "other") == 0


def test_format_block_includes_suggestion_and_halt_hint() -> None:
    msg = hook_entry._format_block(
        "READY_TO_MERGE: ready for merge", "Open/merge the PR; do not edit further."
    )
    assert "BLOCK (READY_TO_MERGE: ready for merge)" in msg
    assert "Open/merge the PR" in msg
    assert "Stop and tell the human" in msg


def test_format_block_without_suggestion() -> None:
    msg = hook_entry._format_block("unknown state: WAT", None)
    assert "BLOCK (unknown state: WAT)" in msg
    assert "Stop and tell the human" in msg
