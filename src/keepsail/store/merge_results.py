"""Whether a Change's delivery was found on the target branch: the recorded answer.

One small derived file in the Change's directory, disposable like the other caches: it
is not an event and proves nothing. The answer is stored with exactly what it depends on
(SUBJECT: the target commit, the completion, the rule); for any other subject, or when the
file is damaged, there is no recorded answer and the caller looks in Git again.
"""
from __future__ import annotations

import json
from pathlib import Path

from keepsail.core.git_facts import is_object_id
from keepsail.store import _atomic, _layout, _summary

VERSION = "merge-result/v1"


def recall(root: Path, change_id: str, subject: dict[str, str]) -> tuple[str | None] | None:
    """The recorded answer for SUBJECT: `(commit,)`, `(None,)` for not merged, or None
    when nothing is recorded for it."""
    data = _summary._load(_layout.merge_result(root, change_id))
    if not isinstance(data, dict) or "commit" not in data:
        return None
    commit = data["commit"]
    if data != _content(subject, commit) or not (commit is None or is_object_id(commit)):
        return None
    return (commit,)


def record(root: Path, change_id: str, subject: dict[str, str], commit: str | None) -> None:
    """Best effort, without a lock: an answer that is not stored is only found again, and
    one that two writers damaged does not match its checksum."""
    data = json.dumps(_content(subject, commit), sort_keys=True).encode("utf-8")
    try:
        _atomic.replace_bytes(_layout.merge_result(root, change_id), data)
    except OSError:
        pass


def _content(subject: dict[str, str], commit: str | None) -> dict[str, object]:
    return _summary.sealed({"version": VERSION, "subject": subject, "commit": commit})
