"""Reading committed knowledge records costs a constant number of Git processes.

Plan docs/plans/2026-12-24-batch-git-reads.md (BATCH, CEILING).  The ceilings hold for the
workspace built here: a v1 recognition policy, at most 50 records at the trusted base, no
signal files, one Change in progress, and a repository whose object ids have a fixed meaning.
"""

from __future__ import annotations

import json
from io import StringIO
from pathlib import Path

import pytest

from keepsail.cli import main
from keepsail.core.git_facts import git_fact_scope, object_interpretation_stable
from keepsail.core.knowledge_records import records_at_commit
from tests.git_counter import count_git
from tests.integration.lifecycle.test_knowledge_gate import (
    build_gate_workspace,
    complete,
    implement,
    on_main,
)
from tests.unit.core.test_knowledge import Workspace, git, version, write_record
from tests.unit.core.test_trusted_base_refs import _graft, _replace_ref, _shallow
from tests.unit.daemon.test_codex_context_hook import _completed_output

FEW, MANY = 5, 50
CEILING = 7


def write_records(root: Path, count: int) -> None:
    for index in range(count):
        selector = {"paths": ["src/db"]} if index % 5 == 0 else None
        write_record(root, version(knowledge_id=f"rule-{index:03}", body=f"Rule {index}",
                                   selector=selector), change=None)


@pytest.mark.parametrize("unsure", [None, _replace_ref, _graft, _shallow])
def test_one_read_of_all_records_does_not_grow_with_them(tmp_path, monkeypatch, unsure):
    counts = {}
    for count in (FEW, MANY):
        root = tmp_path / str(count)
        root.mkdir()
        git(root, "init", "-q", "-b", "main")
        git(root, "config", "user.email", "fixture@example.invalid")
        git(root, "config", "user.name", "fixture")
        git(root, "commit", "-q", "--allow-empty", "-m", "first")
        first = git(root, "rev-parse", "HEAD")
        write_records(root, count)
        git(root, "add", ".")
        git(root, "commit", "-qm", "records")
        head = git(root, "rev-parse", "HEAD")
        if unsure is not None:
            unsure(root, first, head)
        assert object_interpretation_stable(root) is (unsure is None)
        with count_git(monkeypatch) as calls, git_fact_scope():
            found = records_at_commit(root, head)
        assert len(found.records) == count and not found.errors
        counts[count] = calls.total
    assert counts[FEW] == counts[MANY], counts


def edit_hook(root: Path, monkeypatch, *args: str) -> str:
    """What the real hook entry answers to an `Edit` of one file: stdout, then exit status."""
    from keepsail.daemon import hook_entry

    payload = {"hook_event_name": "PreToolUse", "session_id": "codex-cost", "cwd": str(root),
               "turn_id": "root", "tool_name": "Edit", "tool_input": {"file_path": "src/db/a.py"}}
    output, status = StringIO(), 0
    with monkeypatch.context() as patch:
        patch.chdir(root)
        patch.setattr("sys.stdin", StringIO(json.dumps(payload)))
        patch.setattr("sys.stdout", output)
        patch.setattr("sys.argv", ["keepsail-hook", *args, "--event", "pre-tool-use"])
        try:
            hook_entry.main()
        except SystemExit as exc:
            status = int(exc.code or 0)
    return f"{output.getvalue()}|{status}"


def bind_codex(w: Workspace) -> tuple[dict, dict]:
    from keepsail.daemon.codex_context_hook import record_prompt, start_session

    identity = {"session_id": "codex-cost", "cwd": str(w.root)}
    startup = start_session(w.root, {**identity, "hook_event_name": "SessionStart",
                                     "source": "startup"}, cli_executable="/tools/keepsail")
    record_prompt(w.root, {**identity, "hook_event_name": "UserPromptSubmit", "turn_id": "root"})
    return identity, w.cli("change", "context", "change-a", "--bind-startup",
                           startup["startup_id"])["data"]


def acquire(w: Workspace, identity: dict, packet: dict) -> None:
    """Return every context page as Codex would, then finalize the acquisition."""
    from keepsail.daemon.codex_context_hook import observe_return
    from keepsail.store.context import entry_command, read_entry

    entry = read_entry(w.root, packet["entry_id"])
    for page in range(1, packet["total_pages"] + 1):
        result = w.runner.invoke(main, [
            "--workspace", str(w.root), "--json", "change", "context", "change-a",
            "--entry", entry["entry_id"], *(["--page", str(page)] if page > 1 else [])])
        assert result.exit_code == 0, result.output
        observe_return(w.root, {
            **identity, "hook_event_name": "PostToolUse", "turn_id": "root", "tool_name": "Bash",
            "tool_use_id": f"page-{page}",
            "tool_input": {"command": entry_command(entry, page=page)},
            "tool_response": {"output": _completed_output(result.stdout, entry, page),
                              "exit_code": 0}})
    w.cli("change", "context", "change-a", "--entry", entry["entry_id"],
          "--finalize-acquisition")


@pytest.mark.parametrize("count", [FEW, MANY])
def test_resume_and_the_edit_hooks_stay_under_their_ceiling(context_workspace, monkeypatch,
                                                            count):
    w = context_workspace
    on_main(w, "records", lambda: write_records(w.root, count))
    with count_git(monkeypatch) as resume:
        result = w.runner.invoke(main, ["--workspace", str(w.root), "change", "resume",
                                        "change-a"])
    assert result.exit_code == 0 and "rule-001" in result.output
    with count_git(monkeypatch) as claude:
        assert edit_hook(w.root, monkeypatch, "--agent", "claude-code") == "|0"
    w.deliver()
    identity, packet = bind_codex(w)
    with count_git(monkeypatch) as denied:
        assert '"permissionDecision": "deny"' in edit_hook(
            w.root, monkeypatch, "--agent", "codex", "--context")
    acquire(w, identity, packet)
    with count_git(monkeypatch) as allowed:
        assert edit_hook(w.root, monkeypatch, "--agent", "codex", "--context") == "|0"
    assert claude.total == 0
    counts = {"resume": resume.total, "denied": denied.total, "allowed": allowed.total}
    assert max(counts.values()) <= CEILING, counts
    assert min(counts.values()) > 0, counts  # the reads were seen at all


def test_the_merge_gate_does_not_grow_with_the_records(tmp_path, monkeypatch):
    counts = {}
    for count in (FEW, MANY):
        root = tmp_path / str(count)
        root.mkdir()
        w = build_gate_workspace(root)
        on_main(w, "records", lambda w=w, count=count: write_records(w.root, count))
        implement(w)
        w.deliver()
        complete(w)
        with count_git(monkeypatch) as calls:
            result = w.runner.invoke(main, ["--workspace", str(root), "attest", "verify",
                                            "--base", "main", "--head", "HEAD"])
        assert result.exit_code == 0, result.output
        counts[count] = calls.total
    assert counts[FEW] == counts[MANY], counts
