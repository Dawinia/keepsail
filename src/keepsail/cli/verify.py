"""`verify` command — drive the VerificationRunner sensor on a change.

Per cli-command-surface §3.4 + engineering-integration §2.3 / §3.6. `verify`
runs `.harness/verification.yaml`'s three layers (baseline / framework_adapter /
user_checks) for a change and reports the verdict. It does NOT advance the
lifecycle (that's `done` — `verify` is a read-only-on-state probe), though the
underlying VerificationRunner sensor DOES emit a `verification_passed` /
`verification_failed` informational event (state-preserving) via the dispatcher.

Wiring: `verify` builds a one-shot `SensorDispatcher` holding only the builtin
`VerificationRunner`, injects a `cli_verify` `Activity`, and reads the single
`SensorResult` back. The dispatcher emits the verification event + refreshes
the derived caches internally, so `verify` itself neither emits nor refreshes.

Slug resolution (cli-command-surface convention, NOT git-branch parsing):
explicit `<slug>` argument wins; else `--pr <num>` fetches the PR body, parses
the §2.5 metadata block, and uses its ``Change`` field (Phase 14 Task 14.3);
else the unfinished Change that governs the work (`changes.governing_change`). Neither →
EXIT_VALIDATION.

``--pr`` resolution failures are classified into exit codes by
``resolve_slug_from_pr_body_strict`` and DIVERGE from ``pr validate``'s
classification — see ``engineering/pr_metadata.py`` for the matrix.
Specifically, ``pr validate`` treats "missing metadata block" as exit 2
(validation verdict); ``verify --pr`` treats it as exit 4 (precondition
fail) because here the block is a slug-LOOKUP precondition, not the verdict
subject. The A6 slug-format gate (``core/slug.py::validate_slug``) is
applied only on the ``--pr`` path (attacker-influenceable input); positional
/ active-change slugs skip A6.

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
- 0 — verdict pass (every must_pass check passed).
- 2 — verdict fail (a must_pass check failed) OR a config validation error
  (syntax-corrupt / wrong-shape / bad-placeholder verification.yaml, or an
  unknown `--check` id) surfaced by the pre-load before dispatch OR a
  ``--pr`` resolution failure classified as EXIT_VALIDATION (malformed block,
  ≥2 blocks, bad slug format, non-integer ``--pr`` value).
- 3 — `.harness/verification.yaml` missing (uninitialized / hand-deleted).
- 4 — ``--pr`` resolution failure classified as EXIT_EXTERNAL_TOOL (gh fetch
  failed, no metadata block, or block missing Change field).
- 1 — the sensor crashed / timed out (no result came back).
"""
from __future__ import annotations

import sys
from pathlib import Path

import click
import yaml

from keepsail.cli.errors import format_error
from keepsail.cli.output import json_envelope
from keepsail.cli.verify_render import render_failure_summary
from keepsail.core.paths import (
    HarnessNotInitialized,
    find_harness_root,
    verification_yaml_path,
)
from keepsail.core.reducer import derive_state
from keepsail.engineering import gh
from keepsail.engineering.pr_metadata import (
    PrSlugLookupError,
    resolve_slug_from_pr_body_strict,
)
from keepsail.engineering.verification_config import load_verification_config
from keepsail.exit_codes import (
    EXIT_EXTERNAL_TOOL,
    EXIT_GENERIC,
    EXIT_NO_CONFIG,
    EXIT_OK,
    EXIT_VALIDATION,
)
from keepsail.sensors import Activity, WorkspaceContext
from keepsail.sensors.dispatcher import (
    ONESHOT_DISPATCHER_PARALLELISM,
    ONESHOT_DISPATCHER_TIMEOUT_S,
    SensorDispatcher,
)
from keepsail.sensors.verification_runner import (
    VerificationRunner,
    collectable_check_ids,
)
from keepsail.store import changes


