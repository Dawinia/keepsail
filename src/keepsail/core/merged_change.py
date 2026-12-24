"""Whether a completed Change has already been merged, from local Git objects only.

A pull request merged on the host leaves nothing in the Change's log: the log lives in
the developer's checkout and stays READY_TO_MERGE until someone runs
``keepsail on-merge``. What the merge does leave, once fetched, is the Change's
delivery record on the target branch. This module looks for it and says which commit
brought it there and which command archives the Change. It never emits anything.

Merged means: the target branch holds the Change's attestation/v4 and that record is
about the completion in force here, named by its ``implementation_complete`` event. A
record of an earlier completion is not this delivery, even of the same content. The
commit is the newest one on the target branch's own first-parent history that changed
the record: the merge commit, or the squash commit. Branch names, commit messages and
the network play no part; a partial clone is told not to fetch what it lacks. Objects are
read as they are stored, so a local replace ref (``git replace``) or graft plays no part
either.

The answer is settled for one target commit and one completion, so a caller may pass a
MEMORY that keeps it; a new target commit or completion asks Git again.

When the question cannot be answered the finding carries the reason and no commit.
"""
from __future__ import annotations

import os
import shlex
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from keepsail.core.scope_match import GitScopeError, _git_bytes
from keepsail.core.state import ChangeState

__all__ = ["Memory", "MergeFinding", "archive_command", "find_merge"]

# Raise it whenever `_look` may answer differently for the same repository content.
RULE = "delivery-on-target/v1"


class Memory(Protocol):
    """Keeps settled answers (`store.merge_results`)."""

    def recall(self, root: Path, change_id: str, subject: dict[str, str]
               ) -> tuple[str | None] | None: ...

    def record(self, root: Path, change_id: str, subject: dict[str, str],
               commit: str | None) -> None: ...


@dataclass(frozen=True)
class MergeFinding:
    """COMMIT merged CHANGE_ID into TARGET; without a commit, REASON says why it cannot
    be told."""

    change_id: str
    target: str | None = None
    commit: str | None = None
    reason: str | None = None


@contextmanager
def _git_told(**settings: str) -> Iterator[None]:
    """Every Git command started meanwhile, by whichever module, gets SETTINGS."""
    before = {name: os.environ.get(name) for name in settings}
    os.environ.update(settings)
    try:
        yield
    finally:
        for name, value in before.items():
            if value is None:
                del os.environ[name]
            else:
                os.environ[name] = value


# Read the objects this repository has, as they are: a partial clone does not fetch what
# it lacks, and no replace ref puts another object in the place of the one asked for.
_ONLY_STORED_OBJECTS = {"GIT_NO_LAZY_FETCH": "1", "GIT_NO_REPLACE_OBJECTS": "1"}


def find_merge(root: Path, state: ChangeState, memory: Memory | None = None
               ) -> MergeFinding | None:
    """How STATE's Change was merged; None when it is not known to be merged.

    Only a READY_TO_MERGE Change is looked at. Never raises."""
    if state.current_state != "READY_TO_MERGE":
        return None
    if state.completion_event_id is None or state.current_code_subject is None:
        return None  # completed without a frozen subject: it cannot have a delivery record
    try:
        with _git_told(**_ONLY_STORED_OBJECTS):
            return _find(root, state, state.completion_event_id, memory)
    except Exception as exc:  # a hint must not fail the command or the gate that shows it
        return MergeFinding(state.change_id, reason=str(exc) or type(exc).__name__)


def _find(root: Path, state: ChangeState, completion: str, memory: Memory | None
          ) -> MergeFinding | None:
    from keepsail.core.approval import resolve_contract_base_ref
    from keepsail.core.git_facts import object_interpretation_stable

    ref, tip = resolve_contract_base_ref(root)
    subject = {"target_commit": tip, "completion": completion, "rule": RULE}
    # In a shallow clone the same commit can come to mean another history: nothing is
    # settled there. The same check also passes over a repository with replace refs or
    # grafts, which cannot change this answer; there it is only found again.
    settled = memory if object_interpretation_stable(root) else None
    known = settled.recall(root, state.change_id, subject) if settled else None
    if known is None:
        known = (_look(root, state.change_id, completion, tip),)
        if settled:
            settled.record(root, state.change_id, subject, known[0])
    return MergeFinding(state.change_id, _shown(ref), known[0]) if known[0] else None


def _look(root: Path, change_id: str, completion: str, tip: str) -> str | None:
    """The commit that brought the delivery of COMPLETION into the history of TIP, or None
    when TIP does not hold it. Raises when that cannot be told."""
    from keepsail.core.attestation_v4 import attestation_path, parse_v4_line
    from keepsail.core.git_objects import optional_blob_id

    path = attestation_path(change_id)
    blob = optional_blob_id(root, tip, path)
    if blob is None:
        return None
    # A process of its own: the shared batch reader may have been started before, without
    # the restriction to stored objects, or would keep it for what is read afterwards.
    record = parse_v4_line(_git_bytes(root, "cat-file", "blob", blob))
    delivered = [event["source_event_id"] for event in record["lifecycle"]["lifecycle"]
                 if event["type"] == "implementation_complete"]
    if delivered != [completion]:
        return None
    with _git_told(GIT_GRAFT_FILE=os.devnull):  # the parents the commits themselves name
        commit = _git_bytes(root, "rev-list", "--first-parent", "-1", tip, "--", path)
        merged = commit.decode("ascii").strip()
        cut = _history_is_cut_at(root, merged)
    if cut:
        raise GitScopeError(
            "the delivery record is on the target branch, but this shallow clone lacks the "
            "history that tells which commit merged it; run `git fetch --unshallow`")
    return merged


def _history_is_cut_at(root: Path, commit: str) -> bool:
    """At the edge of a shallow clone a commit seems to add every file it contains."""
    header = _git_bytes(root, "cat-file", "commit", commit).split(b"\n\n", 1)[0]
    has_parent = any(line.startswith(b"parent ") for line in header.split(b"\n"))
    return has_parent and not _git_bytes(root, "rev-list", "--parents", "-1", commit).split()[1:]


def _shown(ref: str) -> str:
    if ref == "refs/remotes/origin/HEAD":
        return "the default branch of origin"
    return ref.removeprefix("refs/remotes/").removeprefix("refs/heads/")


def _program() -> list[str]:
    """How to start this very installation again.

    The `keepsail` beside the console script that is running (its own or the hook's).
    Started any other way, there is no such script to trust: another installation's may
    be in the interpreter's scripts directory or on PATH. Then it is this interpreter,
    told not to import from the directory the command is run in."""
    suffix = ".exe" if os.name == "nt" else ""
    running = Path(sys.argv[0])
    if running.name.removesuffix(suffix) in {"keepsail", "keepsail-hook"}:
        beside = running.resolve().parent / ("keepsail" + suffix)
        if beside.is_file():
            return [beside.as_posix()]
    return [Path(sys.executable).as_posix(), "-c",
            "import sys; sys.path[:] = [p for p in sys.path if p]; "
            "from keepsail.cli import main; main()"]


def archive_command(root: Path, change_id: str, commit: str) -> str:
    """The complete command that archives the Change, for a POSIX shell (Git Bash on
    Windows). It is valid in PowerShell too while no part of it needs quoting."""
    return shlex.join([*_program(), "--workspace", root.resolve().as_posix(), "on-merge",
                       "--commit", commit, "--change", change_id])
