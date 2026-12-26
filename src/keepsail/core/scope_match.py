# src/keepsail/core/scope_match.py
"""Segment-aware scope matching and fail-closed Git operations."""
from __future__ import annotations

import subprocess
from pathlib import Path

from keepsail.core.git_paths import nul_paths
from keepsail.core.program_output import run_text


class GitScopeError(RuntimeError):
    """A required Git operation failed."""


def covered_by_scope(changed_file: str, declared_files: list[str]) -> bool:
    """True if `changed_file` is covered by any declared scope entry (segment-aware).

    Exact path equality OR a prefix landing on a path boundary. `src/foo` covers
    `src/foo/x.py` but NOT the sibling `src/foobar.py`.
    """
    for entry in declared_files:
        if changed_file == entry:
            return True
        prefix = entry if entry.endswith("/") else entry + "/"
        if changed_file.startswith(prefix):
            return True
    return False


def _git_bytes(root: Path, *args: str) -> bytes:
    """Output exactly as Git wrote it, for listings of paths."""
    try:
        return subprocess.run(["git", *args], cwd=root, capture_output=True, check=True).stdout
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        raise GitScopeError(f"`git {' '.join(args)}` failed: {type(e).__name__}: {e}") from e


def _git(root: Path, *args: str) -> str:
    try:
        proc = run_text(["git", *args], cwd=root, check=True)
    except (subprocess.CalledProcessError, FileNotFoundError, UnicodeDecodeError) as e:
        raise GitScopeError(f"`git {' '.join(args)}` failed: {type(e).__name__}: {e}") from e
    return proc.stdout


def resolve_commit(root: Path, ref: str = "HEAD") -> str:
    """Resolve ``ref`` to one full commit SHA, failing closed.

    Only a full object id is reused within an operation; refs (``HEAD``,
    branches) are mutable and always re-read.
    """
    from keepsail.core.git_facts import is_object_id, memoized, root_key

    return memoized(
        ("resolve-commit", root_key(root), ref),
        lambda: _git(root, "rev-parse", "--verify", f"{ref}^{{commit}}").strip(),
        cacheable=is_object_id(ref), root=root,
    )


def note_commit(root: Path, oid: str) -> None:
    """Git has just reported that OID is a commit: ``resolve_commit`` need not ask again.

    Kept like any other object fact: for this operation only, and not at all where object
    ids have no fixed meaning.
    """
    from keepsail.core.git_facts import is_object_id, memoized, root_key

    memoized(("resolve-commit", root_key(root), oid), lambda: oid, cacheable=is_object_id(oid),
             root=root)


def merge_base_commit(root: Path, base: str, head: str) -> str:
    """Resolve the common ancestor used as the full-change inspection base."""
    from keepsail.core.git_facts import is_object_id, memoized, root_key

    return memoized(("merge-base", root_key(root), base, head),
                    lambda: _git(root, "merge-base", base, head).strip(),
                    cacheable=is_object_id(base) and is_object_id(head), root=root)


def tracked_files_at_commit(root: Path, ref: str) -> list[str]:
    """List tracked files at ``ref`` in deterministic order, named exactly as Git records them.

    For a full commit id the listing is an immutable fact reused within one
    operation; refs are always re-read.  Each call returns a new list.
    """
    from keepsail.core.git_facts import is_object_id, memoized, root_key

    out = memoized(("ls-tree-name-only", root_key(root), ref),
                   lambda: _git_bytes(root, "ls-tree", "-r", "-z", "--name-only", ref),
                   cacheable=is_object_id(ref), root=root)
    return sorted(nul_paths(out))


def file_text_at_commit(root: Path, ref: str, path: str) -> str:
    """Read one tracked text file from ``ref``, failing closed.

    For a full commit id the result is an immutable (commit, path) fact reused
    within one operation; refs are always re-read.
    """
    from keepsail.core.git_facts import is_object_id, memoized, root_key

    return memoized(("show", root_key(root), ref, path),
                    lambda: _git(root, "show", f"{ref}:{path}"), cacheable=is_object_id(ref),
                    root=root)


def working_tree_dirty(root: Path, paths: list[str]) -> bool:
    """True if any of `paths` has uncommitted changes (modified / staged / untracked).

    Empty `paths` → False (nothing to be dirty). Fail-closed on git error.
    """
    if not paths:
        return False
    out = _git(root, "status", "--porcelain", "--", *sorted(paths))
    return bool(out.strip())
