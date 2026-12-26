"""Read committed regular blobs without consulting the working tree.

Within one CLI operation (``git_fact_scope``) immutable Git facts are reused:
object-id keyed tree listings and blob bytes, a commit's ``.harness/`` listing,
full-OID ``resolve_commit`` and ``merge_base_commit`` results.
Mutable refs (``HEAD``, branch names) are never cached (the trusted base refs
are resolved once per operation and pinned: ``approval._contract_base_candidates``),
failed Git calls are never cached, and structural checks (regular file, UTF-8)
are redone on every read.  Outside a scope nothing is cached.

Nothing is cached for a repository whose object interpretation is not fixed
(replace refs, grafts, a shallow boundary: ``git_facts.object_interpretation_stable``).
Assumption (docs/limitations.md): none of these change during one operation.
"""

from __future__ import annotations

import subprocess
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from functools import partial
from pathlib import Path, PurePosixPath
from typing import IO, cast

from keepsail.core.canonical_record import ApprovalError
from keepsail.core.git_facts import (
    active_cache,
    git_fact_scope,
    is_object_id,
    memoized,
    root_key,
)

__all__ = ["git_fact_scope", "optional_blob_id", "optional_regular_blob_bytes",
           "optional_regular_blob_text",
           "regular_blob_bytes", "regular_blob_text", "regular_blob_texts"]
_HARNESS = ".harness/"
# Windows refuses a command line over 32767 characters.  The paths of one query stay under
# half of that, because quoting can at most double them; counting UTF-8 bytes never undercounts.
_QUERY_BYTES = 16000


