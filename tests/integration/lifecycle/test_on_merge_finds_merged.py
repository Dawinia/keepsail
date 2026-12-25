"""`keepsail on-merge` without `--commit` finds what was merged and archives it.

Real Git repositories and the installed console script. No branch has its Change's name.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sysconfig
from pathlib import Path

import pytest

from tests.integration.lifecycle.policy_repo import OWNER_PROCESS, PolicyRepo, git, v2_policy
from tests.integration.lifecycle.test_knowledge_gate import (
    build_gate_workspace,
    complete,
    implement,
)
from tests.unit.core.test_knowledge import version, write_record

SLUG, OTHER = "first-change", "second-change"
POLICY = v2_policy(plan=OWNER_PROCESS)
KEEPSAIL = Path(sysconfig.get_path("scripts")) / ("keepsail.exe" if os.name == "nt" else "keepsail")


@pytest.fixture(autouse=True)
def _own_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KEEPSAIL_CHANGE_ID", raising=False)
    monkeypatch.setenv("KEEPSAIL_ACTOR", "the-person")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)


def _complete(repo: PolicyRepo, change: str, file: str) -> None:
    repo.approve(change, OWNER_PROCESS, POLICY)
    (repo.root / file).write_text("delivery\n", encoding="utf-8")
    repo.commit("implement the change")
    repo.record(change, [file])
    repo.ok("done", change)
    repo.attest(change)


def _build(area: Path) -> tuple[PolicyRepo]:
    repo = PolicyRepo(area, POLICY)
    _complete(repo, SLUG, "product.txt")
    git(repo.root, "switch", "-qc", "second", "main")
    _complete(repo, OTHER, "other.txt")
    git(repo.root, "switch", "-q", "candidate")
    return (repo,)


@pytest.fixture
def repo(tmp_path: Path) -> PolicyRepo:
    """Two READY_TO_MERGE Changes on two pushed branches; none is merged."""
    (repo,) = PolicyRepo.prepared(tmp_path / "dev", "on-merge-finds-merged", _build)
    _publish(repo.root, "candidate", "second")
    return repo


def _publish(root: Path, *branches: str) -> None:
    origin, host = root.parent / "origin.git", root.parent / "host"
    subprocess.check_call(["git", "init", "-q", "--bare", "-b", "main", str(origin)])
    git(root, "remote", "add", "origin", origin.as_uri())
    git(root, "push", "-q", "origin", "main", *branches)
    git(root, "fetch", "-q", "origin")
    subprocess.check_call(["git", "clone", "-q", "-c", "core.autocrlf=false", str(origin),
                           str(host)])
    git(host, "config", "user.email", "host@example.invalid")
    git(host, "config", "user.name", "host")


def _merge_on_host(root: Path, branch: str = "candidate", *, how: str = "merge") -> str:
    """Merge into the host's current branch the way a host does and return the commit that
    brings the record. Nothing is fetched."""
    host = root.parent / "host"
    git(host, "fetch", "-q", "origin")
    if how == "merge":
        git(host, "merge", "-q", "--no-ff", "-m", "Land it", f"origin/{branch}")
    elif how == "squash":
        git(host, "merge", "-q", "--squash", f"origin/{branch}")
        git(host, "commit", "-qm", "Land it (#1)")
    else:
        git(host, "cherry-pick", f"HEAD..origin/{branch}")
    return _push_host(root)


def _push_host(root: Path) -> str:
    host = root.parent / "host"
    git(host, "push", "-q", "origin", "HEAD")
    return git(host, "rev-parse", "HEAD")


def _later_work_on_host(root: Path) -> None:
    host = root.parent / "host"
    (host / "later.txt").write_text("later\n", encoding="utf-8")
    git(host, "add", "later.txt")
    git(host, "commit", "-qm", "later work")
    _push_host(root)


def _run(root: Path, *args: str, code: int = 0) -> str:
    result = subprocess.run([str(KEEPSAIL), *args], cwd=root, capture_output=True, text=True,
                            encoding="utf-8")
    said = result.stdout + result.stderr
    print(f"$ keepsail {' '.join(args)}   -> exit {result.returncode}\n{said}")
    assert result.returncode == code, said
    return said


def _log(root: Path, change: str) -> bytes:
    return (root / ".harness/changes" / change / "events.jsonl").read_bytes()


def _state(root: Path, change: str) -> str:
    result = subprocess.run([str(KEEPSAIL), "--json", "status", change], cwd=root,
                            capture_output=True, text=True, encoding="utf-8", check=True)
    state = str(json.loads(result.stdout)["data"]["changes"][0]["current_state"])
    print(f"  state of {change}: {state}")
    return state


HUMAN = {"type": "human", "identifier": "the-person"}


def _assert_archived(root: Path, change: str, commit: str, actor: dict[str, str] = HUMAN) -> None:
    last = json.loads(_log(root, change).splitlines()[-1])
    assert last["type"] == "merged" and last["payload"] == {"merge_commit_sha": commit}
    assert last["actor"] == actor
    assert _state(root, change) == "ARCHIVED"


def _run_the_named_command(root: Path, said: str, values: dict[str, str]) -> str:
    """Run the `keepsail ...` command that SAID names, with its placeholders filled in."""
    [command] = re.findall(r"`keepsail ((?:on-merge --commit|knowledge deliver) [^`]+)`", said)
    for placeholder, value in values.items():
        assert placeholder in command
        command = command.replace(placeholder, shlex.quote(value))
    return _run(root, *shlex.split(command))


@pytest.mark.parametrize("how", ["merge", "squash", "rebase"])
def test_a_merged_change_is_archived_once_fetched(repo: PolicyRepo, how: str) -> None:
    root = repo.root
    merged = _merge_on_host(root, how=how)
    _later_work_on_host(root)

    before = _log(root, SLUG), _log(root, OTHER)
    assert "`keepsail on-merge`" in _run(root, "status", SLUG)
    said = _run(root, "on-merge")
    assert said.count("origin/main") == said.count("git fetch") == 2
    assert f"keepsail on-merge --commit <sha> --change {SLUG}" in said
    assert (_log(root, SLUG), _log(root, OTHER)) == before

    git(root, "fetch", "-q", "origin")
    said = _run(root, "on-merge")
    assert f"archived {SLUG}, merged into origin/main ({merged})" in said
    assert f"{OTHER} is left as it is" in said
    _assert_archived(root, SLUG, merged)
    assert _log(root, OTHER) == before[1]
    assert SLUG not in _run(root, "on-merge")


def test_two_merged_changes_are_archived_at_once(repo: PolicyRepo) -> None:
    first = _merge_on_host(repo.root)
    second = _merge_on_host(repo.root, "second", how="squash")
    git(repo.root, "fetch", "-q", "origin")
    data = json.loads(_run(repo.root, "--json", "on-merge"))["data"]
    assert data == {"target_branch": "origin/main", "changes": [
        {"change_id": SLUG, "result": "archived", "commit_sha": first, "reason": None},
        {"change_id": OTHER, "result": "archived", "commit_sha": second, "reason": None}]}
    _assert_archived(repo.root, SLUG, first)
    _assert_archived(repo.root, OTHER, second)
    assert "no Change here is READY_TO_MERGE" in _run(repo.root, "on-merge")


def test_only_the_named_change(repo: PolicyRepo) -> None:
    _merge_on_host(repo.root)
    second = _merge_on_host(repo.root, "second")
    git(repo.root, "fetch", "-q", "origin")
    before = _log(repo.root, SLUG)
    _run(repo.root, "on-merge", "--change", OTHER)
    _assert_archived(repo.root, OTHER, second)
    assert _log(repo.root, SLUG) == before
    assert "it is ARCHIVED" in _run(repo.root, "on-merge", "--change", OTHER, code=1)
    assert "no such Change" in _run(repo.root, "on-merge", "--change", "nothing-here", code=1)
    assert "invalid change_id" in _run(repo.root, "on-merge", "--change", "a/b", code=1)


def test_a_record_on_the_change_branch_only_is_not_a_merge(repo: PolicyRepo) -> None:
    before = _log(repo.root, SLUG)
    assert git(repo.root, "ls-tree", "-r", "--name-only", "HEAD", ".harness/attestations")
    assert "left as it is" in _run(repo.root, "on-merge", "--change", SLUG)
    assert _log(repo.root, SLUG) == before and _state(repo.root, SLUG) == "READY_TO_MERGE"


def test_a_change_reopened_after_the_merge_is_not_archived(repo: PolicyRepo) -> None:
    _merge_on_host(repo.root)
    git(repo.root, "fetch", "-q", "origin")
    repo.ok("implementation", "reopen", SLUG, "--reason", "more work")
    before = _log(repo.root, SLUG)
    assert SLUG not in _run(repo.root, "on-merge")
    assert "IMPLEMENTATION_IN_PROGRESS" in _run(repo.root, "on-merge", "--change", SLUG, code=1)
    assert _log(repo.root, SLUG) == before


def test_a_change_completed_again_and_then_merged_is_archived(repo: PolicyRepo) -> None:
    repo.ok("implementation", "reopen", SLUG, "--reason", "a finding")
    (repo.root / "product.txt").write_text("better\n", encoding="utf-8")
    repo.commit("fold in the finding")
    repo.record(SLUG, ["product.txt"])
    repo.ok("done", SLUG)
    repo.attest(SLUG)
    git(repo.root, "push", "-q", "origin", "candidate")
    merged = _merge_on_host(repo.root)
    git(repo.root, "fetch", "-q", "origin")
    _run(repo.root, "on-merge")
    _assert_archived(repo.root, SLUG, merged)


def _write_the_record_again(repo: PolicyRepo) -> bytes:
    """Another record of the same completion, in the work tree only."""
    path = f".harness/attestations/v4/{SLUG}.jsonl"
    first = (repo.root / path).read_bytes()
    completions = repo.state(SLUG).event_counts["implementation_complete"]
    repo.ok("verify", SLUG)
    repo.ok("attest", "write", SLUG)
    again = (repo.root / path).read_bytes()
    assert again != first
    assert repo.state(SLUG).event_counts["implementation_complete"] == completions
    return again


def test_a_record_written_again_for_the_same_completion_is_the_same_delivery(
        repo: PolicyRepo) -> None:
    merged = _merge_on_host(repo.root)
    _write_the_record_again(repo)
    git(repo.root, "fetch", "-q", "origin")
    _run(repo.root, "on-merge", "--change", SLUG)
    _assert_archived(repo.root, SLUG, merged)


def test_the_latest_commit_that_changed_the_record_is_named(repo: PolicyRepo) -> None:
    host = repo.root.parent / "host"
    _merge_on_host(repo.root)
    (host / f".harness/attestations/v4/{SLUG}.jsonl").write_bytes(_write_the_record_again(repo))
    git(host, "commit", "-qam", "another record of the same delivery")
    changed = _push_host(repo.root)
    _later_work_on_host(repo.root)
    git(repo.root, "fetch", "-q", "origin")
    _run(repo.root, "on-merge", "--change", SLUG)
    _assert_archived(repo.root, SLUG, changed)


def test_only_the_target_branch_counts(repo: PolicyRepo) -> None:
    """SLUG reaches only the release branch, OTHER only the target branch."""
    root, host = repo.root, repo.root.parent / "host"
    git(host, "switch", "-qc", "release")
    released = _merge_on_host(root)
    git(host, "switch", "-q", "main")
    delivered = _merge_on_host(root, "second")
    git(root, "fetch", "-q", "origin")
    assert git(root, "ls-tree", "-r", "--name-only", "origin/release", ".harness/attestations")
    before = _log(root, SLUG)
    said = _run(root, "on-merge")
    assert f"{SLUG} is left as it is: its delivery is not on origin/main" in said
    assert _log(root, SLUG) == before
    _assert_archived(root, OTHER, delivered)
    _run_the_named_command(root, said, {"<sha>": released})
    _assert_archived(root, SLUG, released, {"type": "ci", "identifier": "on-merge"})


def test_a_checkout_without_the_log_cannot_archive(repo: PolicyRepo) -> None:
    """What the bundled workflow's job runs, in a checkout as CI has it."""
    merged = _merge_on_host(repo.root)
    host = repo.root.parent / "host"
    assert not (host / ".harness/changes").exists()
    assert "illegal as first event" in _run(host, "on-merge", "--commit", merged,
                                            "--change", SLUG, code=1)
    assert "no Change here is READY_TO_MERGE" in _run(host, "on-merge")


