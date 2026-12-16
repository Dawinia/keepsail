"""Reading the derived caches of the Change records: private to `keepsail.store`.

Two caches exist, both disposable:

- a Change's summary, next to its log: what the log folds to, with the size of the
  log content it was folded from;
- the list of finished Changes: which Changes have reached a terminal state. No
  event leaves a terminal state, so an entry never becomes wrong; a missing entry
  only means that Change is looked at like any other.

Both are decoded strictly and the same way for every reader: anything that is not
exactly the current structure counts as no cache, and the reader goes to the log.
Much of a summary is what the log's payloads held, to any depth, so a summary also
carries a checksum of its whole content: damage anywhere in it shows, whether or not
the damaged part has a form of its own to check. It finds damage, not forgery.
This module only reads, and stays light because the PreToolUse hook loads it.
"""
from __future__ import annotations

import json
import zlib
from collections.abc import Callable
from pathlib import Path
from typing import Any, get_args

from keepsail.core.conclusion_shape import ConclusionShapeError, check_shape
from keepsail.core.events import ActorType, Framework
from keepsail.core.report_facts import REPORT_SUMMARY_VERSION
from keepsail.core.state import STATES, TERMINAL_STATES, ChangeState
from keepsail.store import _layout

# Raise it whenever what a summary holds changes, at any depth: an older one is then
# folded again instead of being read as the current form.
SUMMARY_VERSION = "change-summary/v2"
_UNSEALED_VERSION = "change-summary/v1"  # before summaries had a checksum
FINISHED_VERSION = "finished-changes/v1"

# The fields a terminal Change keeps in its summary (and `status --all` shows for it).
SUMMARY_FIELDS = ("change_id", "current_state", "framework", "last_event_id", "last_event_type",
                  "last_event_at", "description", "pr_url", "merge_commit_sha")


def _text(value: object) -> bool:
    return isinstance(value, str)


def _state(value: object) -> bool:
    return isinstance(value, str) and value in STATES


def _framework(value: object) -> bool:
    return isinstance(value, str) and value in get_args(Framework)


def _optional_text(value: object) -> bool:
    return value is None or isinstance(value, str)


def _mapping(value: object) -> bool:
    return isinstance(value, dict)


def _optional_mapping(value: object) -> bool:
    return value is None or isinstance(value, dict)


def _mappings(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(item, dict) for item in value)


