"""The `--context` modes decide on, and record a bypass in, the Change their session is
bound to: never the one that happens to be most recently active (#179)."""
from __future__ import annotations

import io
import json
import os
from collections.abc import Callable
from pathlib import Path

import pytest

from keepsail.store import history
from tests.change_logs import append_raw, event_line, seed, value

SESSION = "bound-session"
MODES = ["claude-code", "codex"]
Run = Callable[..., "tuple[int, str, str]"]


@pytest.fixture(params=MODES)
def bound(request: pytest.FixtureRequest, tmp_path: Path, context_workspace: object,
          monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> tuple[str, Run]:
    """A session of one agent bound to change-a, beside a later, editable Change."""
    mode: str = request.param
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("KEEPSAIL_CHANGE_ID", "change-a")
    identity = {"session_id": SESSION, "cwd": str(tmp_path), "turn_id": "root"}
    if mode == "codex":
        from keepsail.daemon.codex_context_hook import record_prompt, start_session

        start = start_session(tmp_path, {**identity, "hook_event_name": "SessionStart",
                                         "source": "startup"}, cli_executable="/tools/keepsail")
        record_prompt(tmp_path, {**identity, "hook_event_name": "UserPromptSubmit"})
        context_workspace.cli(  # type: ignore[attr-defined]
            "change", "context", "change-a", "--bind-startup", start["startup_id"])
    else:
        from keepsail.daemon.context_hook import start_session as start_claude

        start_claude(tmp_path, {**identity, "hook_event_name": "SessionStart",
                                "source": "startup"},
                     cli_executable="/tools/keepsail", change="change-a")
    seed(tmp_path, "later", "IMPLEMENTATION_IN_PROGRESS", at="2999-01-01T00:00:00Z")
    capsys.readouterr()

    def run(session: str | None = SESSION, file: str = "src/db.py") -> tuple[int, str, str]:
        from keepsail.daemon import hook_entry

        payload = {**identity, "session_id": session, "hook_event_name": "PreToolUse",
                   "tool_name": "Edit",
                   "tool_input": {"file_path": str(tmp_path / file)}}
        monkeypatch.setattr("sys.argv", ["keepsail-hook", "--agent", mode, "--context"])
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
        code = 0
        try:
            hook_entry.main()
        except SystemExit as exc:
            code = int(exc.code or 0)
        out, err = capsys.readouterr()
        return code, out, err

    return mode, run


def _bypasses(root: Path, change_id: str) -> int:
    return sum('"gate_bypassed"' in line for line in value(root, change_id).lines)


def _blocked(mode: str, result: tuple[int, str, str]) -> bool:
    code, out, _err = result
    if mode == "claude-code":
        return code == 2
    return bool(out) and json.loads(out).get(
        "hookSpecificOutput", {}).get("permissionDecision") == "deny"


def test_a_bypass_is_recorded_in_the_bound_change(tmp_path: Path, bound: tuple[str, Run]) -> None:
    _mode, run = bound
    (tmp_path / ".harness" / "gate-disabled").touch()
    assert run() == (0, "", "")  # recorded, also in a Change with an approval: nothing to tell
    assert (_bypasses(tmp_path, "change-a"), _bypasses(tmp_path, "later")) == (1, 0)
    assert json.loads(value(tmp_path, "change-a").lines[-1])["payload"] == {}


def test_a_bypass_of_an_unknown_session_is_told_not_recorded(
        tmp_path: Path, bound: tuple[str, Run]) -> None:
    mode, run = bound
    (tmp_path / ".harness" / "gate-disabled").touch()
    result = run(session="never-started")
    assert not _blocked(mode, result)
    assert "NOT recorded" in json.loads(result[1])["systemMessage"]
    assert (_bypasses(tmp_path, "change-a"), _bypasses(tmp_path, "later")) == (0, 0)


def test_a_call_without_a_session_records_in_no_other_change(
        tmp_path: Path, bound: tuple[str, Run]) -> None:
    mode, run = bound
    (tmp_path / ".harness" / "gate-disabled").touch()
    result = run(session=None)
    if mode == "codex":
        assert "NOT recorded" in json.loads(result[1])["systemMessage"]
    else:
        assert _blocked(mode, result)  # no executor session at all
    assert (_bypasses(tmp_path, "change-a"), _bypasses(tmp_path, "later")) == (0, 0)


@pytest.mark.parametrize("finished", [False, True])
def test_the_allowances_of_another_named_change_do_not_apply(
        tmp_path: Path, bound: tuple[str, Run], monkeypatch: pytest.MonkeyPatch,
        finished: bool) -> None:
    """The session is bound to change-a; KEEPSAIL_CHANGE_ID was changed afterwards."""
    mode, run = bound
    if finished:
        append_raw(tmp_path, "change-a", event_line("change-a", "intent_abandoned"))
    seed(tmp_path, "draft", "INTENT_DECLARED")
    monkeypatch.setenv("KEEPSAIL_CHANGE_ID", "draft")
    assert _blocked(mode, run(file="docs/plans/draft.md"))
    assert _blocked(mode, run(file=".harness/scratch/draft/notes.md"))
    assert not _blocked(mode, run(file=".harness/scratch/change-a/notes.md"))


def test_a_binding_that_cannot_be_read_blocks(
        tmp_path: Path, bound: tuple[str, Run], monkeypatch: pytest.MonkeyPatch) -> None:
    """Which Change the session is about is unknown then, also when one is named."""
    from keepsail.core.canonical_record import digest_record
    from keepsail.store.context import _context_path

    mode, run = bound
    seed(tmp_path, "draft", "INTENT_DECLARED")
    monkeypatch.setenv("KEEPSAIL_CHANGE_ID", "draft")
    _context_path(tmp_path, "sessions", digest_record(SESSION) + ".json").write_text("{",
                                                                                     encoding="utf-8")
    assert _blocked(mode, run(file="docs/plans/draft.md"))


def test_the_reason_names_the_log_that_cannot_be_read(
        tmp_path: Path, bound: tuple[str, Run], monkeypatch: pytest.MonkeyPatch) -> None:
    mode, run = bound
    real = Path.read_bytes

    def denied(self: Path) -> bytes:
        if self.name == "events.jsonl" and self.parent.name == "change-a":
            raise PermissionError("access denied")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", denied)
    result = run()
    assert _blocked(mode, result)
    said = result[1] + result[2]
    assert "change-a/events.jsonl" in said and "access denied" in said
    assert "readable again" in said


def test_the_bound_changes_scratch_stays_writable_when_the_switch_cannot_be_told(
        tmp_path: Path, bound: tuple[str, Run], monkeypatch: pytest.MonkeyPatch) -> None:
    mode, run = bound
    real = os.stat

    def denied(path: object, *args: object, **kwargs: object) -> object:
        if str(path).endswith(".switch.json"):
            raise PermissionError("access denied")
        return real(path, *args, **kwargs)  # type: ignore[call-overload]

    monkeypatch.setattr(os, "stat", denied)
    assert not _blocked(mode, run(file=".harness/scratch/change-a/notes.md"))
    assert _blocked(mode, run(file=".harness/scratch/later/notes.md"))
    result = run()
    assert _blocked(mode, result) and "access denied" in result[1] + result[2]


def test_outside_a_workspace_nothing_is_guarded(
        bound: tuple[str, Run], monkeypatch: pytest.MonkeyPatch,
        tmp_path_factory: pytest.TempPathFactory) -> None:
    _mode, run = bound
    monkeypatch.chdir(tmp_path_factory.mktemp("elsewhere"))
    assert run() == (0, "", "")


def test_a_bound_change_that_finished_still_governs_its_session(
        tmp_path: Path, bound: tuple[str, Run]) -> None:
    """The edit is blocked on the finished Change; the later one is not chosen instead."""
    mode, run = bound
    append_raw(tmp_path, "change-a", event_line("change-a", "intent_abandoned"))
    history.load_summaries(tmp_path)
    assert _blocked(mode, run())
