"""Operation-scoped reuse of Git facts (no keepsail imports: low layer).

A ``git_fact_scope`` covers one CLI or hook operation.  Facts are cached only
under a scope, only when keyed by full object ids (or, for refs, by the exact
bytes of the ref storage they were read from), and only after a successful Git
call; the scope's end discards them and closes scoped resources (the
persistent ``git cat-file --batch`` reader).

Object interpretation: an object id names fixed content only while Git does
not replace objects.  The first cached lookup for a repository in a scope
checks for replace refs, grafts, a shallow boundary and replace-ref
environment overrides; when any is present nothing is cached for that
repository in this scope.  Changing them *during* one operation is outside the
guarantee (docs/limitations.md).
"""

from __future__ import annotations

import hashlib
import os
import re
import threading
from collections import OrderedDict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Protocol, TypeVar, cast

_OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
_MISSING = object()
_T = TypeVar("_T")
MAX_ENTRIES = 4096
MAX_BYTES = 32 * 1024 * 1024


class _Closable(Protocol):
    def close(self) -> None: ...


def is_object_id(value: object) -> bool:
    return isinstance(value, str) and _OID.fullmatch(value) is not None


def root_key(root: Path) -> str:
    return str(root.resolve())


class GitFactCache:
    """A locked LRU of immutable Git facts with entry and byte limits."""

    def __init__(self, *, max_entries: int = MAX_ENTRIES, max_bytes: int = MAX_BYTES) -> None:
        self.max_entries = max_entries
        self.max_bytes = max_bytes
        self._lock = threading.Lock()
        self._entries: OrderedDict[tuple[Any, ...], tuple[object, int]] = OrderedDict()
        self._bytes = 0
        self._resource: tuple[str, _Closable] | None = None
        self._stable: dict[str, bool] = {}

    def __len__(self) -> int:
        return len(self._entries)

    @property
    def size_bytes(self) -> int:
        return self._bytes

    def get(self, key: tuple[Any, ...]) -> object:
        with self._lock:
            item = self._entries.get(key)
            if item is None:
                return _MISSING
            self._entries.move_to_end(key)
            return item[0]

    def put(self, key: tuple[Any, ...], value: object) -> None:
        size = len(value) if isinstance(value, (bytes, str)) else 64
        if size > self.max_bytes:
            return
        with self._lock:
            old = self._entries.pop(key, None)
            if old is not None:
                self._bytes -= old[1]
            self._entries[key] = (value, size)
            self._bytes += size
            while len(self._entries) > self.max_entries or self._bytes > self.max_bytes:
                _, (_, evicted) = self._entries.popitem(last=False)
                self._bytes -= evicted

    def stable(self, root: Path) -> bool:
        """Whether object ids have a fixed meaning in ``root`` (checked once per scope)."""
        key = root_key(root)
        with self._lock:
            known = self._stable.get(key)
        if known is None:
            known = object_interpretation_stable(root)
            with self._lock:
                self._stable[key] = known
        return known

    def resource(self, key: str, factory: Callable[[], _T]) -> _T | None:
        """At most one scoped resource (the batch reader), for the first key requested."""
        with self._lock:
            if self._resource is None:
                self._resource = (key, cast(_Closable, factory()))
            owner, value = self._resource
            return cast(_T, value) if owner == key else None

    def close(self) -> None:
        with self._lock:
            resource, self._resource = self._resource, None
        if resource is not None:
            resource[1].close()


_scope: ContextVar[GitFactCache | None] = ContextVar("keepsail_git_facts", default=None)


@contextmanager
def git_fact_scope() -> Iterator[GitFactCache]:
    """Reuse immutable Git facts for one operation; discard them when it ends."""
    current = _scope.get()
    if current is not None:
        yield current
        return
    cache = GitFactCache()
    token = _scope.set(cache)
    try:
        yield cache
    finally:
        _scope.reset(token)
        cache.close()


def active_cache() -> GitFactCache | None:
    return _scope.get()


def memoized(key: tuple[Any, ...], compute: Callable[[], _T], *, cacheable: bool,
             root: Path) -> _T:
    """Return a cached fact, or compute it and cache it only if the call succeeds."""
    cache = _scope.get()
    if cache is None or not cacheable or not cache.stable(root):
        return compute()
    hit = cache.get(key)
    if hit is not _MISSING:
        return cast(_T, hit)
    value = compute()
    cache.put(key, value)
    return value


# --- Repository layout ---------------------------------------------------------

_GIT_DIR_ENV = ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE",
                "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES")
_INTERPRETATION_ENV = ("GIT_REPLACE_REF_BASE", "GIT_GRAFT_FILE", "GIT_SHALLOW_FILE")


