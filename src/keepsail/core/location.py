"""Where the target of an edit really is, seen from one workspace.

This module only answers the question; what follows from the answer is policy and lives
in `keepsail.gates.decisions`. It looks at the file system upward from the target and
from the workspace, runs no Git process and lists no directory.
"""
from __future__ import annotations

import errno
import os
import stat
from pathlib import Path, PureWindowsPath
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


def public_edit_location(root: Path, file: str | None) -> dict[str, str]:
    """Return only publishable facts. Uncertain resolution must not lose an audit event."""
    if not isinstance(file, str) or not file.strip() or "\0" in file:
        return {}
    try:
        path = Path(file)
        if PureWindowsPath(file).anchor and not path.is_absolute():
            return {}
        base = root.resolve(strict=True)
        target = (base / path).resolve()
        if _unresolved(target, strict=True):
            return {}
        tree = next((p for p in (base, *base.parents) if _has_git(p)), None)
        boundary = tree or base
        if not target.is_relative_to(boundary):
            # Aliases of the same tree need a safe relative spelling too.
            if _within(target, boundary) or _locate_beyond(target, tree) == "unresolvable":
                return {}
            return {"location": "outside"}
        relative = target.relative_to(boundary)
        name = relative.as_posix()
        users = (os.environ.get(key) for key in ("USERNAME", "USER", "LOGNAME"))
        if (not relative.parts or not name.isprintable() or any(c in name for c in "@:\\")
                or name.startswith("~/")
                or any(user and user.casefold() in name.casefold() for user in users)):
            return {}
        return {"file": name}
    except (OSError, RuntimeError, TypeError, ValueError, OverflowError):
        return {}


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
    own = _common_dir(own_tree)
    commons = [_common_dir(tree) for tree in trees]
    if own is None or None in commons:
        return "unresolvable"
    if any(common is not None and _same(common, own) for common in commons):
        return "governed_elsewhere"
    return "outside"


def _common_dir(tree: Path) -> Path | None:
    """The common Git directory of TREE's repository, or None when it cannot be told.

    The records of a linked work tree are gone once Git has pruned it, or may be
    incomplete; its `.git` file then still names their place, `worktrees/<name>` below
    the common directory. A `.git` file that names a place where nothing is, as after
    the repository was moved, does not tell which repository it is."""
    common = named_common_dir(tree)
    if (common is not None and common.parent.name == "worktrees"
            and not directory_at(common / "objects")):
        common = common.parent.parent
    return common if common is not None and directory_at(common) else None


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
