"""`done` command — freeze the implementation as the code-review candidate.

Per cli-command-surface §3.4 + lifecycle-event-model §3.4 and plan C3. `done` is
the operator's "I'm finished implementing" signal. It checks its preconditions
(implementation assessment and coverage, clean relevant paths, no unresolved
plan candidate, the plan basis, the delivery obligations and the knowledge
check), runs keepsail's own baseline checks in-process, and records
`implementation_complete` with the current code subject. It does NOT run the
project's checks: their conclusions are recorded by `keepsail verify` (local
sources) and `keepsail checks import` (CI sources), in any order relative to
`done` and to code review, and the merge gate verifies them (plan C2).

`done` advances IMPLEMENTATION_IN_PROGRESS → AWAITING_CODE_REVIEW, and after a
rejected code review freezes the corrected candidate CODE_REVIEW_REJECTED →
AWAITING_CODE_REVIEW (the old review does not apply to the new candidate).

Every CLI-issued append here is followed by `changes.refresh` (B-3 wiring) with
the log value the append returned, so the derived caches never lag.

Slug resolution mirrors `verify`: explicit `<slug>` wins; else `--pr <num>`
fetches the PR body and parses the §2.5 metadata block's ``Change`` field
(Phase 14 Task 14.3); else ``changes.governing_change``. Neither → EXIT_VALIDATION.

When ``--pr`` is given, its raw value plays a DUAL role: it drives slug
resolution AND its string form lands on the ``implementation_complete``
payload as ``pr_url`` (unchanged from pre-14.3). Failure-mode classification
for ``--pr`` resolution mirrors `verify` and DIVERGES from ``pr validate`` —
see ``engineering/pr_metadata.py`` for the exit-code matrix. The A6
slug-format gate (``core/slug.py::validate_slug``) is applied only on the
``--pr`` path (attacker-influenceable input); positional / active-change
slugs skip A6.

Trust model for positional slug: in local use, the positional ``<slug>``
argument comes from the operator (trusted). In CI, the bundled
``keepsail.yml`` workflow's ``verification`` job passes
``${{ github.head_ref }}`` as the positional slug. ``head_ref`` is
PR-author-controlled (kebab branch name = slug per VISION convention), but
A6 is NOT applied on the positional path — git ref-name rules permit
characters like ``/`` that A6 forbids (so a ``feature/foo`` head_ref reaches
``verify`` unvalidated by A6); the workflow's defense-in-depth is the
``pr-decorate`` job, which applies A6 inside ``pr emit-opened --change`` and
fails first (exit 1) on non-kebab refs — ``verify`` is therefore never
reached with a non-conforming slug under normal CI flow. Summary:
positional / active-change inherit upstream validation (CLI args, ``change
start``, git ref-name rules); only ``--pr <num>`` (which parses an
attacker-controlled PR body) invokes A6 inside
``resolve_slug_from_pr_body_strict``.

Exit codes (cli-command-surface §2.2):
- 0 — implementation_complete emitted.
- 2 — the change is not IMPLEMENTATION_IN_PROGRESS / CODE_REVIEW_REJECTED
  (pre-flight state gate, before any event is written) OR a precondition or a
  must-pass baseline check failed (no implementation_complete) OR a config
  validation error (syntax-corrupt / wrong-shape / bad-placeholder
  verification.yaml) OR a ``--pr`` resolution failure classified as
  EXIT_VALIDATION (malformed block, ≥2 blocks, bad slug format, non-integer
  ``--pr`` value).
- 3 — `.harness/verification.yaml` missing.
- 4 — ``--pr`` resolution failure classified as EXIT_EXTERNAL_TOOL (gh fetch
  failed, no metadata block, or block missing Change field).
- 5 — concurrency conflict (reserved; not raised by v0.1 in practice).
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import click
import yaml

from keepsail.cli.errors import format_error
from keepsail.cli.output import json_envelope
from keepsail.cli.verify_render import render_failure_summary
from keepsail.core.approval import has_unresolved_candidate
from keepsail.core.canonical_record import ApprovalError
from keepsail.core.change_log import ChangeLog
from keepsail.core.clock import utc_now_iso
from keepsail.core.effective_policy import recognition_contract_active
from keepsail.core.emit_validation import EmitPreconditionError
from keepsail.core.events import Actor, Event
from keepsail.core.git_subject import resolve_contract_base
from keepsail.core.knowledge import read_inputs
from keepsail.core.knowledge import validate_event as validate_knowledge_event
from keepsail.core.paths import (
    HarnessNotInitialized,
    find_harness_root,
    verification_yaml_path,
)
from keepsail.core.reducer import derive_state
from keepsail.core.scope_match import GitScopeError, working_tree_dirty
from keepsail.core.subject_builder import make_code_subject
from keepsail.core.subjects import missing_coverage
from keepsail.core.ulid import new_event_id
from keepsail.engineering import gh
from keepsail.engineering.pr_metadata import (
    PrSlugLookupError,
    resolve_slug_from_pr_body_strict,
)
from keepsail.engineering.verification_config import load_verification_config
from keepsail.exit_codes import (
    EXIT_EXTERNAL_TOOL,
    EXIT_NO_CONFIG,
    EXIT_OK,
    EXIT_VALIDATION,
)
from keepsail.sensors import WorkspaceContext
from keepsail.sensors.verification_runner import (
    baseline_check_tasks,
    build_variables,
    run_checks,
    verify_data_block,
    write_summary_json,
)
from keepsail.store import changes
from keepsail.store.verification_results import new_run


@click.command("done")
@click.argument("slug", required=False)
@click.option(
    "--pr",
    "pr",
    default=None,
    help=(
        "PR number — when no positional <slug> is given, resolves the slug "
        "from the PR body's keepsail metadata block. The raw --pr value "
        "is ALSO recorded on implementation_complete as pr_url."
    ),
)
@click.pass_context
def done_cmd(
    ctx: click.Context,
    slug: str | None,
    pr: str | None,
) -> None:
    """Freeze the implementation as the code-review candidate (implementation_complete).

    Project checks are not run here: record their conclusions with `keepsail
    verify` / `keepsail checks import`; the merge gate verifies them.
    """
    try:
        root = find_harness_root(Path(ctx.obj.get("workspace") or "."))
    except HarnessNotInitialized as e:
        click.echo(
            format_error(subcommand="done", message=e.message, hint=e.hint),
            err=True,
        )
        sys.exit(EXIT_NO_CONFIG)

    # Slug resolution: positional wins; else --pr fetches the PR body + parses
    # the §2.5 metadata block (Phase 14 Task 14.3); else active change. The
    # raw `pr` value (unchanged) still flows into the implementation_complete
    # payload as pr_url below. See this module's docstring + engineering/
    # pr_metadata.py for the --pr exit-code matrix (DIVERGES from `pr validate`).
    resolved: str | None
    if slug:
        resolved = slug
    elif pr is not None:
        try:
            pr_int = int(pr)
        except ValueError:
            click.echo(
                format_error(
                    subcommand="done",
                    message=f"--pr value must be an integer: {pr!r}",
                    hint="Pass the PR number, e.g. `--pr 42`.",
                ),
                err=True,
            )
            sys.exit(EXIT_VALIDATION)
        try:
            body = gh.view_pr(pr_int, fields=["body"])["body"] or ""
        except gh.GhError as e:
            click.echo(
                format_error(
                    subcommand="done",
                    message=f"could not fetch PR #{pr_int}: {e}",
                    hint=("Check the PR number, `gh auth status`, and the current repo."),
                ),
                err=True,
            )
            sys.exit(EXIT_EXTERNAL_TOOL)
        try:
            resolved = resolve_slug_from_pr_body_strict(body, pr_number=pr_int)
        except PrSlugLookupError as e:
            click.echo(
                format_error(subcommand="done", message=e.message, hint=e.hint),
                err=True,
            )
            sys.exit(e.exit_code)
    else:
        governing = changes.governing_change(root)
        resolved = governing.change_id if governing is not None else None
    if resolved is None:
        click.echo(
            format_error(
                subcommand="done",
                message="no change specified and no active change found",
                hint="Pass a `<slug>` or run `keepsail change start <slug>` first.",
            ),
            err=True,
        )
        sys.exit(EXIT_VALIDATION)

    # `done` freezes a candidate of an in-progress change, or a corrected candidate
    # after a rejected code review. Gate this BEFORE emitting anything.
    # One view of the Change for the whole command: the state gate, the approval,
    # the knowledge check, the baseline checks and the completion's code subject.
    log = changes.read(root, resolved)
    current_change = derive_state(log).get(resolved)
    current = current_change.current_state if current_change else None
    if current not in {"IMPLEMENTATION_IN_PROGRESS", "CODE_REVIEW_REJECTED"}:
        click.echo(
            format_error(
                subcommand="done",
                message=(
                    f"change {resolved!r} is "
                    f"{current or 'unknown (no such change)'}, "
                    "not IMPLEMENTATION_IN_PROGRESS or CODE_REVIEW_REJECTED"
                ),
                hint=(
                    "`done` completes an in-progress change; start implementation "
                    "first, or check the slug with `keepsail status`."
                ),
            ),
            err=True,
        )
        sys.exit(EXIT_VALIDATION)

    try:
        active_recognition = recognition_contract_active(root)
    except ApprovalError as exc:
        click.echo(format_error(subcommand="done", message=str(exc)), err=True)
        sys.exit(EXIT_VALIDATION)
    if active_recognition and (
        current_change is None or not isinstance(current_change.effective_approval, dict)
    ):
        click.echo(
            format_error(
                subcommand="done",
                message="active review recognition requires an effective plan approval",
                hint="Import recognized plan evidence before running done.",
            ),
            err=True,
        )
        sys.exit(EXIT_VALIDATION)
    if current_change is not None and has_unresolved_candidate(current_change):
        click.echo(
            format_error(
                subcommand="done",
                message="an unresolved plan revision blocks completion",
                hint=(
                    "Withdraw the exact pending/rejected candidate with `plan withdraw`, "
                    "or obtain and import its recognized approval."
                ),
            ),
            err=True,
        )
        sys.exit(EXIT_VALIDATION)
    if current_change is not None and current_change.effective_approval is None:
        from keepsail.core.transition_guard import validate_legacy_risk_boundary

        try:
            validate_legacy_risk_boundary(root)
        except (ApprovalError, OSError, ValueError) as exc:
            click.echo(format_error(subcommand="done", message=str(exc)), err=True)
            sys.exit(EXIT_VALIDATION)
    if current_change is not None and isinstance(current_change.effective_approval, dict):
        if not current_change.implementation_assessments:
            click.echo(
                format_error(
                    subcommand="done",
                    message="implementation assessment is required before completion",
                    hint="Record the actual reasoning and coverage with `implementation record`.",
                ),
                err=True,
            )
            sys.exit(EXIT_VALIDATION)
        if not current_change.coverage_manifest:
            click.echo(
                format_error(
                    subcommand="done",
                    message="implementation coverage is required before completion",
                    hint="Record the actual changed paths with `implementation record`.",
                ),
                err=True,
            )
            sys.exit(EXIT_VALIDATION)
        # Initial scope is an estimate. The approval-bound actual manifest is the
        # completion subject; preserved/unrelated files outside it stay outside.
        declared = [row["path"] for row in current_change.coverage_manifest
                    if isinstance(row.get("path"), str)]
        try:
            dirty = working_tree_dirty(root, [*declared, ".harness/verification.yaml",
                                             ".harness/review-recognition.yaml"])
        except GitScopeError as exc:
            click.echo(
                format_error(
                    subcommand="done",
                    message=f"cannot establish a clean committed subject: {exc}",
                    hint="Run done from a checkout with reachable Git state.",
                ),
                err=True,
            )
            sys.exit(EXIT_VALIDATION)
        if dirty:
            click.echo(
                format_error(
                    subcommand="done",
                    message="in-scope files have uncommitted changes",
                    hint="Commit the complete implementation before running done.",
                ),
                err=True,
            )
            sys.exit(EXIT_VALIDATION)
        try:
            code_subject = make_code_subject(
                root,
                change_id=resolved,
                approval_id=str(current_change.effective_approval["approval_id"]),
                base=resolve_contract_base(root),
                knowledge_inputs=read_inputs(log),
            )
            missing = missing_coverage(code_subject, current_change.coverage_manifest)
            from keepsail.core.review_basis import validate_effective_plan_basis
            from keepsail.core.transition_guard import validate_delivery_obligations

            validate_effective_plan_basis(root, current_change)
            validate_delivery_obligations(root, log, current_change, code_subject)
        except (ApprovalError, KeyError, ValueError) as exc:
            click.echo(
                format_error(
                    subcommand="done",
                    message=f"cannot establish implementation coverage subject: {exc}",
                    hint="Commit the complete product change and retry done.",
                ),
                err=True,
            )
            sys.exit(EXIT_VALIDATION)
        if missing:
            click.echo(
                format_error(
                    subcommand="done",
                    message="implementation coverage omits: " + ", ".join(missing),
                    hint="Record every added, modified, deleted, and renamed product path.",
                ),
                err=True,
            )
            sys.exit(EXIT_VALIDATION)
        rejected = current_change.current_code_subject
        if (current == "CODE_REVIEW_REJECTED" and isinstance(rejected, dict)
                and rejected.get("subject_id") == code_subject["subject_id"]):
            click.echo(
                format_error(
                    subcommand="done",
                    message="the code subject is the one whose review was rejected",
                    hint="Commit the corrections, then run `done` to freeze the new candidate.",
                ),
                err=True,
            )
            sys.exit(EXIT_VALIDATION)

    trusted = current_change is not None and isinstance(current_change.effective_approval, dict)
    builtin_version = "keepsail-baseline/v1"
    try:
        if trusted:
            from keepsail.core.check_conclusions import trusted_checks

            checks = trusted_checks(root)
            cfg, builtin_version = checks.config, checks.builtin_version
        else:
            cfg = load_verification_config(verification_yaml_path(root))
    except FileNotFoundError:
        click.echo(
            format_error(
                subcommand="done",
                message=f"verification config not found at {verification_yaml_path(root)}",
                hint="Run `keepsail init` to create `.harness/verification.yaml`.",
            ),
            err=True,
        )
        sys.exit(EXIT_NO_CONFIG)
    except yaml.YAMLError as e:
        click.echo(
            format_error(
                subcommand="done",
                message=f"{verification_yaml_path(root)} is not valid YAML: {e}",
                hint="Fix the YAML syntax in `.harness/verification.yaml`.",
            ),
            err=True,
        )
        sys.exit(EXIT_VALIDATION)
    except ValueError as e:
        # VerificationConfigError / InterpolationError / ApprovalError subclass ValueError.
        click.echo(format_error(subcommand="done", message=str(e)), err=True)
        sys.exit(EXIT_VALIDATION)

    # The knowledge validator is the same one used by the strict writer.
    try:
        validate_knowledge_event(
            log,
            Event(event_id="", type="implementation_complete", change_id=resolved,
                  timestamp="", actor=Actor(type="human", identifier="cli"),
                  framework="plain", payload={}),
        )
    except ApprovalError as exc:
        click.echo(
            format_error(
                subcommand="done", message=str(exc),
                hint="Inspect `keepsail knowledge show`, then deliver current constraints, "
                     "resolve the blocking impact or record the knowledge close-out.",
            ),
            err=True,
        )
        sys.exit(EXIT_VALIDATION)

    # keepsail's own baseline checks (in-process, cheap); project checks are not run.
    ctx_ws = WorkspaceContext(workspace_root=root, git_branch=None, active_change_id=resolved,
                              framework=(current_change.framework
                                         if current_change is not None else None))
    archive = new_run(root, resolved)
    tasks = (baseline_check_tasks(cfg, context=ctx_ws, archive=archive,
                                  variables=build_variables(resolved, ctx_ws),
                                  builtin_version=builtin_version, log=log)
             if cfg.layers.baseline else [])
    results = run_checks(tasks, mode="sequential", max_workers=1, fail_fast=False)
    details = verify_data_block(resolved, results, archive, root)
    if not ctx.obj.get("quiet") and not ctx.obj.get("json"):
        for result in results:
            if result.note:
                click.echo(result.note, err=True)
    failed = any(r.must_pass and r.status != "pass" for r in results)
    if results:
        # `details` names this file, so it exists whatever the outcome.
        write_summary_json(archive, results, "failed" if failed else "passed")
    if failed:
        if ctx.obj.get("json"):
            click.echo(json_envelope(command="done", status="fail", exit_code=EXIT_VALIDATION,
                                     data=details))
        elif not ctx.obj.get("quiet"):
            click.echo(
                format_error(
                    subcommand="done",
                    message=(f"a keepsail baseline check failed for {resolved}; "
                             "implementation_complete not emitted"),
                    hint="Fix the failing check below, then re-run `keepsail done`.",
                ),
                err=True,
            )
            rich = render_failure_summary(details)
            if rich:
                click.echo(rich, err=True)
        sys.exit(EXIT_VALIDATION)

    if not _emit_implementation_complete(ctx, root, resolved, pr, log):
        return  # error already reported + sys.exit()'d inside
    _report_done_success(ctx, root, resolved, details if results else None)


def _emit_implementation_complete(
    ctx: click.Context,
    root: Path,
    slug: str,
    pr: str | None,
    log: ChangeLog,
) -> bool:
    """Emit `implementation_complete` (strict) + refresh state.

    `log` is the command's one view of the Change; the append validates again
    under the Change's lock. Returns True on success. On EmitPreconditionError
    (e.g. the change is not in a state that accepts completion) reports the error and
    `sys.exit(EXIT_VALIDATION)` — so a False return is never actually observed
    by the caller (the sys.exit raises first); the bool keeps the call sites
    readable.
    """
    payload: dict[str, object] = {"pr_url": pr} if pr else {}
    current = derive_state(log).get(slug)
    if current is not None and isinstance(current.effective_approval, dict):
        try:
            payload["code_subject"] = make_code_subject(
                root,
                change_id=slug,
                approval_id=str(current.effective_approval["approval_id"]),
                base=resolve_contract_base(root),
                knowledge_inputs=read_inputs(log),
            )
        except (ApprovalError, KeyError, ValueError) as exc:
            click.echo(
                format_error(
                    subcommand="done",
                    message=f"cannot bind implementation to a code subject: {exc}",
                    hint="Commit the complete product change and retry done.",
                ),
                err=True,
            )
            sys.exit(EXIT_VALIDATION)
    ev = Event(
        event_id=new_event_id(),
        type="implementation_complete",
        change_id=slug,
        timestamp=utc_now_iso(),
        actor=Actor(type="human", identifier="cli"),
        framework="plain",
        payload=payload,
    )
    try:
        basis: dict[str, Any] = {}
        if current is not None and isinstance(current.effective_approval, dict):
            from keepsail.core.transition_guard import validate_delivery_obligations

            basis = validate_delivery_obligations(root, log, current,
                                                  payload.get("code_subject"))
        if basis.get("code_review_required") is False:
            if basis.get("builtin_version") != "keepsail-baseline/v2":
                raise EmitPreconditionError("no-review completion requires built-in contract v2")
            subject = payload["code_subject"]
            assert isinstance(subject, dict)
            no_review = Event(
                event_id=new_event_id(), type="code_review_not_required", change_id=slug,
                timestamp=utc_now_iso(), actor=Actor(type="human", identifier="cli"),
                framework="plain", payload={"subject_id": subject["subject_id"],
                    "trusted_base": basis["trusted_base"], "policy_digest": basis["policy_digest"],
                    "reason": basis["code_review_reason"]},
            )
            after = changes.append(root, [ev, no_review])
        else:
            after = changes.emit(root, ev)
    except EmitPreconditionError as e:
        click.echo(
            format_error(subcommand="done", message=str(e)),
            err=True,
        )
        sys.exit(EXIT_VALIDATION)
    except (ApprovalError, OSError) as e:
        click.echo(format_error(subcommand="done", message=str(e),
                                hint=f"If an append was interrupted, run `keepsail change "
                                     f"recover-completion {slug}`."), err=True)
        sys.exit(EXIT_VALIDATION)
    changes.refresh(root, slug, after=after)
    return True


def _warn_dead_refs(root: Path) -> None:
    """Non-blocking heads-up: print any dead doc code-refs to stderr. Never raises/exits."""
    from keepsail.core.doc_refs import scan_doc_refs

    try:
        findings = scan_doc_refs(root).findings
    except Exception:  # a warn must never break `done`
        return
    for f in findings:
        click.echo(
            f"warning: dead-ref {f.doc_file}:{f.line} `{f.symbol}` "
            f"(does not resolve in source; fix before review)",
            err=True,
        )


def _report_done_success(
    ctx: click.Context, root: Path, slug: str, data: dict[str, Any] | None
) -> None:
    """Emit the success envelope / line and `sys.exit(EXIT_OK)`."""
    _warn_dead_refs(root)
    if ctx.obj.get("json"):
        click.echo(
            json_envelope(
                command="done",
                status="pass",
                exit_code=EXIT_OK,
                data=data or {"change_id": slug},
            )
        )
    elif not ctx.obj.get("quiet"):
        click.echo(f"done {slug}: implementation_complete emitted")
    sys.exit(EXIT_OK)
