"""`on-merge` command — records that a Change was merged, which archives it.

Without `--commit` a person runs it where the Change was developed, after fetching:
every READY_TO_MERGE Change (or the one named by `--change`) whose latest completion has
its delivery record on the target branch is archived (`core.delivery_on_target`). One that
is not merged is named and left alone; one that cannot be told or recorded, or whose log
changed between the check and the write, is refused with the reason; one whose write failed
halfway is uncertain. Neither stops the others, and both make the command exit 1. The
report on the Changes is an envelope with `--json`, also when it exits 1: `target_branch`
and one `changes` entry per Change (`result` is `archived`, `not_merged`, `refused` or
`uncertain`). An invalid slug, a usage error (exit 2) and a missing `.harness/` (exit 3)
give plain text.

With `--commit` the commit is recorded as given, by the `ci` actor.

Per cli-command-surface §`on-merge` + Phase 13 plan Task 13.6 (reconcile #1/#2).

Flow with `--commit`:

1. `find_harness_root` → exit 3 if no `.harness/`.
2. Resolve `change_id`: explicit `--change <slug>` (CI passes
   ``${{ github.head_ref }}`` = branch = slug, VISION convention) → fallback
   parse of the merge-commit subject (`Merge pull request #N from owner/branch`)
   → unresolved → exit 1 (actionable). NOT ``governing_change`` (meaningless
   in CI; OI-1 branch-inference deferral is scoped to local commands only).
3. Emit `merged{change_id, merge_commit_sha}` via the strict append +
   `changes.refresh`. ``merged`` transitions the change directly
   to ARCHIVED (the L1 write-back step has been retired — there is no post-merge
   sensor dispatch).
4. Output the **frozen** `data` schema per cli-surface §on-merge data:
   `commit_sha` / `change_id` / `events_emitted: ["merged"]`.

Exit codes (cli-command-surface §`on-merge`):
- 0 — happy path.
- 1 — change_id resolution failed (neither `--change` nor a parseable merge-commit
  subject). NO `--json` envelope (matches verify's HarnessNotInitialized + Phase
  12 `pr validate`'s 3/4 patterns: 0/2 emit envelope; 1/3/4 do not).
- 3 — `.harness/` missing. NO envelope.
- 5 — reserved (concurrency conflict; no v0.1 path actually exits 5).
"""

from __future__ import annotations

import contextlib
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import click

from keepsail.cli.errors import format_error
from keepsail.cli.output import json_envelope
from keepsail.core.canonical_record import ApprovalError
from keepsail.core.clock import utc_now_iso
from keepsail.core.delivery_on_target import delivering_commit
from keepsail.core.emit_validation import EmitPreconditionError
from keepsail.core.events import Actor, Event
from keepsail.core.git_subject import resolve_contract_base_ref
from keepsail.core.identity import resolve_identity
from keepsail.core.paths import (
    HarnessNotInitialized,
    find_harness_root,
)
from keepsail.core.program_output import run_text
from keepsail.core.scope_match import GitScopeError, _git
from keepsail.core.slug import SlugError, validate_slug
from keepsail.core.ulid import new_event_id
from keepsail.exit_codes import (
    EXIT_GENERIC,
    EXIT_NO_CONFIG,
    EXIT_OK,
)
from keepsail.store import changes
from keepsail.store.changes import ChangeLog

# Subject pattern for the GitHub merge-commit message fallback. The capture is
# greedy-everything-up-to-trailing-whitespace (NOT split on `/`) so an `/`-
# containing branch name like `feature/foo` is captured intact rather than
# silently truncated. Whether the captured value is a VALID slug (kebab-case,
# no `/`) is enforced separately downstream by `validate_slug` — capturing-then-
# rejecting yields a clean actionable error rather than a silent slug munge.
_MERGE_COMMIT_SUBJECT_RE = re.compile(
    r"^Merge pull request #\d+ from [^/]+/(.+?)\s*$"
)


def _parse_merge_commit_branch(root: Path, sha: str) -> str | None:
    """Best-effort: extract branch name from a merge-commit subject.

    Runs ``git log -1 --format=%s <sha>`` (argv list, ``shell=False``). Returns
    the captured branch slug on a clean match; ``None`` on any failure (git
    missing / not-a-repo / SHA unknown / subject not UTF-8 or not a merge-commit
    pattern).

    Caller treats ``None`` as "fallback failed" and exits 1 with the actionable
    "pass --change explicitly" message — never re-raises.
    """
    try:
        out = run_text(["git", "log", "-1", "--format=%s", sha], cwd=root, check=True)
    except (subprocess.CalledProcessError, OSError, UnicodeDecodeError):
        return None
    m = _MERGE_COMMIT_SUBJECT_RE.match(out.stdout.strip())
    return m.group(1) if m else None


