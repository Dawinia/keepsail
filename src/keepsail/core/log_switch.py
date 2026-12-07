"""The one-time switch from the single `.harness/events.jsonl` to per-Change logs.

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
from hashlib import sha256
from pathlib import Path
from typing import Any

from keepsail.core.clock import utc_now_iso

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


def switch_record_path(root: Path) -> Path:
    return root / ".harness" / "changes" / ".switch.json"


def _legacy(root: Path) -> Path:
    return root / ".harness" / "events.jsonl"


def open_legacy_changes(root: Path) -> tuple[str | None, list[str]]:
    """(sha256 of the former log or None, unfinished Changes in it)."""
    legacy = _legacy(root)
    if not legacy.is_file():
        return None, []
    content = legacy.read_bytes()
    digest = sha256(content).hexdigest()
    if not content.strip():
        return digest, []
    from keepsail.core.events import effective_event_lines, parse_event_line
    from keepsail.core.reducer import derive_state_from_lines
    from keepsail.core.state import TERMINAL_STATES

    try:
        lines = list(effective_event_lines(
            content.decode("utf-8").splitlines(keepends=True)))
        # Strict: a line that does not parse as an event could hold an
        # unfinished Change, so it refuses the switch instead of being skipped.
        for number, line in enumerate(lines, start=1):
            if line.strip():
                try:
                    parse_event_line(line)
                except Exception as exc:
                    raise ValueError(f"line {number}: {exc}") from exc
        states = derive_state_from_lines(lines, _effective=True)
    except Exception as exc:  # any failure to read history refuses the switch
        raise LogSwitchError(
            f"the former event log .harness/events.jsonl cannot be read ({exc})",
            "Inspect it with the previous keepsail release; nothing was changed.") from exc
    return digest, sorted(cid for cid, cs in states.items()
                          if cs.current_state not in TERMINAL_STATES)


def _write_record(root: Path, record: dict[str, Any]) -> None:
    path = switch_record_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(".switch.json.tmp")
    tmp.write_text(json.dumps(record, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def ensure_switched(root: Path) -> None:
    """Return when per-Change logs are in use; raise LogSwitchError otherwise."""
    if switch_record_path(root).is_file():
        return
    digest, open_changes = open_legacy_changes(root)
    if open_changes:
        raise LogSwitchError(
            "the former event log .harness/events.jsonl has unfinished Changes: "
            + ", ".join(open_changes),
            "Finish or abandon them with the previous keepsail release, or, as the owner, "
            "run `keepsail state switch --abandon-open` to leave them behind.",
            open_changes)
    _write_record(root, {"version": SWITCH_VERSION, "decided_at": utc_now_iso(),
                         "legacy_sha256": digest, "abandoned": [], "owner_confirmation": None})


def switch_abandoning(root: Path, *, confirmation: str) -> dict[str, Any]:
    """The owner leaves the former log's unfinished Changes behind (recorded)."""
    if switch_record_path(root).is_file():
        existing: dict[str, Any] = json.loads(
            switch_record_path(root).read_text(encoding="utf-8"))
        return existing
    digest, open_changes = open_legacy_changes(root)
    record = {"version": SWITCH_VERSION, "decided_at": utc_now_iso(), "legacy_sha256": digest,
              "abandoned": open_changes, "owner_confirmation": confirmation if open_changes
              else None}
    _write_record(root, record)
    return record
