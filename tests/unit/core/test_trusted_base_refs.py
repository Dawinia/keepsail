"""One operation resolves the trusted base once (plan C6.1).

Plan docs/plans/2026-12-06-delivery-cost-from-axioms.md C6.1: within one
``git_fact_scope`` the trusted refs are read once and every later resolution
uses that answer; a base that moves during the operation is seen by the next
operation.  The re-checks right before a write (``fresh=True``, review import's
``expected_base``) still read the refs again.
"""

import os
import subprocess

import pytest

from keepsail.core import git_subject
from keepsail.core.canonical_record import ApprovalError
from keepsail.core.effective_policy import recognition_contract_active
from keepsail.core.git_facts import git_fact_scope, object_interpretation_stable
from keepsail.core.git_objects import regular_blob_text
from keepsail.core.git_subject import _contract_base_candidates, resolve_contract_base
from keepsail.core.recognition import load_trusted_recognition
from keepsail.core.scope_match import tracked_files_at_commit
from tests.git_counter import count_git


def git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root, text=True, encoding="utf-8").strip()


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    (root / ".harness").mkdir(parents=True)
    (root / ".harness" / "review-recognition.yaml").write_text("enabled: false\n", encoding="utf-8")
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "fixture@example.invalid")
    git(root, "config", "user.name", "fixture")
    git(root, "config", "core.autocrlf", "false")
    git(root, "add", ".")
    git(root, "commit", "-qm", "a")
    a = git(root, "rev-parse", "HEAD")
    (root / "b.txt").write_text("b\n", encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-qm", "b")
    b = git(root, "rev-parse", "HEAD")
    git(root, "update-ref", "refs/remotes/origin/main", a)
    git(root, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
    return root, a, b


def fresh(root):
    """The answer with no scope at all: always a real Git query."""
    return _contract_base_candidates(root)


def test_ref_query_runs_once_per_operation(repo, monkeypatch):
    root, a, _ = repo
    with count_git(monkeypatch) as calls, git_fact_scope():
        for _ in range(3):
            assert resolve_contract_base(root) == a
            assert recognition_contract_active(root) is False
    assert calls.named("for-each-ref") == 1


@pytest.fixture
def enabled_repo(repo):
    """The same repository with an enabled policy at the trusted base; returns root and base."""
    import yaml

    from tests.integration.lifecycle.policy_repo import v1_policy

    root, _, _ = repo
    (root / ".harness" / "review-recognition.yaml").write_text(yaml.safe_dump(v1_policy()),
                                                               encoding="utf-8")
    git(root, "commit", "-qam", "enable")
    base = git(root, "rev-parse", "HEAD")
    git(root, "update-ref", "refs/remotes/origin/main", base)
    return root, base


def test_a_base_known_to_be_a_commit_is_not_resolved_again(enabled_repo, monkeypatch):
    root, base = enabled_repo
    with count_git(monkeypatch) as calls, git_fact_scope():
        for _ in range(2):
            assert resolve_contract_base(root) == base
            assert recognition_contract_active(root) is True
            assert load_trusted_recognition(root).process_id == "old-review"
    assert calls.named("rev-parse") == 0
    assert calls.named("for-each-ref") == 1


def test_a_tag_as_the_base_resolves_to_its_commit(enabled_repo, monkeypatch):
    root, base = enabled_repo
    git(root, "tag", "-a", "v1", "-m", "v1", base)
    tag = git(root, "rev-parse", "refs/tags/v1")
    assert tag != base
    git(root, "update-ref", "refs/remotes/origin/main", tag)
    with count_git(monkeypatch) as calls, git_fact_scope():
        assert resolve_contract_base(root) == base
        assert recognition_contract_active(root) is True
        assert load_trusted_recognition(root).process_id == "old-review"
    assert calls.named("rev-parse") >= 1


def _move_loose(root, a, b):
    git(root, "update-ref", "refs/remotes/origin/main", b)


def _move_packed(root, a, b):
    git(root, "update-ref", "refs/remotes/origin/main", b)
    git(root, "pack-refs", "--all")


def _repoint_origin_head(root, a, b):
    git(root, "update-ref", "refs/remotes/origin/develop", b)
    git(root, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/develop")


@pytest.mark.parametrize("move", [_move_loose, _move_packed, _repoint_origin_head])
def test_a_move_during_an_operation_is_seen_by_the_next_operation(repo, move):
    root, a, b = repo
    with git_fact_scope():
        before = _contract_base_candidates(root)
        move(root, a, b)
        assert _contract_base_candidates(root) == before  # pinned for this operation
        assert resolve_contract_base(root) == a
        assert resolve_contract_base(root, fresh=True) == b  # a re-check sees the move
        assert _contract_base_candidates(root) == before  # and does not move the pin
    with git_fact_scope():
        after = _contract_base_candidates(root)
    assert after == fresh(root)
    assert after != before
    assert resolve_contract_base(root) == b


def test_a_failed_resolution_is_not_pinned(repo, monkeypatch):
    root, a, _ = repo
    real = git_subject._git
    failures = []

    def failing_once(root_arg, *args):
        if args and args[0] == "for-each-ref" and not failures:
            failures.append(True)
            raise git_subject.GitScopeError("transient")
        return real(root_arg, *args)

    monkeypatch.setattr(git_subject, "_git", failing_once)
    with git_fact_scope():
        with pytest.raises(ApprovalError, match="cannot inspect trusted baseline refs"):
            resolve_contract_base(root)
        assert resolve_contract_base(root) == a


def _replace_ref(root, a, b):
    git(root, "replace", a, b)


def _graft(root, a, b):
    (root / ".git" / "info").mkdir(exist_ok=True)
    (root / ".git" / "info" / "grafts").write_text(a + "\n", encoding="utf-8")


def _shallow(root, a, b):
    (root / ".git" / "shallow").write_text(a + "\n", encoding="utf-8")


def _replace_env(root, a, b):
    os.environ["GIT_REPLACE_REF_BASE"] = "refs/other-replace/"


@pytest.mark.parametrize("unsure", [_replace_ref, _graft, _shallow, _replace_env])
def test_no_object_fact_is_cached_when_the_meaning_of_ids_is_not_fixed(repo, monkeypatch,
                                                                       unsure):
    root, a, b = repo
    monkeypatch.delenv("GIT_REPLACE_REF_BASE", raising=False)
    unsure(root, a, b)
    try:
        assert object_interpretation_stable(root) is False
        with count_git(monkeypatch) as calls, git_fact_scope():
            for _ in range(2):
                regular_blob_text(root, a, ".harness/review-recognition.yaml")
                tracked_files_at_commit(root, a)
        assert calls.named("ls-tree") == 4
    finally:
        os.environ.pop("GIT_REPLACE_REF_BASE", None)


def test_a_linked_worktree_pins_the_common_ref_storage(repo, tmp_path, monkeypatch):
    root, a, b = repo
    worktree = tmp_path / "wt"
    git(root, "worktree", "add", "-q", "--detach", str(worktree), b)
    assert object_interpretation_stable(worktree) is True
    with count_git(monkeypatch) as calls, git_fact_scope():
        assert resolve_contract_base(worktree) == a
        git(root, "update-ref", "refs/remotes/origin/main", b)
        assert resolve_contract_base(worktree) == a
    with git_fact_scope():
        assert resolve_contract_base(worktree) == b
    assert calls.named("for-each-ref") == 1


def test_tracked_files_are_listed_once_per_commit_and_never_shared(repo, monkeypatch):
    root, a, b = repo
    with count_git(monkeypatch) as calls, git_fact_scope():
        first = tracked_files_at_commit(root, a)
        first.append("mutated")
        assert tracked_files_at_commit(root, a) == [".harness/review-recognition.yaml"]
        assert "b.txt" in tracked_files_at_commit(root, b)
        tracked_files_at_commit(root, "HEAD")
        tracked_files_at_commit(root, "HEAD")
    # a once, b once; HEAD is a ref and is listed on every call.
    assert calls.named("ls-tree") == 4


def test_review_import_still_refuses_a_base_that_moved_mid_operation(repo):
    root, _, b = repo
    with git_fact_scope():
        captured = resolve_contract_base(root)
        git(root, "update-ref", "refs/remotes/origin/main", b)
        with pytest.raises(ApprovalError, match="changed during review import"):
            load_trusted_recognition(root, expected_base=captured)


def test_verification_style_before_after_comparison_sees_the_move(repo):
    root, _, b = repo
    with git_fact_scope():
        trusted = resolve_contract_base(root)
        git(root, "update-ref", "refs/remotes/origin/main", b)
        assert resolve_contract_base(root) == trusted
        assert resolve_contract_base(root, fresh=True) != trusted
