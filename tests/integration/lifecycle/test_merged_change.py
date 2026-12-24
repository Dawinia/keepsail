"""A Change merged on the host is reported, with a command that archives it as printed.

Real Git repositories and the installed console scripts. The Change's branch
(``candidate``) never has the Change's name.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from keepsail.core import merged_change
from keepsail.core.approval import resolve_contract_base_ref
from keepsail.core.git_facts import git_fact_scope
from keepsail.core.git_objects import regular_blob_text
from keepsail.core.scope_match import tracked_files_at_commit
from keepsail.daemon.context_hook import merge_hint
from keepsail.gates.next_step import NextStep, next_step
from keepsail.store.context import bind_startup
from tests.integration.lifecycle.policy_repo import OWNER_PROCESS, PolicyRepo, git, v2_policy

SLUG = "delivery"
EXE = ".exe" if os.name == "nt" else ""
BIN = Path(sys.executable).parent
POLICY = v2_policy(plan=OWNER_PROCESS)
RECORD = f".harness/attestations/v4/{SLUG}.jsonl"


def _build(area: Path) -> tuple[PolicyRepo]:
    repo = PolicyRepo(area, POLICY)
    repo.approve(SLUG, OWNER_PROCESS, POLICY)
    _complete(repo, "delivery\n")
    return (repo,)


def _complete(repo: PolicyRepo, content: str) -> None:
    (repo.root / "product.txt").write_text(content, encoding="utf-8")
    repo.commit("implement the change")
    repo.record(SLUG, ["product.txt"])
    repo.ok("done", SLUG)
    repo.attest(SLUG)


@pytest.fixture(autouse=True)
def _no_named_change(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KEEPSAIL_CHANGE_ID", raising=False)
    monkeypatch.setenv("KEEPSAIL_ACTOR", "the-person")


@pytest.fixture
def delivered(tmp_path: Path) -> PolicyRepo:
    """READY_TO_MERGE with a committed delivery record; nothing pushed yet."""
    (repo,) = PolicyRepo.prepared(tmp_path / "dev", "merged-change", _build)
    return repo


def _merge_on_host(repo: PolicyRepo, how: str = "merge", *, branch: str = "main") -> str:
    """Push, merge the way a host does, and return the merging commit. Nothing is fetched."""
    area = repo.root.parent
    origin, host = area / "origin.git", area / "host"
    subprocess.check_call(["git", "init", "-q", "--bare", "-b", branch, str(origin)])
    git(repo.root, "remote", "add", "origin", str(origin))
    git(repo.root, "push", "-q", "origin", f"main:{branch}", "candidate")
    subprocess.check_call(["git", "clone", "-q", str(origin), str(host)])
    git(host, "config", "user.email", "host@example.invalid")
    git(host, "config", "user.name", "host")
    if how == "merge":
        git(host, "merge", "-q", "--no-ff", "-m", "Land it", "origin/candidate")
    else:
        git(host, "merge", "-q", "--squash", "origin/candidate")
        git(host, "commit", "-qm", "Land it (#1)")
    git(host, "push", "-q", "origin", branch)
    return git(host, "rev-parse", "HEAD")


def _later_commit(repo: PolicyRepo) -> None:
    host = repo.root.parent / "host"
    (host / "later.txt").write_text("later\n", encoding="utf-8")
    git(host, "add", "later.txt")
    git(host, "commit", "-qm", "later work")
    git(host, "push", "-q", "origin", "HEAD")


def _run(cwd: Path, exe: str, *args: str, stdin: Any = None,
         **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(BIN / (exe + EXE)), *args], cwd=cwd,
                          input=None if stdin is None else json.dumps(stdin),
                          capture_output=True, text=True, encoding="utf-8",
                          env={**os.environ, **env})


def _hook_payload(repo: PolicyRepo, **more: Any) -> dict[str, Any]:
    return {"hook_event_name": "PreToolUse", "cwd": str(repo.root), "tool_name": "Write",
            "tool_input": {"file_path": str(repo.root / "product.txt")}, **more}


def _context(output: str) -> dict[str, Any]:
    return json.loads(json.loads(output)["hookSpecificOutput"]["additionalContext"])


def _surfaces(repo: PolicyRepo) -> dict[str, str]:
    """What a person or an agent reads at each place; JSON answers are flattened to text."""
    root = repo.root
    cli = str(BIN / ("keepsail" + EXE))
    shown: dict[str, str] = {}
    for name, args in {"status": ["status"], "status slug": ["status", SLUG],
                       "status all": ["status", "--all"], "resume": ["change", "resume"],
                       "resume slug": ["change", "resume", SLUG]}.items():
        result = _run(root, "keepsail", *args)
        assert result.returncode == 0, (name, result.stderr)
        shown[name] = result.stdout
    for name, args in {"json status": ["status"], "json status all": ["status", "--all"],
                       "json status slug": ["status", SLUG]}.items():
        entry = json.loads(_run(root, "keepsail", "--json", *args).stdout)["data"]["changes"][0]
        shown[name + " merged"] = _flat(entry["merged"])
        shown[name + " next"] = str(entry["next"])
    resumed = json.loads(_run(root, "keepsail", "--json", "change", "resume").stdout)["data"]
    shown["json resume"] = _flat(resumed["merged"])

    payload = _hook_payload(repo)
    blocked = _run(root, "keepsail-hook", "--agent", "claude-code", stdin=payload)
    assert blocked.returncode == 2
    shown["gate claude"] = blocked.stderr
    codex = _run(root, "keepsail-hook", "--agent", "codex",
                 stdin={"tool_name": "apply_patch", "tool_input": {"command": "x"}})
    denied = json.loads(codex.stdout)["hookSpecificOutput"]
    assert denied["permissionDecision"] == "deny"
    shown["gate codex"] = denied["permissionDecisionReason"]
    positional = _run(root, "keepsail-hook", "Write", "product.txt")
    assert positional.returncode == 1
    shown["gate positional"] = positional.stderr
    check = ["gate", "check", "pre-tool-use", "--tool", "Write", "--file", "product.txt"]
    checked = _run(root, "keepsail", *check)
    assert checked.returncode != 0
    shown["gate check"] = checked.stdout + checked.stderr
    data = json.loads(_run(root, "keepsail", "--json", *check).stdout)["data"]
    shown["gate check json"] = _strings(data)
    # What the gate allows in this state stays allowed.
    assert _run(root, "keepsail-hook", "Write", f".harness/scratch/{SLUG}/n.md").returncode == 0

    start = {"hook_event_name": "SessionStart", "source": "startup", "cwd": str(root)}
    context = ["--context", "--cli", cli]
    started = _run(root, "keepsail-hook", "--agent", "claude-code", *context,
                   "--event", "session-start", stdin={**start, "session_id": "claude-session"},
                   KEEPSAIL_CHANGE_ID=SLUG)
    shown["claude context start"] = _strings(_context(started.stdout))
    gated = _run(root, "keepsail-hook", "--agent", "claude-code", *context,
                 stdin={**payload, "session_id": "claude-session"}, KEEPSAIL_CHANGE_ID=SLUG)
    assert gated.returncode == 2
    shown["gate claude context"] = gated.stderr
    unbound = _run(root, "keepsail-hook", "--agent", "claude-code", *context,
                   "--event", "session-start", stdin={**start, "session_id": "unbound"})
    text = json.loads(unbound.stdout)["hookSpecificOutput"]["additionalContext"]
    shown["claude context start, no change named"] = _strings(json.loads(text.splitlines()[-1])) \
        if "on-merge" in text else text

    identity = {"cwd": str(root), "session_id": "codex-session"}
    hook = ["--agent", "codex", *context, "--event"]
    started = _run(root, "keepsail-hook", *hook, "session-start", stdin={**start, **identity})
    hint = _context(started.stdout)
    shown["codex context start"] = _strings(hint)
    _run(root, "keepsail-hook", *hook, "user-prompt-submit",
         stdin={**identity, "hook_event_name": "UserPromptSubmit", "turn_id": "t"})
    bind_startup(root, SLUG, hint["startup_id"])
    gated = _run(root, "keepsail-hook", *hook, "pre-tool-use",
                 stdin={**payload, **identity, "turn_id": "t"})
    denied = json.loads(gated.stdout)["hookSpecificOutput"]
    assert denied["permissionDecision"] == "deny"
    shown["gate codex context"] = denied["permissionDecisionReason"]
    return shown


def _flat(details: dict[str, Any] | None) -> str:
    return "" if details is None else _strings(details)


def _strings(value: Any) -> str:
    """Every string in VALUE, one per line."""
    if isinstance(value, dict):
        return "\n".join(_strings(item) for item in value.values())
    if isinstance(value, list):
        return "\n".join(_strings(item) for item in value)
    return value if isinstance(value, str) else ""


def _commands(text: str) -> list[str]:
    """The archive commands in TEXT, exactly as printed."""
    return [line for line in text.splitlines() if " on-merge " in line]


def _log(repo: PolicyRepo, change: str = SLUG) -> bytes:
    return (repo.harness / "changes" / change / "events.jsonl").read_bytes()


def _path_without_keepsail() -> str:
    """Git and the system's own tools; the command must not need more."""
    git_program = shutil.which("git")
    assert git_program
    directories = [str(Path(git_program).parent)]
    directories += ([str(Path(os.environ["SystemRoot"]) / "System32")] if os.name == "nt"
                    else ["/usr/bin", "/bin"])
    path = os.pathsep.join(directories)
    assert shutil.which("keepsail", path=path) is None
    return path


