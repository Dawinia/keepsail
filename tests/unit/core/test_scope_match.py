# tests/unit/core/test_scope_match.py
"""Unit tests for core.scope_match (shared scope matcher + fail-closed git helpers)."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

import keepsail.core.scope_match as scope_match_module
from keepsail.core.git_paths import not_utf8
from keepsail.core.git_subject import git_change_manifest, implementation_coverage
from keepsail.core.scope_match import (
    GitScopeError,
    covered_by_scope,
    merge_base_commit,
    resolve_commit,
    tracked_files_at_commit,
    working_tree_dirty,
)
from tests.git_names import SPECIAL_NAMES, commit_names


def _git(ws: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=ws, check=True, capture_output=True, text=True,
                   encoding="utf-8")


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
    (tmp_path / "f.py").write_text("v1\n", encoding="utf-8")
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
        encoding="utf-8",
    ).stdout.strip()


def test_merge_base_excludes_changes_added_only_to_base_branch(tmp_path: Path) -> None:
    _repo(tmp_path)
    (tmp_path / "f.py").write_text("base\n", encoding="utf-8")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "base")
    shared = resolve_commit(tmp_path)
    _git(tmp_path, "checkout", "-qb", "feature")
    (tmp_path / "f.py").write_text("feature\n", encoding="utf-8")
    _git(tmp_path, "commit", "-aqm", "feature")
    feature = resolve_commit(tmp_path)
    _git(tmp_path, "checkout", "main")
    (tmp_path / "main-only.py").write_text("main\n", encoding="utf-8")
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
    (tmp_path / "f.py").write_text("v1\n", encoding="utf-8")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "base")
    assert working_tree_dirty(tmp_path, ["f.py"]) is False
    (tmp_path / "f.py").write_text("dirty\n", encoding="utf-8")
    assert working_tree_dirty(tmp_path, ["f.py"]) is True


def test_git_error_fails_closed(tmp_path: Path) -> None:
    # not a git repo → fail closed (raise), NOT silent pass
    with pytest.raises(GitScopeError):
        resolve_commit(tmp_path)
    with pytest.raises(GitScopeError):
        working_tree_dirty(tmp_path, ["f.py"])


def _seeded(ws: Path, quotepath: str | None) -> str:
    _repo(ws)
    if quotepath is not None:
        _git(ws, "config", "core.quotepath", quotepath)
    (ws / "seed.txt").write_text("seed\n", encoding="utf-8")
    _git(ws, "add", "-A")
    _git(ws, "commit", "-qm", "base")
    return resolve_commit(ws, "HEAD")


@pytest.mark.parametrize("quotepath", [None, "true", "false"])
def test_committed_paths_are_read_exactly_as_git_records_them(
        tmp_path: Path, quotepath: str | None) -> None:
    base = _seeded(tmp_path, quotepath)
    head = commit_names(tmp_path, [name.encode("utf-8") for name in SPECIAL_NAMES])

    assert tracked_files_at_commit(tmp_path, head) == sorted(["seed.txt", *SPECIAL_NAMES])
    manifest = git_change_manifest(tmp_path, base=base, head=head, literal_paths=True)
    assert [row["path"] for row in manifest] == sorted(SPECIAL_NAMES)
    # The object ids come from a second listing, which must name the paths the same way.
    assert all(row["new"]["mode"] == "100644" and row["new"]["blob"] for row in manifest)


@pytest.mark.parametrize("quotepath", [None, "false"])
def test_coverage_names_staged_and_modified_paths_exactly(
        tmp_path: Path, quotepath: str | None) -> None:
    names = {"数据 表.txt", "é.txt"}
    if os.name != "nt":
        names |= set(SPECIAL_NAMES) - {"back\\slash"}
    _seeded(tmp_path, quotepath)
    (tmp_path / "已有.txt").write_text("1\n", encoding="utf-8")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "tracked")
    _git(tmp_path, "switch", "-qc", "feature")
    for name in names:
        (tmp_path / name).write_text("x\n", encoding="utf-8")
    _git(tmp_path, "add", "-A")
    (tmp_path / "已有.txt").write_text("2\n", encoding="utf-8")

    coverage, _basis = implementation_coverage(tmp_path)

    assert {row["path"] for row in coverage} == names | {"已有.txt"}


def test_a_path_that_is_not_utf8_is_refused_where_every_path_counts(tmp_path: Path) -> None:
    base = _seeded(tmp_path, None)
    head = commit_names(tmp_path, [b"bad\xff.txt"])

    with pytest.raises(GitScopeError, match="not UTF-8"):
        git_change_manifest(tmp_path, base=base, head=head)
    # A listing that only looks for certain files still works, and can name the bad one.
    listed = tracked_files_at_commit(tmp_path, head)
    assert "seed.txt" in listed and len(listed) == 2
    assert not_utf8([*listed, *SPECIAL_NAMES]) == ["bad\\xff.txt"]
