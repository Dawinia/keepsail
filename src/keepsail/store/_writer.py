"""The append path of one Change's log: private to `keepsail.store`.

`keepsail.store.changes.append` is the only caller. Callers outside the store
name a Change by id; this module derives every location from `_layout`.

Atomicity guarantees (per lifecycle-event-model §2 + §3.9 #1):
- A single newline-terminated JSON line per event, except the strictly validated
  completion transaction, which stores its two events in one indivisible line
- POSIX O_APPEND ensures kernel-atomic append across processes
- A cross-platform exclusive lock on the Change's `.events.lock` serializes the WHOLE
  validate→append critical section across writers (F4 fix). O_APPEND alone keeps
  each write() atomic, but emit first READS the stream to validate the new event
  against derived state; without a lock spanning read+append, two writers both
  validate the stale stream, both pass, and both append — landing an event that
  is illegal on replay (which the must_pass `lifecycle-ordering` baseline flags
  as tamper on an append-only log with no repair path). The flock closes that
  TOCTOU. Mirrors `_index.py`'s `.state.lock` idiom; lock order is
  events-before-state (emit releases `.events.lock` before `changes.append`
  updates the caches under `.state.lock`; never nested).
- threading.Lock is a PER-INSTANCE thread guard (serializes threads sharing ONE
  ChangeWriter). It is NOT process-wide: two ChangeWriter instances in one process
  are serialized by the flock, not this lock (kept as cheap defense-in-depth).
- fsync after each write requests a data flush; crash durability also depends on
  the filesystem and platform, including persistence of directory entries.

Supported filesystems (spec §3.9 #1): Linux ext4, macOS APFS. NOT supported:
NFS / SMB / FUSE — these break atomic append AND advisory-lock semantics. flock
is POSIX-only (Linux/macOS), consistent with the module's local-fs stance.
README must call this out before users try to put .harness/ on a network drive.

emit-time validation: this writer accepts a `skip_validation: bool = False`
kwarg. When False (default) emit calls `emit_validation.validate_preconditions`
UNDER the flock, BEFORE writing — illegal transitions raise
`EmitPreconditionError` and nothing hits disk (strict per spec §3.8.1). Pass
`skip_validation=True` to bypass validation (used by replay/import tooling that
already vetted the stream); the append still holds the flock so a skip write
cannot slip into another writer's validate→append window.
"""

import base64
import json
import os
import tempfile
import threading
import time
from hashlib import sha256
from pathlib import Path

from keepsail.core.approval import authorizing_event
from keepsail.core.canonical_record import load_json_record
from keepsail.core.change_log import ChangeLog
from keepsail.core.completion_transaction import decode_completion, encode_completion
from keepsail.core.emit_validation import (
    EmitPreconditionError,
    is_new_contract_event,
    validate_preconditions,
)
from keepsail.core.events import (
    Event,
    EventSchemaError,
    serialize_event,
)
from keepsail.core.paths import directory_at, file_at
from keepsail.store import _layout
from keepsail.store._lock import exclusive_file_lock

__all__ = ["AppendUncertain", "ChangeWriter", "EmitPreconditionError", "LogChanged",
           "LogUnreadable", "NotWritten", "read_log_bytes"]
_BINARY = getattr(os, "O_BINARY", 0)


class NotWritten(OSError):
    """An event could not be written, and no part of it reached the Change's log."""

    def __init__(self, change_id: str, why: OSError) -> None:
        super().__init__(f"nothing was written to the log of Change {change_id!r} ({why})")
        self.change_id = change_id


class AppendUncertain(OSError):
    """Writing an event failed after it began: whether it reached the log is not known.

    PENDING: it is a completion transaction, whose journal may be left to recover from."""

    def __init__(self, change_id: str, why: OSError, *, pending: bool = False) -> None:
        super().__init__(
            f"whether the completion of Change {change_id!r} was written to its log is not known, "
            f"and it may be left to recover ({why})" if pending else
            f"whether the event was written to the log of Change {change_id!r} is not known "
            f"({why})")
        self.change_id = change_id
        self.pending = pending


class _NothingWritten(OSError):
    """The first write of an append failed: no byte of it reached the file."""


class LogChanged(EmitPreconditionError):
    """The Change's log is no longer the one the caller decided on: nothing was written."""


class LogUnreadable(OSError):
    """A Change's log exists but its content cannot be read."""

    def __init__(self, change_id: str, why: OSError) -> None:
        super().__init__(f"the log of Change {change_id!r}, .harness/changes/{change_id}/"
                         f"events.jsonl, cannot be read ({why})")
        self.message = str(self)
        self.hint = "Make that log readable again or restore it."