def _bash() -> str:
    if os.name != "nt":
        return "/bin/sh"
    git_program = shutil.which("git")
    for directory in Path(git_program).resolve().parents if git_program else ():
        if (directory / "bin/bash.exe").is_file():
            return str(directory / "bin/bash.exe")
    pytest.skip("needs Git Bash")


def _run_as_printed(command: str, cwd: Path, shell: list[str]) -> None:
    result = subprocess.run([*shell, command], cwd=cwd, capture_output=True, text=True,
                            encoding="utf-8",
                            env={**os.environ, "PATH": _path_without_keepsail()})
    assert result.returncode == 0, (command, result.stdout, result.stderr)


def _assert_archived(repo: PolicyRepo, merged: str) -> None:
    last = json.loads(_log(repo).splitlines()[-1])
    assert last["type"] == "merged"
    assert last["payload"]["merge_commit_sha"] == merged
    assert last["actor"] == {"type": "human", "identifier": "the-person"}
    assert repo.state(SLUG).current_state == "ARCHIVED"


@pytest.mark.parametrize("how", ["merge", "squash"])
def test_every_place_names_the_commit_and_a_command_that_archives(
    delivered: PolicyRepo, tmp_path: Path, how: str,
) -> None:
    merged = _merge_on_host(delivered, how)
    before = _log(delivered)
    for name, text in _surfaces(delivered).items():  # merged, but not fetched yet
        assert "on-merge" not in text and merged not in text, (name, text)

    git(delivered.root, "fetch", "-q", "origin")
    shown = _surfaces(delivered)
    commands = {name: _commands(text) for name, text in shown.items()}
    assert {name for name, found in commands.items() if len(found) != 1} == set(), shown
    assert len({found[0] for found in commands.values()}) == 1, commands
    for name, text in shown.items():
        assert merged in text, name
        assert "Open/merge the PR" not in text, name

    # Later work on the target branch does not move the answer, nor does losing the remote.
    _later_commit(delivered)
    git(delivered.root, "fetch", "-q", "origin")
    (tmp_path / "origin.git").rename(tmp_path / "gone.git")
    [command] = _commands(_run(delivered.root, "keepsail", "status").stdout)
    assert command == commands["status"][0]
    assert _log(delivered) == before, "a read command wrote an event"

    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    records, kept = delivered.harness / "changes", tmp_path / "kept"
    shutil.copytree(records, kept)
    for name, [printed] in commands.items():
        shutil.rmtree(records)
        shutil.copytree(kept, records)
        assert _log(delivered) == before, name
        _run_as_printed(printed, elsewhere, [_bash(), "-c"])
        _assert_archived(delivered, merged)
    assert "on-merge" not in _run(delivered.root, "keepsail", "status", "--all").stdout