def _texts(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _counts(value: object) -> bool:
    return isinstance(value, dict) and all(type(n) is int for n in value.values())


# Every field of `ChangeState` with what it must be (a test keeps the two in step).
STATE_FIELDS: dict[str, Callable[[object], bool]] = {
    "change_id": _text,
    "current_state": _state,
    "framework": _framework,
    "last_event_id": _text,
    "last_event_type": _text,
    "last_event_at": _text,
    "event_counts": _counts,
    "description": _text,
    "tier": _optional_text,
    "scope": _mapping,
    "pr_url": _optional_text,
    "merge_commit_sha": _optional_text,
    "redeclaration_history": _mappings,
    "plan_artifacts": _texts,
    "effective_approval": _optional_mapping,
    "legacy_plan_approval": _optional_mapping,
    "pending_revision": _optional_mapping,
    "implementation_assessments": _mappings,
    "coverage_manifest": _mappings,
    "current_code_subject": _optional_mapping,
    "no_review_decision": _optional_mapping,
    "evidence_references": _mappings,
}


def decode_state(change_id: str, record: object) -> ChangeState | None:
    """The state a summary records for CHANGE_ID (full while unfinished, the slim
    fields once terminal), or None when any field is missing, extra or malformed."""
    if not isinstance(record, dict) or record.get("change_id") != change_id:
        return None
    current = record.get("current_state")
    if not _state(current):
        return None
    names = set(SUMMARY_FIELDS) if current in TERMINAL_STATES else set(STATE_FIELDS)
    if set(record) != names or not all(STATE_FIELDS[name](record[name]) for name in names):
        return None
    return ChangeState(**record)


def _report_event(value: dict[str, Any]) -> bool:
    return ({"id", "type", "ts", "actor", "payload"} <= set(value)
            <= {"id", "type", "ts", "actor", "payload", "change_id"}
            and all(_text(value[name]) for name in value if name not in ("actor", "payload"))
            and _texts(value["actor"]) and len(value["actor"]) == 2
            and value["actor"][0] in get_args(ActorType)
            and _mapping(value["payload"]))


def _acceptance(value: object) -> bool:
    return (isinstance(value, dict) and set(value) == {"event_id", "actor", "ts", "payload"}
            and _text(value["event_id"]) and _text(value["ts"]) and _mapping(value["payload"])
            and isinstance(value["actor"], dict)
            and set(value["actor"]) == {"type", "identifier"}
            and all(_text(item) for item in value["actor"].values())
            and value["actor"]["type"] in get_args(ActorType))


def _report(value: object) -> bool:
    return (isinstance(value, dict)
            and set(value) == {"version", "events", "other_ts", "acceptance"}
            and value["version"] == REPORT_SUMMARY_VERSION
            and _mappings(value["events"]) and all(_report_event(e) for e in value["events"])
            and isinstance(value["other_ts"], list)
            and all(_text(t) or (_texts(t) and len(t) == 2) for t in value["other_ts"])
            and (value["acceptance"] is None or _acceptance(value["acceptance"])))


def _checks(value: object) -> bool:
    return isinstance(value, dict) and all(
        isinstance(item, dict) and set(item) == {"event_id", "check_conclusions"}
        and _text(item["event_id"]) and usable_conclusions(item["check_conclusions"])
        for item in value.values())


def usable_conclusions(value: object) -> bool:
    try:
        check_shape(value)
    except (ConclusionShapeError, TypeError):  # TypeError: an unhashable value in a key
        return False
    return True


def _names_another_change(report: dict[str, Any]) -> bool:
    """Whether the log also held events of another Change (`core.report_facts` keeps
    their id). It then stands for no state; older releases recorded one anyway."""
    return (any("change_id" in event for event in report["events"])
            or any(isinstance(item, list) for item in report["other_ts"]))


def _checksum(summary: dict[str, Any]) -> int | None:
    """None for content nested too deeply to be written by anything here."""
    content = {name: value for name, value in summary.items() if name != "checksum"}
    try:
        return zlib.crc32(json.dumps(content, sort_keys=True).encode("utf-8"))
    except RecursionError:
        return None


def sealed(summary: dict[str, Any]) -> dict[str, Any]:
    """SUMMARY with the checksum of its content, as it is stored."""
    return {**summary, "checksum": _checksum(summary)}


def _whole(data: dict[str, Any]) -> bool:
    """Whether DATA is undamaged. Without a checksum only a finished Change's summary
    can tell: each field of its state has a form, which is checked. Refusing those too
    would have the hook fold every past Change's log after an upgrade."""
    if data["version"] == _UNSEALED_VERSION and "checksum" not in data:
        return isinstance(data["state"], dict) and data["state"].get("current_state") in [
            *TERMINAL_STATES]
    return (data["version"] == SUMMARY_VERSION and type(data.get("checksum")) is int
            and data["checksum"] == _checksum(data))


def _load(path: Path) -> object:
    """The JSON value of a cache file, or None when it cannot be read or parsed."""
    try:
        return json.loads(path.read_bytes().decode("utf-8"))
    except (OSError, ValueError, RecursionError):
        return None


def read_summary(root: Path, change_id: str) -> dict[str, Any] | None:
    """The Change's stored summary, or None unless it is whole and every field is as
    written now.

    Whether it is current is the caller's question: `log_size` must equal the size
    of the log it stands for."""
    data = _load(_layout.change_summary(root, change_id))
    if (not isinstance(data, dict)
            or set(data) - {"checksum"} != {"version", "log_size", "state", "report", "checks"}
            or not _whole(data)
            or type(data["log_size"]) is not int
            or not (data["state"] is None or decode_state(change_id, data["state"]))
            or not _report(data["report"]) or not _checks(data["checks"])
            or (data["state"] is not None and _names_another_change(data["report"]))):
        return None
    return data


def read_finished(root: Path) -> frozenset[str] | None:
    """The Changes recorded as finished, or None when there is no usable list."""
    data = _load(_layout.finished_changes(root))
    if (not isinstance(data, dict) or set(data) != {"version", "changes"}
            or data["version"] != FINISHED_VERSION or not _texts(data["changes"])):
        return None
    return frozenset(data["changes"])