@click.command("verify")
@click.argument("slug", required=False)
@click.option(
    "--pr",
    "pr",
    default=None,
    help=(
        "PR number — when no positional <slug> is given, resolves the slug "
        "from the PR body's keepsail metadata block."
    ),
)
@click.option(
    "--layer",
    type=click.Choice(["baseline", "adapter", "user"]),
    default=None,
    help="Restrict the run to a single verification layer.",
)
@click.option(
    "--check",
    "check",
    multiple=True,
    help="Run only checks with this id (repeatable).",
)
@click.option(
    "--rerun",
    is_flag=True,
    help="Run every local check even when a passing conclusion for the same product "
         "content and check definition is already recorded.",
)
@click.pass_context
def verify_cmd(
    ctx: click.Context,
    slug: str | None,
    pr: str | None,
    layer: str | None,
    check: tuple[str, ...],
    rerun: bool,
) -> None:
    """Run the local verification checks for a change and record their conclusions.

    With an effective plan approval the trusted base's checks run against the
    committed HEAD (the worktree must be clean before and after); a passing
    conclusion already recorded for the same product content and check
    definition is reused unless `--rerun` is given.  Checks whose source is CI
    are not run here: import their conclusions with `keepsail checks import`.
    """
    try:
        root = find_harness_root(Path(ctx.obj.get("workspace") or "."))
    except HarnessNotInitialized as e:
        click.echo(
            format_error(subcommand="verify", message=e.message, hint=e.hint),
            err=True,
        )
        sys.exit(EXIT_NO_CONFIG)

    # Slug resolution: positional wins; else --pr fetches the PR body + parses
    # the §2.5 metadata block (Phase 14 Task 14.3); else active change.
    # IMPORTANT: --pr exit-code classification DIVERGES from `pr validate` —
    # see this module's docstring + engineering/pr_metadata.py for the matrix.
    resolved: str | None
    if slug:
        resolved = slug
    elif pr is not None:
        # --pr is a `str` Click option (back-compat: we keep it str so a URL
        # form could be supported later without breaking the CLI surface).
        # Non-int → clean EXIT_VALIDATION (no traceback, no gh call).
        try:
            pr_int = int(pr)
        except ValueError:
            click.echo(
                format_error(
                    subcommand="verify",
                    message=f"--pr value must be an integer: {pr!r}",
                    hint="Pass the PR number, e.g. `--pr 42`.",
                ),
                err=True,
            )
            sys.exit(EXIT_VALIDATION)
        # Fetch at the CLI boundary so tests can patch `cli.verify.gh.view_pr`
        # (Phase 12 pattern, parallel with `cli/pr.py`). gh.GhError → exit 4.
        try:
            body = gh.view_pr(pr_int, fields=["body"])["body"] or ""
        except gh.GhError as e:
            click.echo(
                format_error(
                    subcommand="verify",
                    message=f"could not fetch PR #{pr_int}: {e}",
                    hint=(
                        "Check the PR number, `gh auth status`, and the "
                        "current repo."
                    ),
                ),
                err=True,
            )
            sys.exit(EXIT_EXTERNAL_TOOL)
        try:
            resolved = resolve_slug_from_pr_body_strict(body, pr_number=pr_int)
        except PrSlugLookupError as e:
            click.echo(
                format_error(subcommand="verify", message=e.message, hint=e.hint),
                err=True,
            )
            sys.exit(e.exit_code)
    else:
        governing = changes.governing_change(root)
        resolved = governing.change_id if governing is not None else None
    if resolved is None:
        click.echo(
            format_error(
                subcommand="verify",
                message="no change specified and no active change found",
                hint="Pass a `<slug>` or run `keepsail change start <slug>` first.",
            ),
            err=True,
        )
        sys.exit(EXIT_VALIDATION)

    # One view of the Change for the whole command: the precheck below and the
    # runner (through the context) derive from the same read.
    log = changes.read(root, resolved)
    _cs = derive_state(log).get(resolved)
    if _cs is not None and _cs.effective_approval is None:
        from keepsail.core.canonical_record import ApprovalError
        from keepsail.core.transition_guard import validate_legacy_risk_boundary

        try:
            validate_legacy_risk_boundary(root)
        except (ApprovalError, OSError, ValueError) as exc:
            click.echo(format_error(subcommand="verify", message=str(exc)), err=True)
            sys.exit(EXIT_VALIDATION)

    from keepsail.core.risk_boundary import legacy_trust_notice

    legacy_notice = legacy_trust_notice(root)
    if legacy_notice is not None and not ctx.obj.get("quiet"):
        click.echo(legacy_notice, err=True)

    # Pre-load the same configuration the runner will execute, so configuration
    # errors are precise and a candidate cannot select the trusted check list.
    trusted = _cs is not None and isinstance(_cs.effective_approval, dict)
    config_label = ("trusted baseline .harness/verification.yaml" if trusted
                    else str(verification_yaml_path(root)))
    try:
        if trusted:
            from keepsail.core.git_objects import regular_blob_text
            from keepsail.core.git_subject import resolve_contract_base
            from keepsail.engineering.verification_config import parse_verification_config

            cfg = parse_verification_config(regular_blob_text(
                root, resolve_contract_base(root), ".harness/verification.yaml"))
        else:
            cfg = load_verification_config(verification_yaml_path(root))
    except FileNotFoundError:
        click.echo(
            format_error(
                subcommand="verify",
                message=f"verification config not found at {verification_yaml_path(root)}",
                hint="Run `keepsail init` to create `.harness/verification.yaml`.",
            ),
            err=True,
        )
        sys.exit(EXIT_NO_CONFIG)
    except yaml.YAMLError as e:
        click.echo(
            format_error(
                subcommand="verify",
                message=f"{config_label} is not valid YAML: {e}",
                hint="Fix the YAML syntax in `.harness/verification.yaml`.",
            ),
            err=True,
        )
        sys.exit(EXIT_VALIDATION)
    except ValueError as e:
        # VerificationConfigError / InterpolationError both subclass ValueError;
        # the exception message is already descriptive.
        click.echo(
            format_error(subcommand="verify", message=str(e)),
            err=True,
        )
        sys.exit(EXIT_VALIDATION)

    # Legacy work uses this workspace precheck. With an approval, the runner
    # validates selected IDs against the trusted configuration it will execute.
    if check:
        collectable = collectable_check_ids(cfg, layer=layer)
        unknown = [c for c in check if c not in collectable]
        if unknown:
            in_layer = f" in layer {layer!r}" if layer else ""
            click.echo(
                format_error(
                    subcommand="verify",
                    message=f"no such {'trusted ' if trusted else ''}check{in_layer}: "
                            f"{', '.join(sorted(unknown))}",
                    hint=("Check the trusted baseline's check IDs" if trusted else
                          "Check the ids in `.harness/verification.yaml`")
                    + (" or drop `--layer`." if layer else "."),
                ),
                err=True,
            )
            sys.exit(EXIT_VALIDATION)

    # HG-01: carry the change's recorded framework so VerificationRunner can
    # resolve ${SPEC_PATH}/${PLAN_PATH} via the adapter. None when unknown.
    ctx_ws = WorkspaceContext(
        workspace_root=root,
        git_branch=None,
        active_change_id=resolved,
        framework=_cs.framework if _cs is not None else None,
        change_log=log,
    )
    dispatcher = SensorDispatcher(
        [VerificationRunner()],
        change_id=resolved,
        context=ctx_ws,
        timeout_s=ONESHOT_DISPATCHER_TIMEOUT_S,
        max_parallelism=ONESHOT_DISPATCHER_PARALLELISM,
    )
    activity = Activity(
        type="cli_verify",
        change_id=resolved,
        payload={"layer": layer, "checks": list(check) or None, "rerun": rerun},
    )
    if not ctx.obj.get("quiet") and not ctx.obj.get("json"):
        for spec in [*cfg.checks, *cfg.adapter_provided]:
            if spec.ci is not None:
                click.echo(f"keepsail: check {spec.id!r} comes from CI: run "
                           f"`keepsail checks import {resolved}`", err=True)
    # The dispatcher emits verification_passed/failed + refreshes the caches
    # internally; verify neither emits nor refreshes.
    results = dispatcher.on_activity(activity)

    if not results:
        # The lone VerificationRunner crashed or timed out (its
        # sensor_crashed / sensor_timeout_exceeded event was auto-emitted by
        # the dispatcher, but no verdict came back).
        click.echo(
            format_error(
                subcommand="verify",
                message="verification did not complete (sensor crashed or timed out)",
                hint="Check `.harness/events.jsonl` for a sensor_crashed event.",
            ),
            err=True,
        )
        sys.exit(EXIT_GENERIC)

    result = results[0]
    passed = result.status == "pass"
    exit_code = EXIT_OK if passed else EXIT_VALIDATION
    partial = passed and result.suggested_action is not None

    if ctx.obj.get("json"):
        click.echo(
            json_envelope(
                command="verify",
                status="warning" if partial else "pass" if passed else "fail",
                exit_code=exit_code,
                # result.details IS the frozen verify --json data block
                # (verify_data_block); lift it verbatim — do NOT reshape.
                data=result.details,
                errors=([{"code": "partial_verification", "message": result.summary}]
                        if partial else [{"code": "verification_failed", "message": result.summary}]
                        if not passed and result.details is None else None),
            )
        )
    elif not ctx.obj.get("quiet"):
        # One-line `result.summary` stays on STDOUT for back-compat with
        # anything grepping the exact "verification {verdict} (N checks, M
        # failed)" string. On failure, the rich per-check breakdown + the
        # summary_path go to STDERR (failure detail follows convention) —
        # see cli/verify_render.py for the renderer + OPEN-ITEMS #6 / S6 for
        # the smoke-walkthrough that motivated this.
        click.echo(result.summary)
        for note in result.notes:
            click.echo(note, err=True)
        if not passed:
            rich = render_failure_summary(result.details or {})
            if rich:
                click.echo(rich, err=True)

    sys.exit(exit_code)