def test_the_command_survives_a_path_with_spaces(tmp_path: Path) -> None:
    (repo,) = PolicyRepo.prepared(tmp_path / "my project's copy", "merged-change", _build)
    merged = _merge_on_host(repo)
    git(repo.root, "fetch", "-q", "origin")
    [command] = _commands(_run(repo.root, "keepsail", "status").stdout)
    _run_as_printed(command, tmp_path, [_bash(), "-c"])
    _assert_archived(repo, merged)


def test_the_command_names_the_running_installation_not_another_one(
    delivered: PolicyRepo, tmp_path: Path,
) -> None:
    """Started through the interpreter, keepsail cannot tell whose script lies in the scripts
    directory or on PATH, so the command starts the same interpreter. It must also work
    where a ``keepsail`` package of someone else lies in the current directory."""
    merged = _merge_on_host(delivered)
    git(delivered.root, "fetch", "-q", "origin")
    shown = subprocess.run(
        [sys.executable, "-c", "from keepsail.cli import main; main()", "status"],
        cwd=delivered.root, capture_output=True, text=True, encoding="utf-8", check=True).stdout
    [command] = _commands(shown)
    assert Path(sys.executable).as_posix() in command
    decoy = tmp_path / "decoy/keepsail"
    decoy.mkdir(parents=True)
    (decoy / "__init__.py").write_text("raise SystemExit('the wrong keepsail')\n",
                                       encoding="utf-8")
    _run_as_printed(command, decoy.parent, [_bash(), "-c"])
    _assert_archived(delivered, merged)