def git_common_dir(root: Path) -> Path | None:
    """The common Git directory of a standard layout at ``root``, or None if unsure.

    Only the plain layouts are recognized without running Git: ``root/.git`` as a
    directory, or a ``gitdir:`` file (linked worktree) whose directory may name a
    ``commondir``.  Environment overrides and anything else return None, and
    callers then do not cache.
    """
    if any(os.environ.get(name) for name in _GIT_DIR_ENV):
        return None
    dot = root / ".git"
    try:
        if dot.is_dir():
            git_dir = dot
        elif dot.is_file():
            text = dot.read_text(encoding="utf-8").strip()
            if not text.startswith("gitdir:"):
                return None
            target = Path(text[len("gitdir:"):].strip())
            git_dir = target if target.is_absolute() else (root / target)
        else:
            return None
        common_file = git_dir / "commondir"
        if common_file.is_file():
            target = Path(common_file.read_text(encoding="utf-8").strip())
            common = target if target.is_absolute() else (git_dir / target)
        else:
            common = git_dir
        common = common.resolve()
        if not (common / "objects").is_dir() or not (common / "refs").is_dir():
            return None
        return common
    except (OSError, UnicodeDecodeError):
        return None


def object_interpretation_stable(root: Path) -> bool:
    """True when nothing can make one object id mean different content or history.

    False (do not cache) when the layout is not recognized, or when replace refs,
    grafts, a shallow boundary or the matching environment overrides exist.
    """
    if any(os.environ.get(name) for name in _INTERPRETATION_ENV):
        return False
    common = git_common_dir(root)
    if common is None:
        return False
    try:
        if (common / "info" / "grafts").exists() or (common / "shallow").exists():
            return False
        replace = common / "refs" / "replace"
        if replace.exists() and any(p.is_file() for p in replace.rglob("*")):
            return False
        packed = common / "packed-refs"
        if packed.exists() and b" refs/replace/" in packed.read_bytes():
            return False
    except OSError:
        return False
    return True


# --- Ref storage ----------------------------------------------------------------

_REF_NAME = re.compile(r"refs/[A-Za-z0-9._/-]+\Z")
_MAX_SYMREF_DEPTH = 5


class RefSnapshot:
    """The bytes a set of refs was read from, and the values those bytes encode."""

    def __init__(self, digest: str, values: dict[str, tuple[str, str]]) -> None:
        self.digest = digest
        #: ref -> (object id, immediate symbolic target or "")
        self.values = values


def _valid_ref_name(name: str) -> bool:
    return (_REF_NAME.fullmatch(name) is not None and ".." not in name
            and not name.endswith((".lock", "/", ".")) and "//" not in name)


def _parse_packed(data: bytes) -> dict[str, str] | None:
    packed: dict[str, str] = {}
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    for line in text.splitlines():
        if not line or line.startswith("#") or line.startswith("^"):
            continue
        parts = line.split(" ")
        if len(parts) != 2 or not is_object_id(parts[0]) or not parts[1].startswith("refs/"):
            return None
        packed[parts[1]] = parts[0]
    return packed


def ref_snapshot(root: Path, refs: tuple[str, ...]) -> RefSnapshot | None:
    """Read ``refs`` from the files-backend storage without running Git.

    Returns None whenever the values cannot be determined with certainty: an
    unrecognized layout, a reftable repository, unparseable files, a dangling,
    cyclic or too deep symbolic ref.  The digest covers every file consulted
    (each loose ref along the symbolic chains, and ``packed-refs``).
    """
    common = git_common_dir(root)
    if common is None or (common / "reftable").exists():
        return None
    try:
        packed_path = common / "packed-refs"
        packed_bytes = packed_path.read_bytes() if packed_path.exists() else None
        packed = _parse_packed(packed_bytes) if packed_bytes is not None else {}
        if packed is None:
            return None
        consulted: dict[str, bytes | None] = {}

        def loose(name: str) -> bytes | None:
            if name not in consulted:
                path = common.joinpath(*name.split("/"))
                consulted[name] = path.read_bytes() if path.is_file() else None
            return consulted[name]

        def resolve(name: str, depth: int) -> tuple[str, str] | None | bool:
            # (oid, immediate target), None for an absent ref, False when unsure.
            if depth > _MAX_SYMREF_DEPTH or not _valid_ref_name(name):
                return False
            data = loose(name)
            if data is None:
                oid = packed.get(name)
                return (oid, "") if oid is not None else None
            try:
                text = data.decode("ascii")
            except UnicodeDecodeError:
                return False
            if not text.endswith("\n") or text.count("\n") != 1:
                return False
            text = text[:-1]
            if text.startswith("ref: "):
                target = text[len("ref: "):]
                final = resolve(target, depth + 1)
                if not isinstance(final, tuple):
                    return False  # dangling or unsure: let Git decide
                return (final[0], target)
            return (text, "") if is_object_id(text) else False

        values: dict[str, tuple[str, str]] = {}
        for ref in refs:
            value = resolve(ref, 0)
            if value is False:
                return None
            if isinstance(value, tuple):
                values[ref] = value
    except OSError:
        return None
    hasher = hashlib.sha256()
    for name in sorted(consulted):
        data = consulted[name]
        hasher.update(name.encode("utf-8") + b"\0")
        hasher.update(b"-" if data is None else b"+" + data)
        hasher.update(b"\0")
    hasher.update(b"packed\0" + (b"-" if packed_bytes is None else b"+" + packed_bytes))
    return RefSnapshot(hasher.hexdigest(), values)