class _BatchReader:
    """One persistent ``git cat-file --batch``; each request completes under a lock."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._lock = threading.Lock()
        self._process = subprocess.Popen(
            ["git", "cat-file", "--batch"], cwd=root, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )

    def read(self, oid: str) -> tuple[bytes, bytes]:
        """Return ``(type, content)``; any protocol anomaly fails closed."""
        with self._lock:
            process = self._process
            stdin = cast(IO[bytes], process.stdin)
            stdout = cast(IO[bytes], process.stdout)
            if process.poll() is not None:
                raise ApprovalError("git cat-file --batch exited unexpectedly")
            try:
                stdin.write(oid.encode("ascii") + b"\n")
                stdin.flush()
                header = stdout.readline()
                if not header.endswith(b"\n"):
                    raise ApprovalError("git cat-file --batch ended before answering")
                fields = header.split()
                if len(fields) == 2 and fields[1] == b"missing":
                    raise ApprovalError(f"committed object is missing: {oid}")
                if len(fields) != 3 or fields[0] != oid.encode("ascii"):
                    raise ApprovalError("invalid git cat-file --batch response header")
                size = int(fields[2])
                if size < 0:
                    raise ApprovalError("invalid git cat-file --batch object size")
                data = stdout.read(size + 1)
            except (OSError, ValueError) as exc:
                raise ApprovalError(f"git cat-file --batch failed: {exc}") from exc
            if len(data) != size + 1 or data[-1:] != b"\n":
                raise ApprovalError("git cat-file --batch returned a truncated object")
            return fields[1], data[:size]

    def finish(self) -> None:
        """End the process and require that it ended cleanly with nothing left to read."""
        process = self._process
        with self._lock:
            try:
                cast(IO[bytes], process.stdin).close()
                rest = cast(IO[bytes], process.stdout).read()
                code = process.wait(timeout=10)
            except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
                raise ApprovalError(f"git cat-file --batch failed: {exc}") from exc
        if rest:
            raise ApprovalError("unexpected trailing committed blob response")
        if code != 0:
            raise ApprovalError(f"git cat-file --batch exited with {code}")

    def close(self) -> None:
        process = self._process
        try:
            if process.stdin is not None:
                process.stdin.close()
            process.wait(timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            process.kill()
            process.wait()
        finally:
            if process.stdout is not None:
                process.stdout.close()


@contextmanager
def _failing_closed(what: str) -> Iterator[None]:
    try:
        yield
    except (OSError, subprocess.CalledProcessError, UnicodeError, ValueError) as exc:
        if isinstance(exc, ApprovalError):
            raise
        raise ApprovalError(f"cannot read {what}: {exc}") from exc


def _in_harness(path: str) -> bool:
    return path.startswith(_HARNESS) and "/" not in path[len(_HARNESS):]


def _run_ls_tree(root: Path, commit: str, target: str) -> bytes:
    return subprocess.run(["git", "ls-tree", "-z", commit, "--", target], cwd=root,
                          capture_output=True, check=True).stdout


def _ls_tree_alone(root: Path, commit: str, path: str) -> bytes:
    """Raw ``ls-tree -z`` output of a query for this path and nothing else."""
    return memoized(("ls-tree", root_key(root), commit, path),
                    partial(_run_ls_tree, root, commit, path),
                    cacheable=is_object_id(commit), root=root)


def _ls_tree(root: Path, commit: str, path: str) -> bytes:
    """Raw ``ls-tree -z`` output for one path; a ``.harness/`` child uses the subtree listing.

    The subtree listing names every child, so it is searched for PATH: entries for other
    paths are expected there and say nothing about whether Git answered as asked.
    """
    if not (is_object_id(commit) and active_cache() is not None and _in_harness(path)):
        return _ls_tree_alone(root, commit, path)
    listing = memoized(("harness-tree", root_key(root), commit),
                       partial(_run_ls_tree, root, commit, _HARNESS), cacheable=True, root=root)
    encoded = path.encode("utf-8")
    return b"".join(entry + b"\0" for entry in listing.split(b"\0")
                    if entry and entry.split(b"\t", 1)[-1] == encoded)


def _queries(paths: list[str]) -> Iterator[tuple[str, ...]]:
    """PATHS in groups that each fit on one command line."""
    group: list[str] = []
    size = 0
    for path in paths:
        length = len(path.encode("utf-8")) + 3  # the separating space and two quotes
        if group and size + length > _QUERY_BYTES:
            yield tuple(group)
            group, size = [], 0
        group.append(path)
        size += length
    if group:
        yield tuple(group)


def _ls_tree_many(root: Path, commit: str, paths: list[str], *,
                  in_operation: bool) -> dict[str, bytes]:
    """The ``ls-tree`` output for each path, with one Git process per group of paths.

    Git answers a group with the entries asked for and nothing else, so anything else is
    refused.  That holds for plain paths of which none contains another; the few others
    (a directory asked for together with a file inside it) are asked for one by one.
    The ``.harness/`` subtree listing is used only in an operation, where other reads share it.
    """
    def run(group: tuple[str, ...]) -> bytes:
        done = subprocess.run(["git", "ls-tree", "-z", commit, "--", *group], cwd=root,
                              capture_output=True)
        if done.returncode != 0:  # not CalledProcessError: it would print every path
            raise ApprovalError(f"cannot read committed policy inputs at {commit}: "
                                f"git ls-tree exited with {done.returncode}")
        return done.stdout

    cache = active_cache()
    shared = (in_operation and cache is not None and is_object_id(commit)
              and cache.stable(root))
    one = _ls_tree if in_operation else _ls_tree_alone
    parents = {parent.as_posix() for path in paths for parent in PurePosixPath(path).parents}
    listed = {path: one(root, commit, path) for path in paths
              if (shared and _in_harness(path)) or path in parents
              or PurePosixPath(path).as_posix() != path}
    for group in _queries([path for path in paths if path not in listed]):
        raw = memoized(("ls-tree-many", root_key(root), commit, group),
                       partial(run, group), cacheable=is_object_id(commit), root=root)
        asked = {path.encode("utf-8"): path for path in group}
        listed.update(dict.fromkeys(group, b""))
        *entries, end = raw.split(b"\0")
        for entry in entries:
            path = asked.get(entry.partition(b"\t")[2])
            if path is None:
                raise ApprovalError(f"git ls-tree listed an entry not asked for: {entry!r}")
            listed[path] += entry + b"\0"
        if end:
            raise ApprovalError("git ls-tree ended in the middle of an entry")
    return listed


def _blob(root: Path, oid: str) -> bytes:
    def read() -> bytes:
        cache = active_cache()
        reader = (cache.resource(root_key(root), lambda: _BatchReader(root))
                  if cache is not None else None)
        if reader is None:
            return subprocess.check_output(["git", "cat-file", "blob", oid], cwd=root)
        kind, data = reader.read(oid)
        if kind != b"blob":
            raise ApprovalError(f"committed object is not a blob: {oid}")
        return data

    return memoized(("blob", root_key(root), oid), read, cacheable=True, root=root)


def _listed_blob(root: Path, path: str, listing: bytes) -> bytes | None:
    """The regular file that LISTING, the ``ls-tree`` output for PATH, names; None if absent."""
    if not listing:
        return None
    entries = listing.split(b"\0")
    if len(entries) != 2 or entries[1] != b"":
        raise ApprovalError(f"committed policy input is missing or ambiguous: {path}")
    header, name = entries[0].split(b"\t", 1)
    fields = header.split()
    if (name != path.encode("utf-8") or len(fields) != 3
            or fields[0] not in {b"100644", b"100755"} or fields[1] != b"blob"):
        raise ApprovalError(f"committed policy input is not a regular blob: {path}")
    return _blob(root, fields[2].decode("ascii"))


def _utf8(path: str, data: bytes) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ApprovalError(f"committed policy input is not UTF-8: {path}") from exc


def optional_regular_blob_bytes(root: Path, commit: str, path: str) -> bytes | None:
    with _failing_closed(f"committed policy input {path}"):
        return _listed_blob(root, path, _ls_tree(root, commit, path))


def optional_blob_id(root: Path, commit: str, path: str) -> str | None:
    """The blob id of a regular file at ``commit``, or ``None`` when the path is absent."""
    with _failing_closed(f"committed file {path}"):
        stdout = _ls_tree(root, commit, path)
        if not stdout:
            return None
        entries = stdout.split(b"\0")
        header, name = entries[0].split(b"\t", 1)
        fields = header.split()
        if (len(entries) != 2 or entries[1] != b"" or name != path.encode("utf-8")
                or len(fields) != 3 or fields[0] not in {b"100644", b"100755"}
                or fields[1] != b"blob"):
            raise ApprovalError(f"committed file is not a regular blob: {path}")
        return fields[2].decode("ascii")


def optional_regular_blob_text(root: Path, commit: str, path: str) -> str | None:
    data = optional_regular_blob_bytes(root, commit, path)
    return None if data is None else _utf8(path, data)


def regular_blob_bytes(root: Path, commit: str, path: str) -> bytes:
    value = optional_regular_blob_bytes(root, commit, path)
    if value is None:
        raise ApprovalError(f"committed policy input is missing: {path}")
    return value


def regular_blob_text(root: Path, commit: str, path: str) -> str:
    return _utf8(path, regular_blob_bytes(root, commit, path))


def regular_blob_texts(root: Path, commit: str, paths: list[str]) -> dict[str, str]:
    """Read several committed UTF-8 regular blobs, in the order of PATHS.

    The number of Git processes does not grow with the number of paths, except that paths
    too long for one command line are listed in several queries.  Each path is checked as
    by ``regular_blob_text``; besides, a group's listing may hold only what was asked for,
    and outside an operation ``cat-file`` must end cleanly.
    """
    if not paths or len(set(paths)) != len(paths):
        raise ApprovalError("committed policy input paths must be non-empty and unique")
    texts: dict[str, str] = {}
    in_operation = active_cache() is not None
    with git_fact_scope() as cache:  # the current operation's, or one for this read alone
        with _failing_closed("committed policy inputs"):
            listed = _ls_tree_many(root, commit, paths, in_operation=in_operation)
        for path in paths:
            with _failing_closed(f"committed policy input {path}"):
                data = _listed_blob(root, path, listed[path])
            if data is None:
                raise ApprovalError(f"committed policy input is missing: {path}")
            texts[path] = _utf8(path, data)
        if not in_operation:  # nothing reads after this, so the whole answer can be checked
            reader = cache.resource(root_key(root), lambda: _BatchReader(root))
            if reader is not None:
                reader.finish()
    return texts
