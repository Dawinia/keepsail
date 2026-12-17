"""Where the target of an edit really is, seen from one workspace.

This module only answers the question; what follows from the answer is policy and lives
in `keepsail.gates.decisions`. It looks at the file system upward from the target and
from the workspace, runs no Git process and lists no directory.
"""
from __future__ import annotations

import errno
import os
import stat
from pathlib import Path
from typing import Literal

from keepsail.core.git_facts import named_common_dir
from keepsail.core.paths import directory_at, harness_dir, path_mode

_WIN_LOOP = 1921  # ERROR_CANT_RESOLVE_FILENAME

Location = Literal["in_repository", "governed_elsewhere", "unresolvable", "outside"]


def locate(root: Path, file: str) -> Location:
    """The first of these that holds for FILE (absolute, or relative to ROOT) once `..`
    and symbolic links are resolved. Never raises.

    - `in_repository`: in the workspace directory ROOT, or in the directory of the Git
      work tree ROOT belongs to.
    - `governed_elsewhere`: in a Git work tree with a `.harness/` at or above the
      target, or in another work tree of ROOT's repository, with or without one.
    - `unresolvable`: it cannot be resolved, or which of these holds cannot be told.
    - `outside`: everything else.
    """
    try:
        if "\0" in file:
            return "unresolvable"
        base = root.resolve()
        path = Path(file)
        target = (path if path.is_absolute() else base / path).resolve()
        if target.is_relative_to(base):
            # What cannot be examined here is still in the workspace.
            return "unresolvable" if _unresolved(target, strict=False) else "in_repository"
        if _unresolved(target, strict=True):
            return "unresolvable"
        tree = next((level for level in (base, *base.parents) if _has_git(level)), None)
        if _within(target, base) or (tree is not None and _within(target, tree)):
            return "in_repository"
        return _locate_beyond(target, tree)
    except (OSError, RuntimeError, TypeError, ValueError):
        return "unresolvable"


def _locate_beyond(target: Path, own_tree: Path | None) -> Location:
    """`locate` for a target in neither the workspace nor its work tree OWN_TREE."""
    trees = []
    harness = False
    for level in (target, *target.parents):
        harness = harness or directory_at(harness_dir(level))
        if _has_git(level):
            if harness:
                return "governed_elsewhere"
            trees.append(level)
    if own_tree is None or not trees:
        return "outside"
    own = named_common_dir(own_tree)
    commons = [named_common_dir(tree) for tree in trees]
    if own is None or None in commons:
        return "unresolvable"
    # The records of a linked work tree are gone once Git has pruned it; its `.git`
    # file then still names its place below the common directory.
    if any(common is not None and (_same(common, own) or _same(common.parent, own / "worktrees"))
           for common in commons):
        return "governed_elsewhere"
    return "outside"


def _has_git(level: Path) -> bool:
    return path_mode(level / ".git", follow=False) is not None


def _unresolved(target: Path, *, strict: bool) -> bool:
    """Whether the resolved TARGET still holds a link: a loop, or one that could not be
    followed. Some Python versions return such a path instead of raising. What cannot be
    examined raises when STRICT, else it is not taken for one."""
    try:
        for level in (*reversed(target.parents), target):
            mode = path_mode(level, follow=False)
            if mode is None:
                return False
            if stat.S_ISLNK(mode):
                return True
        path_mode(target)
    except OSError as exc:
        if exc.errno == errno.ELOOP or getattr(exc, "winerror", None) == _WIN_LOOP:
            return True
        if strict:
            raise
    return False


def _within(target: Path, directory: Path) -> bool:
    """Whether TARGET is DIRECTORY or below it, however either is spelled."""
    return any(_same(level, directory) for level in (target, *target.parents))


def _same(one: Path, other: Path) -> bool:
    if one == other:
        return True
    try:
        return os.path.samefile(one, other)
    except (FileNotFoundError, NotADirectoryError):
        return False