def _resolve_change_id(root: Path, commit_sha: str, change: str | None) -> str | None:
    """Strict-order resolver: explicit ``--change`` → merge-commit-subject parse.

    Returns the resolved slug or ``None`` if both legs miss. The first success
    wins; the fallback is NOT attempted when ``change`` is given (this is what
    makes ``--change`` the production path that an unparseable subject cannot
    poison).
    """
    if change:
        return change
    return _parse_merge_commit_branch(root, commit_sha)


_PRECONDITION_HINT = (
    "Inspect `keepsail status` and `knowledge check` for the named "
    "precondition; do not disable current policy."
)


def _emit_merged(root: Path, change_id: str, commit_sha: str, actor: Actor,
                 based_on: ChangeLog | None = None) -> ChangeLog:
    """Strict-emit a ``merged`` event, only while the log is still BASED_ON if given.

    Payload key is ``merge_commit_sha`` (reducer SSOT — see
    ``core/reducer.py``: ``elif ev.type == "merged": cs.merge_commit_sha = …``).
    The ``data.commit_sha`` field on the envelope is a separate, frozen output
    field per cli-surface §on-merge data.
    """
    ev = Event(
        event_id=new_event_id(),
        type="merged",
        change_id=change_id,
        timestamp=utc_now_iso(),
        actor=actor,
        framework="plain",
        payload={"merge_commit_sha": commit_sha},
    )
    return changes.emit(root, ev, based_on=based_on)


def _archive_merged(ctx: click.Context, root: Path, change: str | None) -> None:
    """Archive every READY_TO_MERGE Change (or only CHANGE) whose delivery is on the target."""
    rows: list[dict[str, Any]] = []

    def report(change_id: str, result: str, reason: str | None = None,
               commit: str | None = None) -> None:
        rows.append({"change_id": change_id, "result": result, "commit_sha": commit,
                     "reason": reason})

    ready = []
    for change_id in changes.change_ids(root) if change is None else [change]:
        try:
            summary = changes.load_summaries(root, change_id).get(change_id, {})
        except (OSError, ValueError) as e:
            report(change_id, "refused", str(e))
            continue
        state = (summary.get("state") or {}).get("current_state")
        if state == "READY_TO_MERGE":
            ready.append(change_id)
        elif change is not None:
            report(change_id, "refused", f"it is {state}, not READY_TO_MERGE" if state
                   else "there is no such Change here")

    target = shown = None
    for change_id in ready:
        try:
            if target is None:
                ref, target = resolve_contract_base_ref(root)
                shown = _git(root, "rev-parse", "--abbrev-ref", ref).strip()
            log = changes.read(root, change_id)
            commit = delivering_commit(root, log, target)
        except (ApprovalError, GitScopeError, OSError, ValueError) as e:
            report(change_id, "refused", f"cannot tell whether it is merged: {e}")
            continue
        if commit is None:
            report(change_id, "not_merged", f"its delivery is not on {shown}; if it was merged "
                   "there, run `git fetch` and try again; if it was merged without a delivery "
                   "record or into another branch, run "
                   f"`keepsail on-merge --commit <sha> --change {change_id}`")
            continue
        try:
            after = _emit_merged(root, change_id, commit, Actor(
                type="human", identifier=resolve_identity(root, None)), based_on=log)
        except changes.LogChanged:
            report(change_id, "refused",
                   "it changed while it was being checked; run `keepsail on-merge` again")
            continue
        except changes.AppendUncertain as e:
            report(change_id, "uncertain", f"it is merged into {shown}, but whether it was "
                   f"archived is not known ({e}); look at `keepsail status {change_id}` before "
                   "trying again", commit)
            continue
        except (EmitPreconditionError, OSError) as e:
            report(change_id, "refused", f"it is merged into {shown} but cannot be archived: {e}",
                   commit)
            continue
        report(change_id, "archived", commit=commit)
        # Only caches: without them the next command folds the log again.
        with contextlib.suppress(OSError, ValueError):
            changes.refresh(root, change_id, after=after)

    failed = [row for row in rows if row["result"] in ("refused", "uncertain")]
    code = EXIT_GENERIC if failed else EXIT_OK
    if ctx.obj.get("json"):
        click.echo(json_envelope(
            command="on-merge", status="fail" if failed else "pass", exit_code=code,
            data={"target_branch": shown, "changes": rows},
            errors=[{"code": row["result"], "message": f"{row['change_id']}: {row['reason']}"}
                    for row in failed]))
        sys.exit(code)
    if not ctx.obj.get("quiet"):
        for row in rows:
            if row["result"] == "archived":
                click.echo(f"on-merge: archived {row['change_id']}, merged into {shown} "
                           f"({row['commit_sha']})")
            elif row["result"] == "not_merged":
                click.echo(f"on-merge: {row['change_id']} is left as it is: {row['reason']}")
        if not rows:
            click.echo("on-merge: no Change here is READY_TO_MERGE")
    for row in failed:
        # A refused row that names the commit was refused by a precondition of the write.
        by_precondition = row["result"] == "refused" and row["commit_sha"]
        click.echo(format_error(subcommand="on-merge",
                                message=f"{row['change_id']}: {row['reason']}",
                                hint=_PRECONDITION_HINT if by_precondition else None), err=True)
    sys.exit(code)


