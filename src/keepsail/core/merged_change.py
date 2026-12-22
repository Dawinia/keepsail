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
the network play no part; a partial clone is told not to fetch what it lacks.

When the question cannot be answered the finding carries the reason and no commit.
"""
from __future__ import annotations

import os
import shlex
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from keepsail.core.state import ChangeState

__all__ = ["MergeFinding", "archive_command", "find_merge", "merge_details", "merge_notice"]

# The edit gate asks too, and its host stops a hook after a few seconds.
_SECONDS = 4.0


@dataclass(frozen=True)
class MergeFinding:
    """COMMIT merged CHANGE_ID into TARGET; without a commit, REASON says why it cannot
    be told."""

    change_id: str
    target: str | None = None
    commit: str | None = None
    reason: str | None = None


class _Unknown(RuntimeError):
    pass


class _LocalGit:
    """Git commands that only read what this repository already has, within one deadline."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.deadline = time.monotonic() + _SECONDS
        self.env = {**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0"}

    def __call__(self, *args: str) -> bytes:
        try:
            return subprocess.run(
                ["git", *args], cwd=self.root, env=self.env, stdin=subprocess.DEVNULL,
                capture_output=True, check=True,
                timeout=max(0.1, self.deadline - time.monotonic())).stdout
        except subprocess.TimeoutExpired as exc:
            raise _Unknown(f"`git {args[0]}` took too long") from exc
        except (OSError, subprocess.CalledProcessError) as exc:
            raise _Unknown(f"`git {args[0]}` failed") from exc


def find_merge(root: Path, state: ChangeState) -> MergeFinding | None:
    """How STATE's Change was merged; None when it is not known to be merged.

    Only a READY_TO_MERGE Change is looked at. Never raises."""
    if state.current_state != "READY_TO_MERGE":
        return None
    if state.completion_event_id is None or state.current_code_subject is None:
        return None  # completed without a frozen subject: it cannot have a delivery record
    target: str | None = None
    try:
        from keepsail.core.approval import resolve_contract_base_ref
        from keepsail.core.attestation_v4 import attestation_path, parse_v4_line

        git = _LocalGit(root)  # its deadline covers finding the target branch too
        ref, tip = resolve_contract_base_ref(root, seconds=_SECONDS)
        target = _shown(ref)
        path = attestation_path(state.change_id)
        listed = git("ls-tree", "-z", tip, "--", path)
        if not listed:
            return None
        blob = listed.split(b"\t", 1)[0].split()[2].decode("ascii")
        record = parse_v4_line(git("cat-file", "blob", blob))
        delivered = [event["source_event_id"] for event in record["lifecycle"]["lifecycle"]
                     if event["type"] == "implementation_complete"]
        if delivered != [state.completion_event_id]:
            return None
        commit = git("rev-list", "--first-parent", "-1", tip, "--", path).decode("ascii").strip()
        if not commit:
            raise _Unknown("no commit on the target branch accounts for the delivery record")
        _require_known_parents(git, commit)
        return MergeFinding(state.change_id, target, commit)
    except Exception as exc:  # a hint must not fail the command or the gate that shows it
        return MergeFinding(state.change_id, target, reason=str(exc) or type(exc).__name__)


def _require_known_parents(git: _LocalGit, commit: str) -> None:
    """At the edge of a shallow clone a commit seems to add every file it contains."""
    header = git("cat-file", "commit", commit).split(b"\n\n", 1)[0]
    has_parent = any(line.startswith(b"parent ") for line in header.split(b"\n"))
    if has_parent and not git("rev-list", "--parents", "-1", commit).split()[1:]:
        raise _Unknown("the delivery record is on the target branch, but this shallow clone "
                       "lacks the history that tells which commit merged it; run "
                       "`git fetch --unshallow`")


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


def merge_notice(root: Path, finding: MergeFinding) -> str | None:
    """What a person must be told about a merged Change; None when no merge was found.
    The command stands alone on the last line."""
    if finding.commit is None:
        return None
    return (f"Change {finding.change_id} was merged into {finding.target} in commit "
            f"{finding.commit}, but is not archived here. To archive it, a human runs:\n"
            f"{archive_command(root, finding.change_id, finding.commit)}")


def merge_details(root: Path, finding: MergeFinding | None) -> dict[str, str | None] | None:
    """The same for structured output."""
    if finding is None:
        return None
    return {"change_id": finding.change_id, "target": finding.target, "commit": finding.commit,
            "archive_command": (archive_command(root, finding.change_id, finding.commit)
                                if finding.commit else None),
            "reason": finding.reason}
