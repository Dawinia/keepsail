"""Whether a target commit holds the delivery of a Change's completion now in force.

A delivery record (``attestation/v4``) names the ``implementation_complete`` event it was
written for. A Change is merged when the record on the target names the last completion in
the local log: a record written again for that completion is the same delivery, a record of
an earlier completion is another one. The record is decisive; whether the code came with it
is the merge gate's concern and is not checked again. Only local Git objects are looked at.
What cannot be read raises: it is never an answer.
"""
from __future__ import annotations

from pathlib import Path

from keepsail.core.attestation_v4 import attestation_path, parse_v4_line
from keepsail.core.change_log import ChangeLog
from keepsail.core.git_objects import optional_regular_blob_bytes
from keepsail.core.review_verdict import read_change_events
from keepsail.core.scope_match import GitScopeError, _git


def delivering_commit(root: Path, log: ChangeLog, target: str) -> str | None:
    """The newest commit in the first-parent history of TARGET (a full commit id) that
    changed the record, or None when TARGET does not hold this delivery.

    Raises ``ApprovalError`` or ``GitScopeError`` when that cannot be told."""
    path = attestation_path(log.change_id)
    data = optional_regular_blob_bytes(root, target, path)
    if data is None:
        return None
    completions = [e.event_id for e in read_change_events(log)
                   if e.type == "implementation_complete"]
    delivered = [row["source_event_id"] for row in parse_v4_line(data)["lifecycle"]["lifecycle"]
                 if row["type"] == "implementation_complete"]
    if delivered != completions[-1:]:
        return None
    if _git(root, "rev-parse", "--is-shallow-repository").strip() != "false":
        raise GitScopeError("this shallow clone lacks the history that names the merge commit; "
                            "run `git fetch --unshallow`")
    return _git(root, "rev-list", "--first-parent", "-1", target, "--", path).strip()