@pytest.mark.parametrize("name", ["keepsail", "keepsail-hook"])
def test_the_script_beside_the_running_one_is_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str,
) -> None:
    """A second installation, such as a per-user one, prints its own script."""
    scripts = tmp_path / "user-scripts"
    scripts.mkdir()
    for script in ("keepsail", "keepsail-hook"):
        (scripts / (script + EXE)).write_text("", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", [str(scripts / (name + EXE))])
    command = merged_change.archive_command(tmp_path, SLUG, "a" * 40)
    assert (scripts / ("keepsail" + EXE)).resolve().as_posix() in command
    assert str(BIN) not in command and BIN.as_posix() not in command


@pytest.mark.skipif(os.name != "nt", reason="PowerShell on Windows")
def test_the_command_runs_in_powershell(delivered: PolicyRepo, tmp_path: Path) -> None:
    if " " in str(tmp_path) or " " in str(BIN):
        pytest.skip("only promised without spaces")
    powershell = shutil.which("powershell")
    assert powershell
    merged = _merge_on_host(delivered)
    git(delivered.root, "fetch", "-q", "origin")
    [command] = _commands(_run(delivered.root, "keepsail", "status").stdout)
    _run_as_printed(command, tmp_path, [powershell, "-NoProfile", "-Command"])
    _assert_archived(delivered, merged)


def test_a_default_branch_with_another_name(delivered: PolicyRepo) -> None:
    merged = _merge_on_host(delivered, "squash", branch="trunk")
    _later_commit(delivered)
    git(delivered.root, "fetch", "-q", "origin")
    git(delivered.root, "remote", "set-head", "origin", "trunk")
    finding = merged_change.find_merge(delivered.root, delivered.state(SLUG))
    assert finding is not None and finding.commit == merged
    assert finding.target == "the default branch of origin"


def test_without_a_remote_the_target_is_the_local_main_and_is_named(
    delivered: PolicyRepo,
) -> None:
    root = delivered.root
    assert "on-merge" not in _run(root, "keepsail", "status").stdout
    git(root, "switch", "-q", "main")
    git(root, "merge", "-q", "--no-ff", "-m", "Land it", "candidate")
    text = _run(root, "keepsail", "status").stdout
    assert f"{SLUG} is merged into main (" in text and git(root, "rev-parse", "HEAD") in text


def test_the_commit_shown_is_the_last_one_that_changed_the_record(delivered: PolicyRepo) -> None:
    """Normally the merge; a later change to the record moves it, and nothing else."""
    merged = _merge_on_host(delivered)
    host = delivered.root.parent / "host"
    git(host, "update-index", "--chmod=+x", RECORD)
    git(host, "commit", "-qm", "touch the record")
    git(host, "push", "-q", "origin", "HEAD")
    git(delivered.root, "fetch", "-q", "origin")
    finding = merged_change.find_merge(delivered.root, delivered.state(SLUG))
    assert finding is not None and finding.commit == git(host, "rev-parse", "HEAD") != merged


def test_a_record_only_on_the_changes_own_branch_is_not_a_merge(delivered: PolicyRepo) -> None:
    git(delivered.root, "update-ref", "refs/remotes/origin/candidate", "HEAD")
    git(delivered.root, "update-ref", "refs/remotes/origin/main", delivered.base)
    assert merged_change.find_merge(delivered.root, delivered.state(SLUG)) is None


@pytest.mark.parametrize("how", ["merge", "squash"])
def test_a_change_completed_again_before_the_merge_is_found(
    delivered: PolicyRepo, how: str,
) -> None:
    delivered.ok("implementation", "reopen", SLUG, "--reason", "one more fix")
    _complete(delivered, "fixed\n")
    merged = _merge_on_host(delivered, how)
    git(delivered.root, "fetch", "-q", "origin")
    finding = merged_change.find_merge(delivered.root, delivered.state(SLUG))
    assert finding is not None and finding.commit == merged


def test_a_change_completed_again_after_a_rejected_review_is_found(tmp_path: Path) -> None:
    policy = v2_policy(plan=OWNER_PROCESS, code_review="full")
    repo = PolicyRepo(tmp_path / "dev", policy)
    repo.approve(SLUG, OWNER_PROCESS, policy)
    (repo.root / "product.txt").write_text("first\n", encoding="utf-8")
    repo.commit("implement the change")
    repo.record(SLUG, ["product.txt"])
    repo.ok("done", SLUG)
    subject = repo.state(SLUG).current_code_subject["subject_id"]
    repo.ok("review", "import", SLUG, "--evidence", "-", data=repo.evidence(
        SLUG, "code", subject, OWNER_PROCESS, policy, evidence_id="rejected", decision="reject"))
    assert repo.state(SLUG).current_state == "CODE_REVIEW_REJECTED"
    repo.ok("implementation", "reopen", SLUG, "--reason", "fix the finding")
    (repo.root / "product.txt").write_text("fixed\n", encoding="utf-8")
    repo.commit("fix the finding")
    repo.record(SLUG, ["product.txt"])
    repo.ok("done", SLUG)
    repo.code_review(SLUG, OWNER_PROCESS, policy)
    repo.attest(SLUG)
    merged = _merge_on_host(repo)
    git(repo.root, "fetch", "-q", "origin")
    finding = merged_change.find_merge(repo.root, repo.state(SLUG))
    assert finding is not None and finding.commit == merged


@pytest.mark.parametrize(("how", "content"), [
    ("merge", "fixed\n"), ("squash", "fixed\n"),
    # After a merge commit the same content leaves nothing to complete.
    ("squash", "delivery\n"),
])
def test_a_later_completion_is_not_taken_for_the_merged_one(
    delivered: PolicyRepo, how: str, content: str,
) -> None:
    _merge_on_host(delivered, how)
    git(delivered.root, "fetch", "-q", "origin")
    assert "on-merge" in _run(delivered.root, "keepsail", "status").stdout
    delivered.ok("implementation", "reopen", SLUG, "--reason", "one more fix")
    assert "on-merge" not in _run(delivered.root, "keepsail", "status").stdout
    (delivered.root / "product.txt").write_text(content, encoding="utf-8")
    delivered.commit("one more fix")
    delivered.record(SLUG, ["product.txt"])
    delivered.ok("done", SLUG)
    assert delivered.state(SLUG).current_state == "READY_TO_MERGE"
    assert merged_change.find_merge(delivered.root, delivered.state(SLUG)) is None
    assert "on-merge" not in _run(delivered.root, "keepsail", "status").stdout


def test_a_shallow_history_gives_the_reason_instead_of_a_guess(delivered: PolicyRepo) -> None:
    merged = _merge_on_host(delivered)
    _later_commit(delivered)
    origin = (delivered.root.parent / "origin.git").as_uri()
    git(delivered.root, "remote", "set-url", "origin", origin)
    git(delivered.root, "fetch", "-q", "--depth", "1", "origin")
    status = _run(delivered.root, "keepsail", "status")
    assert status.returncode == 0, status.stderr
    assert "on-merge" not in status.stdout
    assert "whether it was merged cannot be told" in status.stdout
    assert "git fetch --unshallow" in status.stdout
    [entry] = json.loads(_run(delivered.root, "keepsail", "--json", "status").stdout)[
        "data"]["changes"]
    assert entry["merged"]["commit"] is None and entry["merged"]["reason"]
    git(delivered.root, "fetch", "-q", "--unshallow", "origin")
    assert merged in _run(delivered.root, "keepsail", "status").stdout


def test_git_trouble_changes_neither_the_gate_nor_the_reads(delivered: PolicyRepo) -> None:
    _merge_on_host(delivered)
    git(delivered.root, "fetch", "-q", "origin")
    record = git(delivered.root, "rev-parse",
                 f"origin/main:.harness/attestations/v4/{SLUG}.jsonl")
    before = _log(delivered)
    lost = delivered.root / ".git/objects" / record[:2] / record[2:]
    lost.chmod(0o600)
    lost.unlink()
    shown = _surfaces(delivered)  # every read command succeeds and every gate call blocks
    assert {name for name, text in shown.items() if "on-merge" in text} == set(), shown
    assert "whether it was merged cannot be told" in shown["status"]
    assert _log(delivered) == before


def test_the_next_change_does_not_hide_the_merged_one(delivered: PolicyRepo) -> None:
    merged = _merge_on_host(delivered)
    git(delivered.root, "fetch", "-q", "origin")
    delivered.ok("change", "start", "next-work", "--framework", "plain")
    root = delivered.root
    for args in (["status"], ["change", "resume"]):
        text = _run(root, "keepsail", *args).stdout
        assert "next-work" in text and merged in text and len(_commands(text)) == 1, text
        data = json.loads(_run(root, "keepsail", "--json", *args).stdout)["data"]
        assert [other["commit"] for other in data["other_merged"]] == [merged]
        named = _run(root, "keepsail", *args, KEEPSAIL_CHANGE_ID="next-work").stdout
        assert "next-work" in named and "on-merge" not in named, named


@pytest.mark.parametrize("through_a_tag", [False, True])
def test_only_local_git_reads_are_used(
    delivered: PolicyRepo, monkeypatch: pytest.MonkeyPatch, through_a_tag: bool,
) -> None:
    merged = _merge_on_host(delivered)
    git(delivered.root, "fetch", "-q", "origin")
    if through_a_tag:
        git(delivered.root, "tag", "-a", "-m", "tagged", "tagged", "origin/main")
        git(delivered.root, "update-ref", "refs/remotes/origin/main",
            git(delivered.root, "rev-parse", "refs/tags/tagged"))
    monkeypatch.delenv("GIT_NO_LAZY_FETCH", raising=False)
    monkeypatch.setenv("GIT_NO_REPLACE_OBJECTS", "as the caller set it")
    state = delivered.state(SLUG)
    used: set[str] = set()
    original = subprocess.Popen.__init__

    def spy(self: Any, args: Any, *rest: Any, **options: Any) -> None:
        assert args[0] == "git", args
        env = options.get("env") or os.environ
        assert env["GIT_NO_LAZY_FETCH"] == env["GIT_NO_REPLACE_OBJECTS"] == "1", args
        used.add(args[1])
        original(self, args, *rest, **options)

    monkeypatch.setattr(subprocess.Popen, "__init__", spy)
    finding = merged_change.find_merge(delivered.root, state)
    assert finding is not None and finding.commit == merged
    assert used <= {"cat-file", "for-each-ref", "ls-tree", "rev-list", "rev-parse",
                    "symbolic-ref"}, used
    assert "GIT_NO_LAZY_FETCH" not in os.environ
    assert os.environ["GIT_NO_REPLACE_OBJECTS"] == "as the caller set it"


def _object(root: Path, name: str) -> str:
    return git(root, "rev-parse", name)


@pytest.mark.parametrize("base", ["", "refs/other-replacements/"])
@pytest.mark.parametrize("what", ["^{commit}", "^{tree}"])
def test_a_replacement_does_not_make_a_merge(
    delivered: PolicyRepo, monkeypatch: pytest.MonkeyPatch, what: str, base: str,
) -> None:
    """The target branch does not hold the delivery; a local replacement says it does."""
    root = delivered.root
    git(root, "update-ref", "refs/remotes/origin/main", delivered.base)
    if base:
        monkeypatch.setenv("GIT_REPLACE_REF_BASE", base)
    git(root, "replace", _object(root, "origin/main" + what), _object(root, "candidate" + what))
    assert git(root, "ls-tree", "origin/main", "--", RECORD), "the replacement is not in force"
    assert merged_change.find_merge(root, delivered.state(SLUG)) is None
    assert "on-merge" not in _run(root, "keepsail", "status").stdout


@pytest.mark.parametrize("detect_first", [False, True])
def test_detection_shares_no_interpretation_with_the_rest_of_the_operation(
    delivered: PolicyRepo, detect_first: bool,
) -> None:
    """Other readers in the same operation follow replacements, detection does not:
    neither may hand the other what it read, through the facts kept for the operation or
    through the one `git cat-file --batch` process."""
    root = delivered.root
    merged = _merge_on_host(delivered)
    git(root, "fetch", "-q", "origin")
    (root.parent / "other").write_bytes(b"not a record\n")
    other = git(root, "hash-object", "-w", str(root.parent / "other"))
    git(root, "replace", _object(root, f"{merged}:{RECORD}"), other)
    git(root, "replace", _object(root, "candidate^{commit}"), delivered.base)
    state = delivered.state(SLUG)

    def others() -> tuple[object, ...]:
        return (regular_blob_text(root, merged, RECORD),
                tracked_files_at_commit(root, merged),
                tracked_files_at_commit(root, _object(root, "candidate")),
                resolve_contract_base_ref(root))

    alone = others()
    assert alone[0] == "not a record\n" and RECORD not in alone[2]
    with git_fact_scope() as facts:
        if detect_first:
            found = merged_change.find_merge(root, state)
            assert found is not None and found.commit == merged
            assert facts._resource is None and len(facts) == 0
        assert others() == alone
        found = merged_change.find_merge(root, state)
        assert found is not None and found.commit == merged
        assert others() == alone


def test_a_settled_answer_is_reused_until_what_it_depends_on_changes(
    delivered: PolicyRepo, monkeypatch: pytest.MonkeyPatch,
) -> None:
    looked: list[str] = []
    look = merged_change._look

    def counted(root: Path, change_id: str, completion: str, tip: str) -> str | None:
        looked.append(tip)
        return look(root, change_id, completion, tip)

    monkeypatch.setattr(merged_change, "_look", counted)
    state = delivered.state(SLUG)

    def commit() -> str | None:
        step = next_step(delivered.root, state)
        return step.merged["commit"] if step.merged else None

    assert [commit(), commit()] == [None, None] and len(looked) == 1  # not merged yet
    merged = _merge_on_host(delivered)
    git(delivered.root, "fetch", "-q", "origin")
    assert [commit(), commit()] == [merged, merged] and len(looked) == 2
    _later_commit(delivered)
    git(delivered.root, "fetch", "-q", "origin")
    assert [commit(), commit()] == [merged, merged] and len(looked) == 3

    kept = delivered.harness / "changes" / SLUG / "merge.json"
    whole = kept.read_text(encoding="utf-8")
    for damaged in ("", "{", "[]", whole.replace(merged, "0" * len(merged)),
                    whole.replace("merge-result/v1", "merge-result/v0")):
        kept.write_text(damaged, encoding="utf-8")
        before = len(looked)
        assert commit() == merged and len(looked) == before + 1, damaged
    before = len(looked)
    git(delivered.root, "replace", merged, "origin/main")  # ids no longer have a fixed meaning
    assert [commit(), commit()] == [merged, merged] and len(looked) == before + 2
    git(delivered.root, "replace", "-d", merged)
    state.completion_event_id = "another-completion"
    assert commit() is None


def test_a_session_start_names_five_merged_changes_and_counts_the_rest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    steps = [NextStep("text", {"change_id": str(number), "commit": "c"}) for number in range(7)]
    monkeypatch.setattr("keepsail.gates.next_step.merged_changes", lambda root: steps)
    hint = merge_hint(tmp_path)
    assert [found["change_id"] for found in hint["merged_not_archived"]] == list("01234")
    assert hint["merged_not_shown"].startswith("2 more")


def test_only_the_next_step_query_looks_for_a_merge() -> None:
    """Every surface asks ``gates.next_step``, so none can miss or reword the answer."""
    source = Path(merged_change.__file__).parents[1]
    users = {path.relative_to(source).as_posix() for path in source.rglob("*.py")
             if re.search(r"\b(find_merge|merged_change)\b", path.read_text(encoding="utf-8"))}
    assert users == {"core/merged_change.py", "gates/next_step.py"}
