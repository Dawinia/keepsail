"""Where the target of an edit really is (`core.location`, #145)."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import get_args

import pytest

from keepsail.core.location import Location, locate
from keepsail.gates.decisions import LOCATION_DECISIONS, LOCATION_SUGGESTIONS


def git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.email=t@example.com", "-c", "user.name=T", *args],
                   cwd=cwd, check=True, capture_output=True)


def repository(path: Path, *, harness: bool = True) -> Path:
    (path / "src").mkdir(parents=True)
    (path / "src/a.py").write_text("a\n", encoding="utf-8")
    if harness:
        (path / ".harness").mkdir()
        (path / ".harness/gates.yaml").write_text("gates: []\n", encoding="utf-8")
    git(path, "init", "-q", "-b", "main")
    git(path, "add", ".")
    git(path, "commit", "-qm", "start")
    return path


def link(at: Path, to: Path) -> Path:
    at.parent.mkdir(parents=True, exist_ok=True)
    try:
        at.symlink_to(to, target_is_directory=to.is_dir())
    except OSError:
        if sys.platform != "win32" or not to.is_dir():
            pytest.skip("symbolic links are not available here")
        import _winapi

        _winapi.CreateJunction(str(to), str(at))
    return at


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return repository(tmp_path / "repo")


def test_every_location_but_the_repository_has_a_verdict() -> None:
    assert set(LOCATION_DECISIONS) == set(get_args(Location)) - {"in_repository"}
    assert set(LOCATION_SUGGESTIONS) == {
        name for name, (decision, _) in LOCATION_DECISIONS.items() if decision == "block"}


def test_the_workspace_and_what_is_nested_in_it(repo: Path) -> None:
    git(repo, "worktree", "add", "-q", ".claude/worktrees/x")
    other = repository(repo / "vendor/other")
    for file in ("src/a.py", "new/dir/file.py", "src/../src/a.py", ".", ".git/config",
                 ".claude/worktrees/x/src/a.py", str(other / "src/a.py"), str(repo / "src/a.py"),
                 ".harness/gate-disabled", "../repo/src/a.py"):
        assert locate(repo, file) == "in_repository", file


def test_the_work_tree_around_a_subdirectory_workspace(tmp_path: Path) -> None:
    repo = repository(tmp_path / "repo", harness=False)
    app = repo / "app"
    (app / ".harness").mkdir(parents=True)
    for file in ("../src/a.py", "../.git/config", "../new.py", "../other/.harness/x"):
        assert locate(app, file) == "in_repository", file
    assert locate(app, str(tmp_path / "note.md")) == "outside"


@pytest.mark.parametrize("harness", [True, False])
def test_another_work_tree_of_the_repository(tmp_path: Path, repo: Path, harness: bool) -> None:
    sibling = tmp_path / "sibling"
    git(repo, "worktree", "add", "-q", str(sibling))
    if not harness:
        shutil.rmtree(sibling / ".harness")
    for file in ("src/a.py", "new/dir/file.py", ".git"):
        assert locate(repo, str(sibling / file)) == "governed_elsewhere", file
    # And from there, the main checkout with its Git directory.
    (sibling / ".harness").mkdir(exist_ok=True)
    if not harness:
        shutil.rmtree(repo / ".harness")
    for file in ("src/a.py", ".git/config", ".git/hooks/pre-commit"):
        assert locate(sibling, str(repo / file)) == "governed_elsewhere", file


def test_a_pruned_work_tree_is_still_the_repositorys(tmp_path: Path, repo: Path) -> None:
    sibling, other = tmp_path / "sibling", tmp_path / "other"
    for tree in (sibling, other):
        git(repo, "worktree", "add", "-q", str(tree))
    plain = repository(tmp_path / "plain", harness=False)
    for tree in (repo, sibling, other):  # the edited file's side tells nothing by itself
        shutil.rmtree(tree / ".harness")
    (repo / ".git/worktrees/sibling/commondir").unlink()  # incomplete, then gone
    for _ in range(2):
        for workspace, tree in ((repo, sibling), (sibling, repo), (sibling, other),
                                (other, sibling)):
            assert locate(workspace, str(tree / "src/a.py")) == "governed_elsewhere", (
                workspace, tree)
        assert locate(sibling, str(repo / ".git/config")) == "governed_elsewhere"
        assert locate(sibling, str(plain / "src/a.py")) == "outside"
        shutil.rmtree(repo / ".git/worktrees", ignore_errors=True)


def test_a_work_tree_whose_repository_was_moved(tmp_path: Path, repo: Path) -> None:
    sibling = tmp_path / "sibling"
    git(repo, "worktree", "add", "-q", str(sibling))
    shutil.rmtree(sibling / ".harness")
    shutil.rmtree(repo / ".harness")
    moved = repo.rename(tmp_path / "moved")
    assert locate(sibling, str(moved / "src/a.py")) == "unresolvable"
    assert locate(moved, str(sibling / "src/a.py")) == "unresolvable"
    assert locate(sibling, "src/a.py") == "in_repository"
    assert locate(sibling, str(tmp_path / "note.md")) == "outside"


def test_another_repository(tmp_path: Path, repo: Path) -> None:
    governed = repository(tmp_path / "governed")
    assert locate(repo, str(governed / "src/a.py")) == "governed_elsewhere"
    assert locate(repo, str(governed / "not/there/yet.py")) == "governed_elsewhere"
    # The governing `.harness/` may be in a subdirectory, at or above the target ...
    partly = repository(tmp_path / "partly", harness=False)
    (partly / "app/.harness").mkdir(parents=True)
    assert locate(repo, str(partly / "app/x.py")) == "governed_elsewhere"
    # ... and one beside it is not found (docs/limitations.md).
    assert locate(repo, str(partly / "src/a.py")) == "outside"
    inner = repository(governed / "inner", harness=False)
    assert locate(repo, str(inner / "src/a.py")) == "governed_elsewhere"


def test_outside(tmp_path: Path, repo: Path) -> None:
    plain = repository(tmp_path / "plain", harness=False)
    assert locate(repo, str(plain / "src/a.py")) == "outside"
    assert locate(repo, str(tmp_path / "note.md")) == "outside"
    assert locate(repo, "../not/there/yet.md") == "outside"
    # `.harness/` governs nothing where there is no Git work tree.
    (tmp_path / "loose/.harness").mkdir(parents=True)
    assert locate(repo, str(tmp_path / "loose/x.md")) == "outside"


def test_a_workspace_without_git(tmp_path: Path) -> None:
    (tmp_path / "ws/.harness").mkdir(parents=True)
    governed = repository(tmp_path / "governed")
    assert locate(tmp_path / "ws", "src/a.py") == "in_repository"
    assert locate(tmp_path / "ws", "../note.md") == "outside"
    assert locate(tmp_path / "ws", str(governed / "src/a.py")) == "governed_elsewhere"


def test_what_cannot_be_told(tmp_path: Path, repo: Path) -> None:
    assert locate(repo, "a\0b") == "unresolvable"
    for name, content in (("odd", b"not a pointer"), ("bytes", b"gitdir: \xff\xfe"),
                          ("empty", b""), ("nowhere", b"gitdir:")):
        (tmp_path / name).mkdir()
        (tmp_path / name / ".git").write_bytes(content)
        assert locate(repo, str(tmp_path / name / "x.md")) == "unresolvable", name


def test_a_directory_that_cannot_be_examined(
        tmp_path: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real = os.stat

    def denied(path: object, *args: object, **kwargs: object) -> object:
        if "closed" in str(path):
            raise PermissionError("access denied")
        return real(path, *args, **kwargs)  # type: ignore[call-overload]

    monkeypatch.setattr(os, "stat", denied)
    assert locate(repo, str(tmp_path / "closed/x.md")) == "unresolvable"
    assert locate(repo, "closed/x.py") == "in_repository"  # still in the workspace


def test_links_are_judged_by_their_target(tmp_path: Path, repo: Path) -> None:
    (tmp_path / "notes").mkdir()
    sibling = tmp_path / "sibling"
    git(repo, "worktree", "add", "-q", str(sibling))
    assert locate(repo, str(link(repo / "out", tmp_path / "notes") / "n.md")) == "outside"
    assert locate(repo, str(link(repo / "side", sibling) / "src/a.py")) == "governed_elsewhere"
    assert locate(repo, str(link(tmp_path / "back", repo) / "src/a.py")) == "in_repository"


def test_a_link_to_a_file(tmp_path: Path, repo: Path) -> None:
    (tmp_path / "note.md").write_text("n", encoding="utf-8")
    assert locate(repo, str(link(repo / "out.md", tmp_path / "note.md"))) == "outside"
    assert locate(repo, str(link(tmp_path / "in.py", repo / "src/a.py"))) == "in_repository"
    assert locate(repo, str(link(repo / "dangling.md", tmp_path / "later.md"))) == "outside"


def test_a_loop_of_links(tmp_path: Path, repo: Path) -> None:
    for where in (repo, tmp_path):
        link(where / "one", where / "two")
        link(where / "two", where / "one")
        assert locate(repo, str(where / "one")) == "unresolvable"
        assert locate(repo, str(where / "one/x.md")) == "unresolvable"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows spellings")
def test_other_spellings_of_the_workspace(repo: Path) -> None:
    assert locate(repo, str(repo / "src/a.py").upper()) == "in_repository"
    assert locate(repo, "\\\\?\\" + str(repo / "src" / "a.py")) == "in_repository"
    assert locate(repo, "\\\\?\\" + str(repo / "src" / "new.py")) == "in_repository"
