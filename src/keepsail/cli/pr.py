"""`keepsail pr` command group — PR-side validation + `pr_opened` emitter.

Phase 12 shipped the read-only `pr validate <num>` verdict: pulls a PR body via
`gh pr view`, parses the keepsail metadata block (engineering-integration
§2.5), and runs three blocker checks — block complete / lifecycle sequence
violation-free / change READY_TO_MERGE. Without a log of the Change (CI), the last
two are replaced by: the PR contains the Change's delivery record. It is a pure
verdict: it neither emits events nor mutates state (it only READS the Change's log for
the lifecycle checks, which is why a missing `.harness/` is EXIT_NO_CONFIG, same as verify/done).

Phase 13 Task 13.7 adds `pr emit-opened` — the CI-side `pr_opened` emitter.
The bundled workflow on `pull_request: opened` calls
``keepsail pr emit-opened --pr <num> --change <slug>`` → emit ``pr_opened``
→ refresh state → one-shot `SensorDispatcher([PRDecorator()])` injects the §2.5
metadata block into the PR body. Internal / CI-only; humans use `pr create`.

Output convention (mirrors verify + on-merge): only the pass/fail verdict
(exit 0/2) emits the frozen `json_envelope` under `--json`. The "couldn't run"
exits — 1 (precondition / data integrity), 3 (no `.harness/`), 4 (gh failure) —
print `format_error` to stderr and emit NO envelope even under `--json`.

Exit codes (cli-command-surface §`pr validate` / §`pr emit-opened`):
- 0 — no blockers / happy path.
- 1 — `pr emit-opened` only: emit-time precondition violated.
- 2 — `pr validate` only: one or more blockers (EXIT_VALIDATION).
- 3 — `.harness/` missing (EXIT_NO_CONFIG).
- 4 — gh CLI failed (EXIT_EXTERNAL_TOOL). For `pr emit-opened` this is the
      PR-decorator-crashed path: the dispatcher's `_safe_run` caught the
      ``GhError`` and emitted ``sensor_crashed``; the CLI translates an empty
      results list into exit 4 (matches `pr validate`'s gh-failure exit).
- 5 — reserved (concurrency conflict; no v0.1 path actually exits 5).

"""
from __future__ import annotations

import re
import subprocess
import sys
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

import click

from keepsail.cli.errors import format_error
from keepsail.cli.output import json_envelope
from keepsail.core.approval import ApprovalError, load_recognition, resolve_contract_base
from keepsail.core.attestation_v4 import attestation_path
from keepsail.core.clock import utc_now_iso
from keepsail.core.effective_policy import load_effective_v2
from keepsail.core.emit_validation import (
    EmitPreconditionError,
    find_mixed_policy_ordering_violations,
)
from keepsail.core.events import Actor, Event
from keepsail.core.frontmatter import split_frontmatter
from keepsail.core.git_objects import optional_blob_id, regular_blob_text
from keepsail.core.paths import (
    HarnessNotInitialized,
    find_harness_root,
)
from keepsail.core.plan_paths import SLUG_PLACEHOLDER, load_plan_paths
from keepsail.core.reducer import derive_state
from keepsail.core.scope_match import GitScopeError, resolve_commit
from keepsail.core.slug import SlugError, validate_slug
from keepsail.core.strict_yaml import parse_unique_yaml
from keepsail.core.ulid import new_event_id
from keepsail.engineering import gh
from keepsail.engineering.pr_metadata import (
    REQUIRED_METADATA_KEYS,
    PrSlugLookupError,
    parse_metadata_block,
    resolve_slug_from_pr_body_strict,
)
from keepsail.exit_codes import (
    EXIT_EXTERNAL_TOOL,
    EXIT_GENERIC,
    EXIT_NO_CONFIG,
    EXIT_OK,
    EXIT_VALIDATION,
)
from keepsail.sensors import WorkspaceContext
from keepsail.sensors.dispatcher import (
    ONESHOT_DISPATCHER_PARALLELISM,
    ONESHOT_DISPATCHER_TIMEOUT_S,
    SensorDispatcher,
)
from keepsail.sensors.pr_decorator import PRDecorator, PRDecoratorError, decorate_pr
from keepsail.store import changes

# Frozen literal sensor list for `pr emit-opened` data envelope. Matches
# on-merge's pattern: the dispatched-sensor LIST is the contract, not a
# runtime-observed outcome list. The single entry is PRDecorator.name.
_SENSORS_TRIGGERED: list[str] = [PRDecorator.name]


@click.group("pr")
def pr_group() -> None:
    """PR-side helpers (validate PR metadata + lifecycle)."""