def _remove_staged(path: Path) -> None:
    """Retry only short Windows sharing/access locks on this transaction's temp."""
    for attempt in range(4):
        try:
            path.unlink(missing_ok=True)
            return
        except PermissionError as exc:
            if getattr(exc, "winerror", None) not in {5, 32, 33} or attempt == 3:
                raise  # Preserve the file and fail before the real append.
            time.sleep(0.05 * 2 ** attempt)


def _sync_directory(path: Path) -> None:
    """Persist journal namespace updates where directory fsync is available."""
    if os.name == "nt":
        return  # Windows directory-entry durability needs separate platform acceptance.
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


# @knowledge:d-events-per-change-append-only-v2
class ChangeWriter:
    """Append-only writer of one Change's log.

    Thread-safe within a process (per-instance lock) AND across writer instances
    / processes (an OS file lock on a sentinel). NOT safe on network filesystems
    (see module docstring).
    """

    def __init__(self, root: Path, change_id: str) -> None:
        self.root = root
        self.change_id = change_id
        self.path = _layout.change_log(root, change_id)
        self._lock = threading.Lock()
        # Cross-process critical-section lock sentinel, next to the log.
        self._lock_path = _layout.change_lock(root, change_id)
        self._completion_journal = _layout.completion_journal(root, change_id)

    def emit(
        self,
        event: Event,
        *,
        skip_validation: bool = False,
        historical_replay: bool = False,
        based_on: ChangeLog | None = None,
    ) -> ChangeLog:
        """Append one event to the log; returns the log value after the append.

        Args:
            event: the Event to write (already constructed by caller)
            skip_validation: when True, bypass emit-time precondition checks
                (illegal transitions + hard prereqs). Default False — emit is
                strict per spec §3.8.1 and raises EmitPreconditionError before
                touching disk. Set True only for replay/import paths where the
                event stream has already been vetted.
            historical_replay: explicit escape hatch for reconstructing an
                immutable historical stream. Normal callers cannot combine
                ``skip_validation`` with an authorizing or new-contract event.
            based_on: the log value the caller decided on. The event is written
                only if the log read under the lock still has that content.

        Raises:
            LogChanged: the log is not ``based_on`` any more (an
                EmitPreconditionError; nothing is written).
            EmitPreconditionError: if `skip_validation=False` and the event
                would create an illegal transition or is missing a hard
                prerequisite (e.g. implementation_complete without prior
                verification_passed on the same change_id). ALSO raised —
                regardless of `skip_validation` — for a non-str `timestamp`:
                the writer is the single choke point to disk and does not
                round-trip `parse_event_line`, so shape is enforced here (a
                widening of EmitPreconditionError's documented transition-only
                meaning; reusing it keeps the 12+ existing "emit rejected, stay
                alive" handlers working). Type-only: `""` stays legal (the
                dispatcher stamps blank timestamps before emit).
        """
        return self.emit_many(
            [event],
            skip_validation=skip_validation,
            historical_replay=historical_replay,
            based_on=based_on,
        )

    def emit_many(
        self,
        events: list[Event],
        *,
        skip_validation: bool = False,
        historical_replay: bool = False,
        based_on: ChangeLog | None = None,
    ) -> ChangeLog:
        """Validate and append a small event transaction under one lock.

        External evidence import needs an evidence record and its lifecycle
        conclusion to become visible together. Validation runs against a
        virtual append-only stream in memory, so a failed second event
        cannot leave a misleading orphan evidence record in the real log.
        ``based_on`` is as in `emit`; it is checked before anything is prepared
        or written, so a completion journal is never written for a changed log.

        Returns the log value after the append: the in-lock read plus exactly
        the appended bytes (no second read).
        """
        if not events:
            return ChangeLog(self.root, self.change_id, read_log_bytes(self.path))
        stray = [e.change_id for e in events if e.change_id != self.change_id]
        if stray:
            raise EmitPreconditionError(
                f"event for Change {stray[0]!r} cannot be written to the log of "
                f"{self.change_id!r}")
        if based_on is not None and based_on.change_id != self.change_id:
            raise ValueError(f"the log of Change {based_on.change_id!r} cannot be the basis of "
                             f"an event for {self.change_id!r}")
        completion = any(event.type == "code_review_not_required" for event in events)
        if completion and (skip_validation or historical_replay):
            raise EmitPreconditionError("no-review completion requires strict validation")
        for event in events:
            if not isinstance(event.timestamp, str):
                raise EmitPreconditionError(
                    f"timestamp must be a string, got {type(event.timestamp).__name__}"
                )
        # Pure prep stays outside the lock to keep the critical section minimal.
        try:
            data = (encode_completion(events) if completion else
                    b"".join((serialize_event(event) + "\n").encode("utf-8") for event in events))
        except EventSchemaError as exc:
            raise EmitPreconditionError(str(exc)) from exc
        def judge(prefix: ChangeLog) -> None:
            self._judge(prefix, events, skip_validation=skip_validation,
                        historical_replay=historical_replay, based_on=based_on)

        # The lock file lives in the Change's directory, so taking the lock creates it. A
        # Change without one has no log: events its empty log refuses are refused before
        # anything is created. What is written is decided under the lock, below.
        if not directory_at(self.path.parent):
            judge(ChangeLog(self.root, self.change_id))
        writing = False
        try:
            with self._lock:  # per-instance thread guard (see class docstring)
                # The process lock spans validate+append so no writer validates a
                # stale stream then appends over another writer's transition.
                with exclusive_file_lock(self._lock_path):
                    if file_at(self._completion_journal):
                        raise EmitPreconditionError(
                            "completion transaction pending; recover it first")
                    prefix = ChangeLog(self.root, self.change_id, read_log_bytes(self.path))
                    if not prefix.content or events[0].type == "intent_declared":
                        self._refuse_alias()
                    # This write's one in-lock read; its lines are expanded at most once
                    # and only if needed (the value caches them).
                    judge(prefix)
                    if completion:
                        self._prepare_completion(prefix.content, data)
                        writing = True  # from here on a recovery can still write the events
                        self._finish_completion(data, b"")
                        return prefix.appended(data)
                    fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | _BINARY, 0o644)
                    writing = True
                    try:
                        # Every byte is written before the value after the append is
                        # returned: a short write continues, no progress raises.
                        _write_all(fd, memoryview(data), "append")
                        os.fsync(fd)
                    finally:
                        os.close(fd)
                    return prefix.appended(data)
        except OSError as exc:
            # From the first byte on, also while the file or the lock is released.
            # A completion's journal stays when its append fails, even before the first byte.
            if writing and (completion or not isinstance(exc, _NothingWritten)):
                raise AppendUncertain(self.change_id, exc, pending=completion) from exc
            raise

    def _judge(self, prefix: ChangeLog, events: list[Event], *, skip_validation: bool,
               historical_replay: bool, based_on: ChangeLog | None) -> None:
        """Raise unless EVENTS may be appended to a log whose content is PREFIX."""
        if based_on is not None and based_on.content != prefix.content:
            raise LogChanged(f"the log of Change {self.change_id!r} changed after it was read")
        if prefix.content and not prefix.content.endswith(b"\n"):
            raise EmitPreconditionError("event log has an incomplete trailing line")
        guarded = [event for event in events
                   if authorizing_event(event.type) or is_new_contract_event(prefix, event)]
        if skip_validation and guarded and not historical_replay:
            raise EmitPreconditionError(
                f"skip_validation cannot write authorizing or new-contract "
                f"event {guarded[0].type!r}; use the strict writer or explicit "
                "historical_replay"
            )
        if not skip_validation:
            self._validate_batch(prefix, events)

    def _refuse_alias(self) -> None:
        """Refuse a first event when the file system shows this Change's directory under
        another name: where case is ignored, `Foo` and `foo` are one directory, and two
        Changes would share one log."""
        names = os.listdir(_layout.changes_dir(self.root))
        if self.change_id in names:
            return
        other = next((n for n in names if n.casefold() == self.change_id.casefold()), None)
        raise EmitPreconditionError(
            f"Change id {self.change_id!r} names the directory of "
            + (f"{other!r} on this file system; use that id or a different one" if other
               else "another id on this file system; use a different one"))

    @staticmethod
    def _validate_batch(prefix: ChangeLog, events: list[Event]) -> None:
        log = prefix
        for index, event in enumerate(events):
            # Batch preconditions include accepted candidates. Git subject
            # recomputation still uses the unappended ledger knowledge basis.
            validate_preconditions(log, event, ledger_log=None if index == 0 else prefix)
            if index + 1 < len(events):
                log = log.appended((serialize_event(event) + "\n").encode("utf-8"))

    def _prepare_completion(self, prefix: bytes, data: bytes) -> None:
        folder = self._completion_journal.parent
        created = not directory_at(folder)
        folder.mkdir(parents=True, exist_ok=True)
        if created:
            _sync_directory(folder.parent)
        journal = {"schema_version": "completion-journal/v1", "prefix_length": len(prefix),
                   "prefix_sha256": sha256(prefix).hexdigest(),
                   "append_sha256": sha256(data).hexdigest(),
                   "append_base64": base64.b64encode(data).decode("ascii")}
        staged_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(mode="wb", dir=folder, prefix="completion-prepared-",
                                             suffix=".tmp", delete=False) as pending:
                staged_path = Path(pending.name)
                encoded = json.dumps(journal, sort_keys=True, separators=(",", ":")).encode("utf-8")
                pending.write(encoded)
                pending.flush()
                os.fsync(pending.fileno())
            os.replace(staged_path, self._completion_journal)
            staged_path = None
        finally:
            if staged_path is not None:
                _remove_staged(staged_path)
        try:
            _sync_directory(folder)
        except OSError as exc:  # the journal is in place: a recovery can write the events
            raise AppendUncertain(self.change_id, exc, pending=True) from exc

    def _finish_completion(self, data: bytes, suffix: bytes) -> None:
        if not data.startswith(suffix):
            raise EmitPreconditionError("pending completion suffix was modified")
        fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | _BINARY, 0o644)
        try:
            _write_all(fd, memoryview(data)[len(suffix):], "completion append")
            os.fsync(fd)
        finally:
            os.close(fd)
        self._completion_journal.unlink()
        _sync_directory(self._completion_journal.parent)

    def recover_completion(self, *, change: str | None = None) -> bool:
        """Resume an interrupted completion by appending only its validated missing suffix."""
        return self.recover_completion_view(change=change) is not None

    def recover_completion_view(self, *, change: str | None = None) -> ChangeLog | None:
        """`recover_completion`, returning the log value after the recovery (None when
        nothing was pending)."""
        if not directory_at(self.path.parent):
            return None  # Taking the lock would create it for a Change that has nothing here.
        with self._lock, exclusive_file_lock(self._lock_path):
            if not file_at(self._completion_journal):
                return None  # A repeated recovery after success is a no-op.
            try:
                journal = load_json_record(self._completion_journal)
                if (set(journal) != {"schema_version", "prefix_length", "prefix_sha256",
                                     "append_sha256", "append_base64"}
                        or journal["schema_version"] != "completion-journal/v1"
                        or type(journal["prefix_length"]) is not int
                        or journal["prefix_length"] < 0):
                    raise ValueError("invalid completion journal shape")
                data = base64.b64decode(journal["append_base64"], validate=True)
                events = decode_completion(data)
                if change is not None and events[0].change_id != change:
                    raise ValueError("pending completion belongs to another Change")
                current = read_log_bytes(self.path)
                size = journal["prefix_length"]
                prefix, suffix = current[:size], current[size:]
                if (len(prefix) != size or sha256(prefix).hexdigest() != journal["prefix_sha256"]
                        or sha256(data).hexdigest() != journal["append_sha256"]
                        or not data.startswith(suffix)):
                    raise ValueError("completion prefix or append does not match the journal")
            except (ValueError, KeyError, TypeError, OSError) as exc:
                raise EmitPreconditionError(
                    f"pending completion cannot be recovered: {exc}"
                ) from exc
            # The events recompute their Git subject from the journal's original
            # ledger view even if the live file has a torn suffix.
            self._validate_batch(ChangeLog(self.root, self.change_id, prefix), events)
            try:
                self._finish_completion(data, suffix)
            except OSError as exc:
                raise AppendUncertain(self.change_id, exc, pending=True) from exc
            return ChangeLog(self.root, self.change_id, prefix + data)


def _write_all(fd: int, data: memoryview, what: str) -> None:
    """Write every byte of DATA to FD, continuing after a short write."""
    failure: type[OSError] = _NothingWritten
    while data:
        try:
            written = os.write(fd, data)
        except OSError as exc:
            raise failure(f"{what} failed ({exc})") from exc
        if written <= 0 or written > len(data):
            raise failure(f"{what} made no progress")
        failure = OSError
        data = data[written:]


def read_log_value(path: Path) -> bytes | None:
    """The one place a Change log's content is read (None when it has no log yet)."""
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise LogUnreadable(path.parent.name, exc) from exc


def read_log_bytes(path: Path) -> bytes:
    """`read_log_value`, with b"" when the Change has no log yet."""
    content = read_log_value(path)
    return b"" if content is None else content