def test_the_same_content_completed_again_is_another_delivery(repo: PolicyRepo) -> None:
    first = repo.state(SLUG).current_code_subject["subject_id"]
    repo.ok("implementation", "reopen", SLUG, "--reason", "again")
    repo.record(SLUG, ["product.txt"])
    repo.ok("done", SLUG)
    assert repo.state(SLUG).current_code_subject["subject_id"] == first
    _merge_on_host(repo.root)
    git(repo.root, "fetch", "-q", "origin")
    before = _log(repo.root, SLUG)
    assert f"{SLUG} is left as it is" in _run(repo.root, "on-merge")
    assert _log(repo.root, SLUG) == before and _state(repo.root, SLUG) == "READY_TO_MERGE"


def test_what_cannot_be_told_is_refused_and_does_not_stop_the_others(repo: PolicyRepo) -> None:
    root = repo.root
    _merge_on_host(root)
    second = _merge_on_host(root, "second")
    git(root, "fetch", "-q", "origin")
    blob = git(root, "rev-parse", f"origin/main:.harness/attestations/v4/{SLUG}.jsonl")
    stored = root / ".git/objects" / blob[:2] / blob[2:]
    stored.chmod(0o666)
    stored.unlink()
    before = _log(root, SLUG)
    said = _run(root, "on-merge", code=1)
    assert f"{SLUG}: cannot tell whether it is merged" in said
    assert _log(root, SLUG) == before
    _assert_archived(root, OTHER, second)