def _slug_from_pr_plans(root: Path, base: str, head: str) -> str:
    if any(not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", sha) for sha in (base, head)):
        raise ValueError("--base and --head must be full Git commit SHAs")
    diff = subprocess.run(
        ["git", "diff", "--name-only", "-z", "--no-renames", "--diff-filter=AMT",
         f"{base}...{head}", "--"],
        cwd=root, capture_output=True, check=True,
    )
    patterns = load_plan_paths(root)
    candidates = set()
    for path in diff.stdout.decode("utf-8").split("\0"):
        if not any(fnmatchcase(path, p.replace(SLUG_PLACEHOLDER, "*")) for p in patterns):
            continue
        plan = split_frontmatter(regular_blob_text(root, head, path))
        if plan is None:
            continue
        frontmatter, _ = plan
        if frontmatter.get("stage", "plan") != "plan" or "change" not in frontmatter:
            continue
        slug = frontmatter["change"]
        if not isinstance(slug, str) or slug != slug.strip():
            raise ValueError(f"invalid change slug in plan {path!r}")
        validate_slug(slug)
        if any(fnmatchcase(path, p.replace(SLUG_PLACEHOLDER, slug)) for p in patterns):
            candidates.add(slug)
    if len(candidates) != 1:
        raise ValueError(f"PR plan lookup needs one distinct change slug, found {len(candidates)}")
    return candidates.pop()


@pr_group.command("resolve-slug")
@click.argument("pr_number", type=int)
@click.option("--base", help="Base commit SHA for initial PR plan lookup.")
@click.option("--head", help="Head commit SHA for initial PR plan lookup.")
@click.pass_context
def pr_resolve_slug(
    ctx: click.Context, pr_number: int, base: str | None, head: str | None,
) -> None:
    """Read the Change slug from PR metadata or bootstrap it from a PR plan."""
    command = "pr resolve-slug"
    if (base is None) != (head is None):
        raise click.UsageError("--base and --head must be passed together")
    try:
        body = gh.view_pr(pr_number, fields=["body"])["body"] or ""
    except gh.GhError as exc:
        click.echo(format_error(
            subcommand=command, message=f"could not fetch PR #{pr_number}: {exc}",
            hint="Check the PR number, GitHub authentication, and the current repo.",
        ), err=True)
        sys.exit(EXIT_EXTERNAL_TOOL)

    try:
        slug = resolve_slug_from_pr_body_strict(body, pr_number=pr_number)
    except PrSlugLookupError as exc:
        # The strict parser uses exit 4 only for an absent block or Change field.
        if exc.exit_code != EXIT_EXTERNAL_TOOL or base is None or head is None:
            click.echo(format_error(subcommand=command, message=exc.message, hint=exc.hint),
                       err=True)
            sys.exit(exc.exit_code)
        try:
            root = find_harness_root(Path(ctx.obj.get("workspace") or "."))
            slug = _slug_from_pr_plans(root, base, head)
        except HarnessNotInitialized as problem:
            click.echo(format_error(
                subcommand=command, message=problem.message, hint=problem.hint,
            ), err=True)
            sys.exit(EXIT_NO_CONFIG)
        except (ApprovalError, OSError, ValueError, subprocess.CalledProcessError) as problem:
            click.echo(format_error(
                subcommand=command, message=f"cannot resolve slug from PR #{pr_number}: {problem}",
                hint="Include one eligible plan with a valid change field and the full PR history.",
            ), err=True)
            sys.exit(EXIT_VALIDATION)

    if ctx.obj.get("json"):
        click.echo(json_envelope(command=command, status="pass", exit_code=EXIT_OK,
                                 data={"change_id": slug}, errors=[]))
    else:
        click.echo(slug)


def _delivery_record_blocker(root: Path, change_id: str, base: str | None,
                             head: str | None) -> str | None:
    """Why the PR does not deliver CHANGE_ID, judged from committed content only.

    Used where the Change has no log, as in CI. With BASE and HEAD the PR itself must add
    or change the record; without them the record must be in the checked-out commit."""
    path = attestation_path(change_id)
    try:
        if base is None or head is None:
            found = optional_blob_id(root, resolve_commit(root), path) is not None
            where = "the checked-out commit"
        else:
            found = bool(subprocess.run(
                ["git", "diff", "--name-only", "-z", "--no-renames", "--diff-filter=AM",
                 f"{base}...{head}", "--", path],
                cwd=root, capture_output=True, check=True).stdout)
            where = "this PR"
    except (ApprovalError, GitScopeError, OSError, subprocess.CalledProcessError) as exc:
        return f"cannot look for the delivery record of {change_id}: {exc}"
    return None if found else f"no delivery record for {change_id} in {where} ({path})"


@pr_group.command("validate")
@click.argument("pr_number", type=int)
@click.option("--base", help="Base commit SHA of the PR (used when the Change has no local log).")
@click.option("--head", help="Head commit SHA of the PR (used when the Change has no local log).")
@click.pass_context
def pr_validate(ctx: click.Context, pr_number: int, base: str | None, head: str | None) -> None:
    """Validate a PR's metadata block and its Change (read-only verdict).

    Where the Change has a log, its lifecycle must be valid and READY_TO_MERGE. Where it
    has none, as in CI, the PR must contain the Change's delivery record.
    """
    if (base is None) != (head is None):
        raise click.UsageError("--base and --head must be passed together")
    if any(sha is not None and not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", sha)
           for sha in (base, head)):
        raise click.UsageError("--base and --head must be full Git commit SHAs")
    # 1. Resolve the workspace root (walk-up, like verify/done/status). Reads
    #    events.jsonl for the lifecycle checks, so a missing .harness/ is a hard
    #    EXIT_NO_CONFIG — and, like verify, the "couldn't run" branch prints
    #    format_error to stderr and emits NO envelope even under --json.
    try:
        root = find_harness_root(Path(ctx.obj.get("workspace") or "."))
    except HarnessNotInitialized as e:
        click.echo(
            format_error(subcommand="pr validate", message=e.message, hint=e.hint),
            err=True,
        )
        sys.exit(EXIT_NO_CONFIG)

    # 2. Fetch the PR body. `--json body` can return {"body": null}; the `or ""`
    #    turns a null body into the "no block" blocker instead of a crash. A gh
    #    failure is EXIT_EXTERNAL_TOOL (no envelope, like the no-config branch).
    try:
        body = gh.view_pr(pr_number, fields=["body"])["body"] or ""
    except gh.GhError as e:
        click.echo(
            format_error(
                subcommand="pr validate",
                message=f"could not fetch PR #{pr_number}: {e}",
                hint="Check the PR number, `gh auth status`, and the current repo.",
            ),
            err=True,
        )
        sys.exit(EXIT_EXTERNAL_TOOL)

    # 3. Run the three blocker checks.
    blockers: list[str] = []
    block = parse_metadata_block(body)
    # Nothing can be checked about a Change that is named by an empty value.
    missing = sorted(key for key in REQUIRED_METADATA_KEYS
                     if key not in block.fields or (key == "Change" and not block.fields[key]))
    fields_complete = block.present and not missing
    if not block.present:
        blockers.append("no keepsail metadata block")
    elif block.block_count >= 2:
        blockers.append("multiple metadata blocks (AC-3 violation)")
    elif not fields_complete:
        blockers.append(f"missing required keys {missing}")

    # Lifecycle checks are only meaningful once we resolved a change_id from the
    # block. With no block (or no Change field), change_id is None and both
    # lifecycle checks stay False — but the no-block blocker above already fired.
    change_id = block.fields.get("Change") if block.present else None
    valid_sequence = False
    merge_ready = False
    local_log = False
    if change_id:
        try:
            validate_slug(change_id)
            local_log = changes.has_log(root, change_id)
        except SlugError as exc:
            blockers.append(f"invalid Change in the metadata block: {exc}")
        else:
            if not local_log:
                empty = sorted(key for key in REQUIRED_METADATA_KEYS & block.fields.keys()
                               if not block.fields[key])
                if empty:
                    blockers.append(f"required keys without a value {empty}")
                missing_record = _delivery_record_blocker(root, change_id, base, head)
                if missing_record is not None:
                    blockers.append(missing_record)
    if change_id and local_log:
        log = changes.read(root, change_id)
        cs = derive_state(log).get(change_id)
        builtin_version = "keepsail-baseline/v1"
        try:
            if cs is not None and cs.effective_approval is not None:
                trusted = resolve_contract_base(root)
                policy = parse_unique_yaml(regular_blob_text(
                    root, trusted, ".harness/review-recognition.yaml"
                ))
                if isinstance(policy, dict) and policy.get("version") == "review-recognition/v2":
                    builtin_version = load_effective_v2(root, trusted).policy.builtin_checks_version
                else:
                    load_recognition(root, ref=trusted)
            # The v2 ordering check replays each no-review decision against its
            # historical trusted policy and frozen subject.
            valid_sequence = not find_mixed_policy_ordering_violations(
                log, change_id,
                builtin_version=builtin_version, repository_root=root,
            )
        except (ApprovalError, GitScopeError, OSError, ValueError) as exc:
            blockers.append(f"trusted delivery policy unavailable for {change_id}: {exc}")
        # find_ordering_violations returns list[OrderingViolation]; empty-list
        # falsiness IS the "clean stream" signal — do not wrap it.
        # State derivation: derive_state returns dict[str, ChangeState]; the
        # `.current_state` unwrap is mandatory (a bare == on the object is always
        # False). Inlined here per the plan — done._current_state is private and
        # rule-of-three is not met, so we do not import/refactor it.
        current = cs.current_state if cs else None
        merge_ready = current == "READY_TO_MERGE"
        if not valid_sequence:
            blockers.append(f"lifecycle sequence invalid for {change_id}")
        if not merge_ready:
            blockers.append(f"change {change_id} not READY_TO_MERGE")

    # 4. Verdict + output.
    exit_code = EXIT_OK if not blockers else EXIT_VALIDATION
    data: dict[str, Any] = {
        "pr_number": pr_number,
        "change_id": change_id,
        "metadata_block": {"present": block.present, "fields_complete": fields_complete},
        "lifecycle_check": {"valid_sequence": valid_sequence, "merge_ready": merge_ready},
        "blockers": blockers,
    }

    if ctx.obj.get("json"):
        click.echo(
            json_envelope(
                command="pr validate",
                status="pass" if not blockers else "fail",
                exit_code=exit_code,
                data=data,
                errors=[{"code": "validation", "message": b} for b in blockers],
            )
        )
    elif not blockers:
        if not ctx.obj.get("quiet"):
            click.echo(f"PR #{pr_number} valid (change={change_id})")
    else:
        click.echo(
            format_error(
                subcommand="pr validate",
                message=f"PR #{pr_number} has {len(blockers)} blocker(s):\n  - "
                + "\n  - ".join(blockers),
                hint="Resolve each blocker, then re-run `keepsail pr validate`.",
            ),
            err=True,
        )

    sys.exit(exit_code)


# --------------------------------------------------------------------------- #
# `pr emit-opened` — CI-side `pr_opened` emitter (Phase 13 Task 13.7)
# --------------------------------------------------------------------------- #
#
# See this module's docstring + the
# cli-command-surface §`pr emit-opened` spec. Internal / CI-only.
#
# Flow:
# 1. find_harness_root → exit 3 if absent (NO --json envelope on 3).
# 2. Append `pr_opened{change_id, pr_number}` via strict `changes.emit`; on
#    EmitPreconditionError → exit 1 + format_error (NO envelope).
# 3. changes.refresh with the appended log (mirror on-merge so dispatcher sees fresh state).
# 4. One-shot SensorDispatcher([PRDecorator()]).on_event_emit(pr_opened_event)
#    — PR-decorator synchronously calls gh.view_pr + gh.edit_pr_body to inject
#    the §2.5 metadata block.
# 5. If PR-decorator crashed (empty results — the dispatcher's `_safe_run`
#    catches `GhError` and emits `sensor_crashed`), the CLI translates that to
#    exit 4 + format_error (NO envelope, matches verify/pr-validate's 3/4).
# 6. Otherwise exit 0; under --json emit the (v0.1 non-frozen) data envelope.


@pr_group.command("emit-opened")
@click.option(
    "--pr",
    "pr_number",
    type=int,
    required=True,
    help="PR number (CI passes ${{ github.event.pull_request.number }}).",
)
@click.option(
    "--change",
    required=True,
    help="Change slug resolved by the caller.",
)
@click.option(
    "--bootstrap-metadata",
    is_flag=True,
    help="Write metadata only when the local Change log is absent.",
)
@click.pass_context
def pr_emit_opened(
    ctx: click.Context, pr_number: int, change: str, bootstrap_metadata: bool,
) -> None:
    """Emit a ``pr_opened`` event and dispatch PR-decorator to inject metadata.

    Internal / CI-only entry; humans should use ``pr create`` (which would
    create the PR and inject metadata in one shot). v0.1 ``data`` schema for
    this command is NOT frozen by the spec (cli-command-surface §3.4 freezes
    only the 5 CI-facing commands; ``pr emit-opened`` is internal).
    """
    try:
        root = find_harness_root(Path(ctx.obj.get("workspace") or "."))
    except HarnessNotInitialized as e:
        click.echo(
            format_error(subcommand="pr emit-opened", message=e.message, hint=e.hint),
            err=True,
        )
        sys.exit(EXIT_NO_CONFIG)

    # Validate explicit caller input at the emitter boundary.
    try:
        validate_slug(change)
    except SlugError as e:
        click.echo(
            format_error(
                subcommand="pr emit-opened",
                message=f"invalid change `{change}`: {e}",
                hint="Pass the Change slug in kebab-case (a-z, 0-9, hyphens).",
            ),
            err=True,
        )
        sys.exit(EXIT_GENERIC)

    if bootstrap_metadata:
        # One view of the Change decides the metadata-only bootstrap (no log yet)
        # and feeds the metadata block.
        current = changes.read(root, change)
        if not current.present:
            try:
                decorate_pr(root, pr_number, change, log=current)
            except (gh.GhError, PRDecoratorError) as exc:
                click.echo(format_error(
                    subcommand="pr emit-opened",
                    message=f"could not decorate PR #{pr_number}: {exc}",
                    hint="Check GitHub access and the PR's Keepsail metadata markers.",
                ), err=True)
                sys.exit(EXIT_EXTERNAL_TOOL)
            if ctx.obj.get("json"):
                click.echo(json_envelope(
                    command="pr emit-opened", status="pass", exit_code=EXIT_OK,
                    data={"pr_number": pr_number, "change_id": change,
                          "events_emitted": [], "sensors_triggered": []},
                ))
            elif not ctx.obj.get("quiet"):
                click.echo(f"PR #{pr_number}: bootstrapped metadata for {change}")
            return

    pr_opened_event = Event(
        event_id=new_event_id(),
        type="pr_opened",
        change_id=change,
        timestamp=utc_now_iso(),
        actor=Actor(type="ci", identifier="pr-emit-opened"),
        framework="plain",
        payload={"pr_number": pr_number},
    )
    try:
        after = changes.emit(root, pr_opened_event)
    except EmitPreconditionError as e:
        # NO --json envelope on exit 1 (matches on-merge's
        # EmitPreconditionError path and verify's HarnessNotInitialized path:
        # 1/3/4 emit format_error to stderr only).
        click.echo(
            format_error(
                subcommand="pr emit-opened",
                message=str(e),
                hint=(
                    "Inspect `.harness/events.jsonl` — a change must have at "
                    "least an `intent_declared` event before `pr_opened` is legal."
                ),
            ),
            err=True,
        )
        sys.exit(EXIT_GENERIC)
    changes.refresh(root, change, after=after)

    # The decorator derives the metadata from the value this command appended.
    ctx_ws = WorkspaceContext(
        workspace_root=root, git_branch=None, active_change_id=change, change_log=after
    )
    dispatcher = SensorDispatcher(
        [PRDecorator()],
        change_id=change,
        context=ctx_ws,
        timeout_s=ONESHOT_DISPATCHER_TIMEOUT_S,
        max_parallelism=ONESHOT_DISPATCHER_PARALLELISM,
    )
    # PRDecorator does NOT internally swallow gh errors — a GhError raised
    # inside check() becomes a `sensor_crashed` event
    # via the dispatcher's `_safe_run`, and the dispatcher returns an empty
    # results list. We translate that to exit 4 + format_error (mirror Phase 12
    # `pr validate`'s exit-4 pattern; NO --json envelope on 4).
    results = dispatcher.on_event_emit(pr_opened_event)
    if not results:
        click.echo(
            format_error(
                subcommand="pr emit-opened",
                message=(
                    f"PR-decorator failed for PR #{pr_number} "
                    "(see `sensor_crashed` event in .harness/events.jsonl for "
                    "the underlying error)"
                ),
                hint=(
                    "Inspect the `sensor_crashed` event for the root cause — "
                    "common causes: gh auth/network, PR body has multiple or "
                    "malformed `keepsail:metadata` markers, or change_id "
                    "resolution. Rerun `keepsail pr emit-opened` after fixing."
                ),
            ),
            err=True,
        )
        sys.exit(EXIT_EXTERNAL_TOOL)

    # `sensors_triggered` is the LITERAL fixed dispatched list (spec intent),
    # NOT a runtime-observed outcome. `events_emitted` is the command's OWN
    # emit (`pr_opened`); sensor-emitted events live in events.jsonl.
    data: dict[str, Any] = {
        "pr_number": pr_number,
        "change_id": change,
        "events_emitted": ["pr_opened"],
        "sensors_triggered": list(_SENSORS_TRIGGERED),
    }

    if ctx.obj.get("json"):
        click.echo(
            json_envelope(
                command="pr emit-opened",
                status="pass",
                exit_code=EXIT_OK,
                data=data,
            )
        )
    elif not ctx.obj.get("quiet"):
        click.echo(
            f"pr emit-opened: pr_opened emitted for {change} (PR #{pr_number}); "
            f"PR-decorator dispatched"
        )

    sys.exit(EXIT_OK)