def _require_slug(change_id: str) -> None:
    try:
        validate_slug(change_id)
    except SlugError as e:
        click.echo(
            format_error(
                subcommand="on-merge",
                message=f"invalid change_id `{change_id}`: {e}",
                hint=(
                    "Slugs must be kebab-case (a-z, 0-9, hyphens). A branch "
                    "like `feature/foo` is NOT a valid slug — rename the "
                    "branch or pass a normalized --change."
                ),
            ),
            err=True,
        )
        sys.exit(EXIT_GENERIC)


@click.command("on-merge")
@click.option(
    "--commit",
    default=None,
    help="Merge commit SHA, recorded as given (CI passes ${{ github.sha }}). Without it, "
    "archive what is merged into the target branch as last fetched.",
)
@click.option(
    "--change",
    default=None,
    help="Only this Change. With --commit, default: the branch named in the merge commit "
    "(CI passes ${{ github.head_ref }} = branch = slug).",
)
@click.pass_context
def on_merge_cli(ctx: click.Context, commit: str | None, change: str | None) -> None:
    """Record merged Changes, which archives them. Run it after `git fetch`."""
    try:
        root = find_harness_root(Path(ctx.obj.get("workspace") or "."))
    except HarnessNotInitialized as e:
        click.echo(
            format_error(subcommand="on-merge", message=e.message, hint=e.hint),
            err=True,
        )
        sys.exit(EXIT_NO_CONFIG)

    if commit is None:
        if change is not None:
            _require_slug(change)
        _archive_merged(ctx, root, change)
        return

    change_id = _resolve_change_id(root, commit, change)
    if change_id is None:
        # NO --json envelope on exit 1, matching verify's HarnessNotInitialized
        # path and pr validate's exit-3/4 "couldn't run" pattern. Stderr message
        # names the SHA and tells the operator how the CI workflow should pass
        # --change explicitly.
        click.echo(
            format_error(
                subcommand="on-merge",
                message=(
                    f"could not resolve change_id from commit {commit}: "
                    "pass --change <slug> explicitly "
                    "(CI: `${{ github.head_ref }}`)"
                ),
                hint=(
                    "Add `--change ${{ github.head_ref }}` to the CI workflow "
                    "step invoking `keepsail on-merge`."
                ),
            ),
            err=True,
        )
        sys.exit(EXIT_GENERIC)

    # Validate that the resolved slug obeys core/slug.py's kebab-case contract.
    # Both legs (--change and merge-commit-message fallback) can produce values
    # the rest of the system rejects — e.g. a CI passing `feature/foo` as
    # head_ref. Reject early with an actionable message rather than letting an
    # invalid slug pollute the `merged` event's `change_id` or downstream state.
    _require_slug(change_id)

    try:
        after = _emit_merged(root, change_id, commit, Actor(type="ci", identifier="on-merge"))
    except EmitPreconditionError as e:
        # State, authority and knowledge failures share this exception.
        click.echo(
            format_error(
                subcommand="on-merge",
                message=str(e),
                hint=_PRECONDITION_HINT,
            ),
            err=True,
        )
        sys.exit(EXIT_GENERIC)
    changes.refresh(root, change_id, after=after)

    # Frozen output `data` per cli-command-surface §on-merge data.
    # `events_emitted` is the on-merge-command's own emit (`merged`).
    data: dict[str, Any] = {
        "commit_sha": commit,
        "change_id": change_id,
        "events_emitted": ["merged"],
    }

    if ctx.obj.get("json"):
        click.echo(
            json_envelope(
                command="on-merge",
                status="pass",
                exit_code=EXIT_OK,
                data=data,
            )
        )
    elif not ctx.obj.get("quiet"):
        click.echo(f"on-merge: emitted merged for {change_id}")

    sys.exit(EXIT_OK)