def test_a_shallow_clone_cannot_tell(repo: PolicyRepo, tmp_path: Path) -> None:
    _merge_on_host(repo.root)
    shallow = tmp_path / "shallow"
    git(tmp_path, "clone", "-q", "--depth", "1", (tmp_path / "origin.git").as_uri(), str(shallow))
    (shallow / ".harness/changes").parent.mkdir(exist_ok=True)
    (repo.root / ".harness/changes").rename(shallow / ".harness/changes")
    before = _log(shallow, SLUG)
    assert "--unshallow" in _run(shallow, "on-merge", "--change", SLUG, code=1)
    assert _log(shallow, SLUG) == before
    git(shallow, "fetch", "-q", "--unshallow")
    assert "archived" in _run(shallow, "on-merge", "--change", SLUG)


def test_an_unreadable_log_does_not_stop_the_others(repo: PolicyRepo) -> None:
    second = _merge_on_host(repo.root, "second")
    git(repo.root, "fetch", "-q", "origin")
    log = repo.root / ".harness/changes" / SLUG / "events.jsonl"
    log.write_bytes(log.read_bytes() + b"\xff\n")
    assert f"{SLUG}: " in _run(repo.root, "on-merge", code=1)
    _assert_archived(repo.root, OTHER, second)


def test_a_record_recognized_after_the_delivery_is_delivered_first(tmp_path: Path) -> None:
    root = tmp_path / "dev"
    root.mkdir()
    w = build_gate_workspace(root)
    implement(w)
    w.deliver()
    complete(w)
    _publish(root, git(root, "branch", "--show-current"))
    merged = _merge_on_host(root, git(root, "branch", "--show-current"))
    host = root.parent / "host"
    write_record(host, version(knowledge_id="new-rule", body="A new global rule"), change=None)
    git(host, "add", "docs/knowledge")
    git(host, "commit", "-qm", "recognize new-rule")
    _push_host(root)
    git(root, "fetch", "-q", "origin")
    before = _log(root, "change-a")
    said = _run(root, "on-merge", code=1)
    assert "it is merged into origin/main but cannot be archived" in said
    assert _log(root, "change-a") == before
    _run_the_named_command(root, said, {"<a new id>": "after-merge"})
    _run(root, "on-merge")
    _assert_archived(root, "change-a", merged)
