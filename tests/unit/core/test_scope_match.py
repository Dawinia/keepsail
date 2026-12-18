# tests/unit/core/test_scope_match.py
"""Unit tests for core.scope_match (shared scope matcher + fail-closed git helpers)."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

import keepsail.core.scope_match as scope_match_module
from keepsail.core.scope_match import (
    GitScopeError,
    covered_by_scope,
    merge_base_commit,
    resolve_commit,
    working_tree_dirty,
)


def _git(ws: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=ws, check=True, capture_output=True, text=True)


def _repo(ws: Path) -> None:
    _git(ws, "init", "-q", "-b", "main")
    _git(ws, "config", "user.email", "t@t")
    _git(ws, "config", "user.name", "t")


def test_covered_by_scope_segment_aware() -> None:
    assert covered_by_scope("src/foo/x.py", ["src/foo/"]) is True
    assert covered_by_scope("src/foo/x.py", ["src/foo"]) is True
    assert covered_by_scope("src/foo.py", ["src/foo.py"]) is True
    # sibling sharing textual prefix is NOT covered
    assert covered_by_scope("src/foobar.py", ["src/foo"]) is False
    assert covered_by_scope("a.py", []) is False


def test_resolve_commit_returns_full_sha(tmp_path: Path) -> None:
    _repo(tmp_path)
    (tmp_path / "f.py").write_text("v1\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "base")

    resolved = resolve_commit(tmp_path, "HEAD")

    assert len(resolved) == 40
    assert resolved == subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def test_merge_base_excludes_changes_added_only_to_base_branch(tmp_path: Path) -> None:
    _repo(tmp_path)
    (tmp_path / "f.py").write_text("base\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "base")
    shared = resolve_commit(tmp_path)
    _git(tmp_path, "checkout", "-qb", "feature")
    (tmp_path / "f.py").write_text("feature\n")
    _git(tmp_path, "commit", "-aqm", "feature")
    feature = resolve_commit(tmp_path)
    _git(tmp_path, "checkout", "main")
    (tmp_path / "main-only.py").write_text("main\n")
    _git(tmp_path, "add", "main-only.py")
    _git(tmp_path, "commit", "-qm", "main moves")

    assert merge_base_commit(tmp_path, "main", feature) == shared


def test_git_show_decoding_is_explicit_utf8(tmp_path: Path, monkeypatch) -> None:
    """Windows must not decode Git's UTF-8 output with the system GBK locale."""
    _repo(tmp_path)
    path = tmp_path / "plan.md"
    path.write_text("before\n", encoding="utf-8")
    _git(tmp_path, "add", "plan.md")
    _git(tmp_path, "commit", "-qm", "base")
    _git(tmp_path, "checkout", "-qb", "feat")
    path.write_text("after — native Windows\n", encoding="utf-8")
    _git(tmp_path, "commit", "-aqm", "unicode text")

    real_run = subprocess.run

    def run_with_encoding_assertion(*args, **kwargs):
        assert kwargs.get("encoding") == "utf-8"
        return real_run(*args, **kwargs)

    monkeypatch.setattr(scope_match_module.subprocess, "run", run_with_encoding_assertion)

    assert scope_match_module.file_text_at_commit(tmp_path, "HEAD", "plan.md") == (
        "after — native Windows\n"
    )


def test_working_tree_dirty(tmp_path: Path) -> None:
    _repo(tmp_path)
    (tmp_path / "f.py").write_text("v1\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "base")
    assert working_tree_dirty(tmp_path, ["f.py"]) is False
    (tmp_path / "f.py").write_text("dirty\n")
    assert working_tree_dirty(tmp_path, ["f.py"]) is True


def test_git_error_fails_closed(tmp_path: Path) -> None:
    # not a git repo → fail closed (raise), NOT silent pass
    with pytest.raises(GitScopeError):
        resolve_commit(tmp_path)
    with pytest.raises(GitScopeError):
        working_tree_dirty(tmp_path, ["f.py"])
