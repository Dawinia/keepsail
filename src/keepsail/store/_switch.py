"""The one-time switch from the single `.harness/events.jsonl` to per-Change logs.

Private to `keepsail.store` (the Change records' owner); public through
`keepsail.store.changes`.

Plan docs/plans/2026-12-06-delivery-cost-from-axioms.md C1.4 (owner decision
2026-12-06/07): history is not migrated. The former single log is read exactly
once, here, to decide whether the switch can happen:

- no former log, or one in which every Change is terminal: write the switch
  record and use per-Change logs from then on;
- a former log with unfinished Changes: refuse and list them. Finish or abandon
  them with the previous release, or the owner confirms abandoning them
  (`keepsail state switch --abandon-open`), which is recorded;
- a former log that cannot be read: refuse; nothing is guessed.

After the switch record exists the former log is neither read nor checked.
"""
from __future__ import annotations

import json
import os
import tempfile
from hashlib import sha256
from pathlib import Path
from typing import Any

from keepsail.core.clock import utc_now_iso
from keepsail.store import _layout
from keepsail.store._lock import exclusive_file_lock

SWITCH_VERSION = "per-change-log-switch/v1"


class LogSwitchError(RuntimeError):
    """The workspace cannot switch to per-Change logs yet."""

    def __init__(self, message: str, hint: str, open_changes: list[str] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.open_changes = open_changes or []

    def __str__(self) -> str:
        return f"{self.message}. {self.hint}"


def switch_recorded(root: Path) -> bool:
    """Whether this workspace has switched to per-Change logs."""
    return _layout.switch_record(root).is_file()


def read_switch_record(root: Path) -> dict[str, Any] | None:
    """The switch record, or None before the switch."""
    path = _layout.switch_record(root)
    if not path.is_file():
        return None
    record: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return record


def open_legacy_changes(root: Path) -> tuple[str | None, list[str]]:
    """(sha256 of the former log or None, unfinished Changes in it)."""
    legacy = _layout.legacy_log(root)
    if not os.path.lexists(legacy):
        return None, []
    if legacy.is_symlink() or not legacy.is_file():
        # A directory, a dangling or any symlink is not an absent former log:
        # it may stand for history that cannot be read here.
        raise LogSwitchError(
            "the former event log .harness/events.jsonl cannot be read (not a regular file)",
            "Make it a readable regular file or remove it deliberately; nothing was changed.")
    try:
        content = legacy.read_bytes()
    except OSError as exc:
        raise LogSwitchError(
            f"the former event log .harness/events.jsonl cannot be read ({exc})",
            "Make it readable or inspect it with the previous keepsail release; "
            "nothing was changed.") from exc
    digest = sha256(content).hexdigest()
    if not content.strip():
        return digest, []
    # The former log is folded by the previous release's reader (frozen copy):
    # it legitimately holds attestation/v2 lines and recovery envelopes that the
    # current per-Change reader refuses.
    from keepsail.core.state import TERMINAL_STATES
    from keepsail.store._legacy_log import legacy_states

    try:
        states = legacy_states(content.decode("utf-8"))
    except Exception as exc:  # any failure to read history refuses the switch
        raise LogSwitchError(
            f"the former event log .harness/events.jsonl cannot be read ({exc})",
            "Inspect it with the previous keepsail release; nothing was changed.") from exc
    return digest, sorted(cid for cid, cs in states.items()
                          if cs.current_state not in TERMINAL_STATES)


def _write_record(root: Path, record: dict[str, Any]) -> None:
    """Publish the record atomically; called only while holding the switch lock."""
    path = _layout.switch_record(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".switch.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tmp:
            tmp.write(json.dumps(record, sort_keys=True, indent=2) + "\n")
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def _drop_unlogged_index_entries(root: Path) -> None:
    """Drop every state.yaml Change entry that has no per-Change log.

    Run while holding the switch lock and BEFORE the switch record is published:
    the former index's entries (including Changes the owner abandoned with the
    former log) must never reach the PreToolUse hook or the active-Change pick, and
    a crash between the two steps leaves no record, so the next run decides (and
    drops) again. Lock order is switch -> state; no state-lock holder waits for
    the switch lock (post_emit decides the switch before taking the state lock).
    """
    from keepsail.store._index import read_entries, write_entries

    path = _layout.state_index(root)
    if not path.exists():
        return
    with exclusive_file_lock(_layout.state_lock(root)):
        if not path.exists():
            return
        entries = read_entries(path)
        kept = {cid: record for cid, record in entries.items()
                if isinstance(cid, str) and _has_log(root, cid)}
        write_entries(path, kept)


def _has_log(root: Path, change_id: str) -> bool:
    try:
        return _layout.change_log(root, change_id).is_file()
    except ValueError:
        return False


def ensure_switched(root: Path) -> None:
    """Return when per-Change logs are in use; raise LogSwitchError otherwise.

    The decision is serialized by a lock under .harness/changes/ and the record
    is re-checked once the lock is held, so concurrent first runs decide once.
    """
    if switch_recorded(root):
        return
    with exclusive_file_lock(_layout.switch_lock(root)):
        if switch_recorded(root):
            return
        _decide(root)


def _decide(root: Path) -> None:
    digest, open_changes = open_legacy_changes(root)
    if open_changes:
        raise LogSwitchError(
            "the former event log .harness/events.jsonl has unfinished Changes: "
            + ", ".join(open_changes),
            "Finish or abandon them with the previous keepsail release, or, as the owner, "
            "run `keepsail state switch --abandon-open` to leave them behind.",
            open_changes)
    _drop_unlogged_index_entries(root)
    _write_record(root, {"version": SWITCH_VERSION, "decided_at": utc_now_iso(),
                         "legacy_sha256": digest, "abandoned": [], "owner_confirmation": None})


def switch_abandoning(root: Path, *, confirmed: list[str],
                       confirmation: str) -> dict[str, Any]:
    """The owner leaves the former log's unfinished Changes behind (recorded).

    `confirmed` is the exact list of unfinished Changes the owner was shown and
    confirmed. The former log is re-read under the switch lock; if its
    unfinished set differs from `confirmed` (another process changed it in
    between), nothing is recorded and LogSwitchError is raised. An empty
    `confirmed` list is accepted only when nothing is unfinished.
    """
    with exclusive_file_lock(_layout.switch_lock(root)):
        existing = read_switch_record(root)
        if existing is not None:
            return existing
        record = _decide_abandoning(root, sorted(confirmed), confirmation)
    return record


def _decide_abandoning(root: Path, confirmed: list[str],
                       confirmation: str) -> dict[str, Any]:
    digest, open_changes = open_legacy_changes(root)
    if open_changes != confirmed:
        raise LogSwitchError(
            "the former event log's unfinished Changes changed since the owner confirmed "
            f"(confirmed: {', '.join(confirmed) or 'none'}; now: "
            f"{', '.join(open_changes) or 'none'})",
            "Nothing was recorded; run `keepsail state switch --abandon-open` again.",
            open_changes)
    record = {"version": SWITCH_VERSION, "decided_at": utc_now_iso(), "legacy_sha256": digest,
              "abandoned": open_changes, "owner_confirmation": confirmation if open_changes
              else None}
    _drop_unlogged_index_entries(root)
    _write_record(root, record)
    return record
