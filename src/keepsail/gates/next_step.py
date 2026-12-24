"""What to do next about a Change: the one answer every surface shows.

A Change's state comes from its own log, and a merge on the host never reaches that log.
So the state alone cannot say what is next once a Change is READY_TO_MERGE: that also
depends on whether Git already holds the merge (``core.merged_change``). ``next_step``
puts the two together. ``status``, ``change resume``, the session starts and the edit
gate ask here and only differ in how they show it.

Nothing here decides an edit, writes an event or raises.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from keepsail.core.merged_change import archive_command, find_merge
from keepsail.core.state import ChangeState
from keepsail.gates.decisions import SUGGESTIONS
from keepsail.store import governing, merge_results

__all__ = ["NextStep", "merged_changes", "next_step"]


@dataclass(frozen=True)
class NextStep:
    """TEXT is for people; for a merged Change its last line is the archive command alone."""

    text: str | None
    merged: dict[str, str | None] | None = None
    """For structured output: the `target` it is merged into, the `commit` that last
    changed its record there and the `archive_command`, or the `reason` why it cannot be
    told. None when it is not known to be merged."""

    @property
    def is_merged(self) -> bool:
        return self.merged is not None and self.merged["commit"] is not None


def next_step(root: Path, state: ChangeState) -> NextStep:
    usual = SUGGESTIONS.get(state.current_state)
    finding = find_merge(root, state, merge_results)
    if finding is None:
        return NextStep(usual)
    command = archive_command(root, state.change_id, finding.commit) if finding.commit else None
    merged = {"change_id": state.change_id, "target": finding.target, "commit": finding.commit,
              "archive_command": command, "reason": finding.reason}
    if command is None:
        return NextStep(usual, merged)
    return NextStep(f"Change {state.change_id} is merged into {finding.target} (its delivery "
                    f"record was last changed there in {finding.commit}), but is not archived "
                    f"here. To archive it, a human runs:\n{command}", merged)


def merged_changes(root: Path, *, besides: str | None = None) -> list[NextStep]:
    """The unfinished Changes here that are already merged, leaving out BESIDES, which the
    caller shows itself. While `KEEPSAIL_CHANGE_ID` names an unfinished Change, only that
    one is looked at."""
    named = os.environ.get("KEEPSAIL_CHANGE_ID")
    if besides is not None and named == besides:
        return []
    try:
        states = governing.unfinished_changes(root)
    except (governing.NotEstablished, OSError):
        return []
    states = [state for state in states if state.change_id == named] or states
    steps = [next_step(root, state) for state in states if state.change_id != besides]
    return [step for step in steps if step.is_merged]
