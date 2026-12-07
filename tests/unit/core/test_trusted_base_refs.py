"""Trusted-base ref reads reuse an answer only while the ref storage is unchanged.

Plan docs/plans/2026-12-06-delivery-cost-from-axioms.md, step A: every call still
observes the current refs; the ``for-each-ref`` query is skipped only when the
ref files hold exactly the bytes a previous answer was proven to come from.
"""

import os
import subprocess

import pytest

from keepsail.core import approval
from keepsail.core.approval import (
    ApprovalError,
    _contract_base_candidates,
    load_trusted_recognition,
    recognition_contract_active,
    resolve_contract_base,
)
from keepsail.core.git_facts import git_fact_scope, object_interpretation_stable
from keepsail.core.git_objects import regular_blob_text
from keepsail.core.scope_match import tracked_files_at_commit
from tests.git_counter import count_git


def git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    (root / ".harness").mkdir(parents=True)
    (root / ".harness" / "review-recognition.yaml").write_text("enabled: false\n")
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "fixture@example.invalid")
    git(root, "config", "user.name", "fixture")
    git(root, "config", "core.autocrlf", "false")
    git(root, "add", ".")
    git(root, "commit", "-qm", "a")
    a = git(root, "rev-parse", "HEAD")
    (root / "b.txt").write_text("b\n")
    git(root, "add", ".")
    git(root, "commit", "-qm", "b")
    b = git(root, "rev-parse", "HEAD")
    git(root, "update-ref", "refs/remotes/origin/main", a)
    git(root, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
    return root, a, b


def fresh(root):
    """The answer with no scope at all: always a real Git query."""
    return _contract_base_candidates(root)


def test_ref_query_runs_once_while_storage_is_unchanged(repo, monkeypatch):
    root, a, _ = repo
    with count_git(monkeypatch) as calls, git_fact_scope():
        for _ in range(3):
            assert resolve_contract_base(root) == a
            assert recognition_contract_active(root) is False
    assert calls.named("for-each-ref") == 1


def _move_loose(root, a, b):
    git(root, "update-ref", "refs/remotes/origin/main", b)


def _move_packed(root, a, b):
    git(root, "update-ref", "refs/remotes/origin/main", b)
    git(root, "pack-refs", "--all")


def _delete_loose(root, a, b):
    git(root, "update-ref", "-d", "refs/remotes/origin/main")


def _repoint_origin_head(root, a, b):
    git(root, "update-ref", "refs/remotes/origin/develop", b)
    git(root, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/develop")


def _move_symref_target_only(root, a, b):
    git(root, "update-ref", "refs/remotes/origin/develop", b)


@pytest.mark.parametrize("pack_first", [False, True])
@pytest.mark.parametrize("move", [_move_loose, _move_packed, _delete_loose,
                                  _repoint_origin_head, _move_symref_target_only])
def test_a_move_within_one_operation_is_seen_at_once(repo, move, pack_first):
    root, a, b = repo
    if move is _move_symref_target_only:
        git(root, "update-ref", "refs/remotes/origin/develop", a)
        git(root, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/develop")
    if pack_first:
        git(root, "pack-refs", "--all")
    with git_fact_scope():
        before = _contract_base_candidates(root)
        assert _contract_base_candidates(root) == before  # served from the cache
        move(root, a, b)
        after = _contract_base_candidates(root)
    assert after == fresh(root)
    assert after != before


def test_a_ref_that_moves_while_git_runs_is_not_cached(repo, monkeypatch):
    """A -> B -> A during the query: Git's answer (B) must not be filed under A."""
    root, a, b = repo
    real = approval._git
    moved = []

    def racing(root_arg, *args):
        if args and args[0] == "for-each-ref" and not moved:
            moved.append(True)
            git(root, "update-ref", "refs/remotes/origin/main", b)
            try:
                return real(root_arg, *args)
            finally:
                git(root, "update-ref", "refs/remotes/origin/main", a)
        return real(root_arg, *args)

    monkeypatch.setattr(approval, "_git", racing)
    with git_fact_scope():
        assert resolve_contract_base(root) == b  # what Git saw mid-race
        with count_git(monkeypatch) as calls:
            assert resolve_contract_base(root) == a
            assert resolve_contract_base(root) == a
    assert calls.named("for-each-ref") == 1  # re-queried once, then cached


def _replace_ref(root, a, b):
    git(root, "replace", a, b)


def _graft(root, a, b):
    (root / ".git" / "info").mkdir(exist_ok=True)
    (root / ".git" / "info" / "grafts").write_text(a + "\n")


def _shallow(root, a, b):
    (root / ".git" / "shallow").write_text(a + "\n")


def _replace_env(root, a, b):
    os.environ["GIT_REPLACE_REF_BASE"] = "refs/other-replace/"


def _reftable_dir(root, a, b):
    (root / ".git" / "reftable").mkdir()


def _dangling_origin_head(root, a, b):
    git(root, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/missing")


@pytest.mark.parametrize("unsure", [_replace_ref, _graft, _shallow, _replace_env,
                                    _reftable_dir, _dangling_origin_head])
def test_nothing_is_cached_when_the_meaning_of_ids_or_refs_is_not_fixed(repo, monkeypatch,
                                                                         unsure):
    root, a, b = repo
    monkeypatch.delenv("GIT_REPLACE_REF_BASE", raising=False)
    unsure(root, a, b)
    try:
        with count_git(monkeypatch) as calls, git_fact_scope():
            for _ in range(2):
                _contract_base_candidates(root)
        assert calls.named("for-each-ref") == 2
        if unsure in (_replace_ref, _graft, _shallow, _replace_env):
            assert object_interpretation_stable(root) is False
            with count_git(monkeypatch) as calls, git_fact_scope():
                for _ in range(2):
                    regular_blob_text(root, a, ".harness/review-recognition.yaml")
                    tracked_files_at_commit(root, a)
            assert calls.named("ls-tree") == 4
    finally:
        os.environ.pop("GIT_REPLACE_REF_BASE", None)


def test_a_linked_worktree_finds_the_common_ref_storage(repo, tmp_path, monkeypatch):
    root, a, b = repo
    worktree = tmp_path / "wt"
    git(root, "worktree", "add", "-q", "--detach", str(worktree), b)
    assert object_interpretation_stable(worktree) is True
    with count_git(monkeypatch) as calls, git_fact_scope():
        assert resolve_contract_base(worktree) == a
        assert resolve_contract_base(worktree) == a
        git(root, "update-ref", "refs/remotes/origin/main", b)
        assert resolve_contract_base(worktree) == b
    assert calls.named("for-each-ref") == 2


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
        assert resolve_contract_base(root) != trusted
