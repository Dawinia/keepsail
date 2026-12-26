"""The trusted base and the complete set of changes, read from Git."""

from __future__ import annotations

import os
import posixpath
import subprocess
from collections.abc import Iterable
from hashlib import sha256
from pathlib import Path
from typing import Any

from keepsail.core.canonical_record import ApprovalError, digest_record
from keepsail.core.git_facts import active_cache, is_object_id, memoized, root_key
from keepsail.core.record_lines import record_lines
from keepsail.core.scope_match import GitScopeError, merge_base_commit, note_commit, resolve_commit


def _relative_path(root: Path, raw: str) -> str:
    p = Path(raw)
    try:
        resolved = (p if p.is_absolute() else root / p).resolve()
        relative = resolved.relative_to(root.resolve()).as_posix()
    except (OSError, RuntimeError, ValueError) as exc:
        raise ApprovalError(f"artifact path is outside the workspace: {raw!r}") from exc
    if not relative or relative == "." or relative.startswith("../"):
        raise ApprovalError(f"artifact path is invalid: {raw!r}")
    return relative


def _git_metadata_present(root: Path) -> bool:
    """Distinguish an uninitialized workspace from unreadable Git authority."""
    if any(os.environ.get(key) for key in ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE")):
        return True
    resolved = root.resolve()
    for directory in (resolved, *resolved.parents):
        try:
            (directory / ".git").lstat()
        except FileNotFoundError:
            pass
        else:
            return True  # Includes linked worktrees and broken metadata links.
        try:
            (directory / "HEAD").stat()
            (directory / "objects").stat()
        except FileNotFoundError:
            continue
        return True  # Bare repositories have no .git directory.
    return False


def _contract_base_candidates(root: Path, *, fresh: bool = False
                               ) -> tuple[tuple[str, str, str], ...]:
    """The trusted refs and their object identities, resolved once per operation.

    Within one CLI or hook operation (``git_fact_scope``) the first answer is
    pinned and every later resolution in the same operation uses it, so one
    command evaluates everything against one trusted base (plan C6.1).  A base
    that moves during a command is seen by the next command
    (docs/limitations.md).  ``fresh=True`` reads the refs again without
    touching the pin: it is for the re-checks right before a write that refuse
    a base that moved mid-operation.
    """
    cache = active_cache()
    if cache is None or fresh:
        return _read_contract_base_candidates(root)
    return cache.pinned(("contract-base-candidates", root_key(root)),
                        lambda: _read_contract_base_candidates(root))


def _read_contract_base_candidates(root: Path) -> tuple[tuple[str, str, str], ...]:
    """Read current trusted refs and their object identities in one Git query."""
    try:
        if not _git_metadata_present(root):
            return ()
    except OSError:
        # Let Git and the existing fail-closed error path decide when inspection
        # itself is inconclusive.
        pass
    refs = ("refs/remotes/origin/HEAD", "refs/remotes/origin/main", "refs/heads/main")
    try:
        output = _git(root, "for-each-ref",
                      "--format=%(refname)%09%(objectname)%09%(objecttype)%09%(symref)", *refs)
    except GitScopeError as exc:
        try:
            configured = _git_metadata_present(root)
        except OSError as metadata_error:
            raise ApprovalError("cannot inspect trusted baseline refs") from metadata_error
        if configured:
            raise ApprovalError("cannot inspect trusted baseline refs") from exc
        return ()
    records: dict[str, tuple[str, str]] = {}
    for line in record_lines(output):
        fields = line.split("\t")
        if len(fields) < 3 or fields[0] not in refs:
            continue
        # Only a symbolic origin/HEAD names the remote's default branch.
        if fields[0] == refs[0] and (len(fields) < 4 or not fields[3]):
            continue
        records[fields[0]] = (fields[1], fields[2])
        if fields[2] == "commit":
            note_commit(root, fields[1])
    return tuple((ref, records[ref][0], records[ref][1]) for ref in refs if ref in records)


def _git(root: Path, *args: str) -> str:
    """Output as Git wrote it. No text mode: it would turn a CR in a path into LF."""
    command = f"`git {' '.join(args)}`"
    try:
        proc = subprocess.run(["git", *args], cwd=root, capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise GitScopeError(f"{command} failed: {exc}") from exc
    try:
        return proc.stdout.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise GitScopeError(f"{command} printed a name that is not UTF-8, which keepsail does "
                            f"not support: {exc}") from exc


def resolve_contract_base(root: Path, *, fresh: bool = False) -> str:
    """Resolve the new contract's default base without old review policy.

    Pinned for the operation (see ``_contract_base_candidates``); ``fresh=True``
    re-reads the refs for a re-check right before a write.
    """
    return resolve_contract_base_ref(root, fresh=fresh)[1]


def resolve_contract_base_ref(root: Path, *, fresh: bool = False) -> tuple[str, str]:
    """The base ``resolve_contract_base`` returns, with the full name of the ref it came from."""
    for ref, oid, kind in _contract_base_candidates(root, fresh=fresh):
        if kind == "commit":
            return ref, oid
        if kind == "tag":
            try:
                return ref, resolve_commit(root, oid)
            except GitScopeError:
                continue
    raise ApprovalError("new-contract code subjects require a reachable trusted baseline")


def _tree_entries(root: Path, ref: str) -> dict[str, tuple[str, str]]:
    # The raw listing of a full commit id is an immutable fact reused within one
    # operation; parsing is redone on every call.
    raw = memoized(("ls-tree-r", root_key(root), ref),
                   lambda: _git(root, "ls-tree", "-rz", ref), cacheable=is_object_id(ref),
                   root=root)
    entries: dict[str, tuple[str, str]] = {}
    for line in raw.split("\0"):
        if "\t" not in line:
            continue
        left, path = line.split("\t", 1)
        fields = left.split()
        if len(fields) >= 3:
            entries[path] = (fields[0], fields[2])
    return entries


def _name_status(raw: str) -> list[tuple[str, tuple[str, ...]]]:
    """Parse Git's NUL protocol, preserving whitespace and non-ASCII paths."""
    if not raw:
        return []
    if not raw.endswith("\0"):
        raise GitScopeError("incomplete Git name-status output")
    fields = raw[:-1].split("\0")
    rows = []
    index = 0
    while index < len(fields):
        status = fields[index]
        count = 2 if status.startswith(("R", "C")) else 1
        paths = tuple(fields[index + 1:index + 1 + count])
        if not status or status[0] not in "ACDMRTUXB" or len(paths) != count or not all(paths):
            raise GitScopeError("invalid Git name-status output")
        rows.append((status, paths))
        index += count + 1
    return rows


def is_attestation_path(path: str) -> bool:
    """Match the attestation evidence locations: v4 records and committed v1-v3 files.

    Retired formats stay evidence (never product content) though the gate no
    longer verifies them.
    """
    parts = path.split("/")
    return (parts[:2] == [".harness", "attestations"]
            and (len(parts) == 3 or (len(parts) == 4 and parts[2] in {"v2", "v3", "v4"}))
            and ".." not in parts and posixpath.splitext(parts[-1])[1] == ".jsonl")


def _attestation_only(paths: Iterable[str]) -> bool:
    return all(is_attestation_path(p) for p in paths)


def git_change_manifest(root: Path, *, base: str, head: str,
                        literal_paths: bool = False) -> list[dict[str, Any]]:
    """Build a deterministic mode/content manifest, including renames."""
    base_sha = resolve_commit(root, base)
    head_sha = resolve_commit(root, head)
    statuses = memoized(
        ("diff-name-status", root_key(root), base_sha, head_sha),
        lambda: _git(root, "diff", "--name-status", "-z", "--find-renames",
                     f"{base_sha}..{head_sha}"),
        cacheable=True, root=root,  # both sides are resolved full object ids
    )
    base_tree = _tree_entries(root, base_sha)
    head_tree = _tree_entries(root, head_sha)
    result: list[dict[str, Any]] = []
    for status, raw_paths in _name_status(statuses):
        paths = (list(raw_paths) if literal_paths else
                 [posixpath.normpath(p.replace("\\", "/")) for p in raw_paths])
        old_path = paths[0] if status.startswith("R") or status.startswith("C") else None
        new_path = paths[-1]
        row: dict[str, Any] = {"status": status, "path": new_path}
        if old_path is not None:
            row["old_path"] = old_path
        row["old"] = {
            "mode": base_tree.get(old_path or new_path, (None, None))[0],
            "blob": base_tree.get(old_path or new_path, (None, None))[1],
        }
        row["new"] = {
            "mode": head_tree.get(new_path, (None, None))[0],
            "blob": head_tree.get(new_path, (None, None))[1],
        }
        # Attestation JSONL is evidence about the product change, not product
        # content itself.  Keep this exemption deliberately narrow: executable
        # files and arbitrary neighboring files under the same directory remain
        # part of the subject.
        if _attestation_only((old_path or new_path, new_path)):
            continue
        result.append(row)
    return sorted(result, key=lambda row: (str(row.get("path")), str(row.get("old_path", ""))))


def implementation_coverage(
    root: Path, *, include_paths: Iterable[str] = (),
) -> tuple[list[dict[str, str]], dict[str, Any]]:
    """Snapshot complete committed and tracked workspace paths, without staging files.

    Untracked files enter only through explicit inclusion or ordinary git add.
    This mechanical manifest makes no within-approval judgment.
    """
    head = resolve_commit(root)
    base = merge_base_commit(root, resolve_contract_base(root), head)
    committed = git_change_manifest(root, base=base, head=head, literal_paths=True)
    staged = _git(root, "diff", "--cached", "--name-status", "-z", "--find-renames", "HEAD")
    workspace = _git(root, "diff", "--name-status", "-z", "--find-renames")
    index = _git(root, "ls-files", "--stage", "-z")
    paths = set()
    for row in committed:
        paths.add(row["path"])
        if row.get("old_path"):
            paths.add(row["old_path"])
    for _, changed in (*_name_status(staged), *_name_status(workspace)):
        if not _attestation_only(changed):
            paths.update(changed)
    included = sorted({_relative_path(root, p) for p in include_paths})
    for path in included:
        if not (root / path).is_file():
            raise ApprovalError(f"--include-path must name an existing file: {path}")
        if not _attestation_only((path,)):
            paths.add(path)
    identities: dict[str, Any] = {}
    try:
        for path in sorted(paths):
            source = root / path
            if source.is_symlink():
                identities[path] = {"symlink": os.readlink(source)}
            elif source.is_file():
                identities[path] = {"digest": sha256(source.read_bytes()).hexdigest(),
                                    "mode": source.stat().st_mode}
            elif source.is_dir():
                identities[path] = {"gitlink": _git(source, "rev-parse", "HEAD").strip(),
                                    "dirty": _git(source, "status", "--porcelain",
                                                  "--untracked-files=no")}
            else:
                identities[path] = None
    except OSError as exc:
        raise ApprovalError(f"cannot snapshot implementation coverage: {exc}") from exc
    if (head != resolve_commit(root)
            or staged != _git(root, "diff", "--cached", "--name-status", "-z",
                              "--find-renames", "HEAD")
            or workspace != _git(root, "diff", "--name-status", "-z", "--find-renames")
            or index != _git(root, "ls-files", "--stage", "-z")):
        raise ApprovalError("Git inputs changed while generating implementation coverage; retry")
    basis = {"schema_version": "git-workspace-coverage/v1", "base": base, "head": head,
             "committed_manifest_digest": digest_record(committed),
             "workspace_digest": digest_record([staged, workspace, index, identities]),
             "include_paths": included}
    return [{"path": p} for p in sorted(paths)], basis


def validate_generated_coverage(root: Path, payload: dict[str, Any]) -> None:
    """Native writer rechecks the observed object under its normal append lock."""
    basis = payload.get("coverage_basis")
    if not isinstance(basis, dict) or not isinstance(basis.get("include_paths"), list):
        raise ApprovalError("invalid generated coverage basis")
    if any(not isinstance(p, str) for p in basis["include_paths"]):
        raise ApprovalError("invalid generated coverage inclusion")
    coverage, current = implementation_coverage(root, include_paths=basis["include_paths"])
    if current != basis or coverage != payload.get("coverage"):
        raise ApprovalError("implementation coverage inputs changed before append; retry")


__all__ = [
    "git_change_manifest",
    "resolve_contract_base",
    "resolve_contract_base_ref",
]
