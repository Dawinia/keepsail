"""`status` command — read-only view of per-change current state.

Per cli-command-surface §3.5. Three call shapes:
- `status <slug>`     → render that one change (empty result if slug unknown).
- `status --all`      → render every change, including terminal states.
- `status` (no args)  → the Change that governs the work here.

The no-args shape asks `changes.governing_change`, the same question the gate,
resume and done ask, so they never drift: the unfinished Change named by
`KEEPSAIL_CHANGE_ID`, else the most recently active one. NOT git-branch parsing.
When that cannot be established the output says why and what to do (exit 2); it is
never shown as "no active Change".

This command never emits; listing shapes complete the derived caches they read.
"""

from __future__ import annotations

import os
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

import click

from keepsail.cli.errors import format_error
from keepsail.cli.output import json_envelope
from keepsail.core.events import EventSchemaError
from keepsail.core.paths import (
    HarnessNotInitialized,
    find_harness_root,
    legacy_trust_files,
)
from keepsail.core.reducer import derive_state
from keepsail.core.risk_boundary import legacy_trust_notice
from keepsail.core.scope_match import GitScopeError
from keepsail.engineering.delivery_policy import (
    approval_recognition,
    delivery_details,
    risk_boundary_details,
)
from keepsail.exit_codes import EXIT_NO_CONFIG, EXIT_OK, EXIT_VALIDATION
from keepsail.gates.next_step import NextStep, merged_changes, next_step
from keepsail.store import changes
from keepsail.store.changes import ChangeLog, NotEstablished


def _trusted_policy_error(root: Path) -> str | None:
    """Why the trusted recognition policy cannot be used (e.g. a signed-plan policy)."""
    from keepsail.core.approval import ApprovalError, recognition_contract_active
    from keepsail.core.scope_match import GitScopeError

    try:
        recognition_contract_active(root)
    except (ApprovalError, GitScopeError, OSError, ValueError) as exc:
        return str(exc)
    return None


def _required_check_states(root: Path, cs: Any, summary: dict[str, Any] | None = None,
                           log: ChangeLog | None = None) -> dict[str, Any] | None:
    """Each required check of the trusted base for the current candidate (plan C2.7).

    `summary` is the Change's derived summary (listing commands): its latest
    conclusions per product tree stand in for reading the Change log. Otherwise
    `log` is the Change's log value (read here when not given)."""
    if not isinstance(getattr(cs, "effective_approval", None), dict):
        return None
    from keepsail.core.check_conclusions import (
        candidate_commit,
        check_states,
        latest_conclusions,
        product_tree,
        trusted_checks,
    )
    from keepsail.core.review_verdict import read_change_events

    try:
        trusted = trusted_checks(root)
        commit = candidate_commit(root, cs)
        tree = product_tree(root, commit)
    except (ValueError, GitScopeError) as exc:
        return {"error": str(exc)}
    found_id: str | None = None
    found_value: dict[str, Any] | None = None
    if summary is not None:
        stored = (summary.get("checks") or {}).get(tree)
        if isinstance(stored, dict):
            found_id, found_value = stored["event_id"], stored["check_conclusions"]
    else:
        if log is None or log.change_id != cs.change_id:
            log = changes.read(root, cs.change_id)
        found = latest_conclusions(read_change_events(log, cs.change_id), tree)
        if found is not None:
            found_id, found_value = found[0].event_id, found[1]
    return {"candidate_commit": commit, "product_tree": tree,
            "conclusions_event_id": found_id,
            "checks": check_states(found_value, trusted.contract, trusted.builtin_version)}


def _echo_required_checks(details: dict[str, Any] | None) -> None:
    if details is None:
        return
    if "error" in details:
        click.echo(f"  required check conclusions unavailable: {details['error']}")
        return
    click.echo(f"  required check conclusions for {details['candidate_commit']}:")
    for row in details["checks"]:
        state = row["state"]
        if state == "failed":
            state = f"failed ({row['status']})"
        click.echo(f"    {row['source']}/{row['id']} [{row['origin']}]: {state}")


def _echo_risk_boundary(details: dict[str, Any] | None) -> None:
    if details is None:
        return
    if details["status"] != "changed":
        click.echo(f"  risk boundary: {details['reason']}")
        return
    click.echo("  risk-boundary change: " + ("; ".join(details["labels"]) or "obligations changed")
               + ("" if details["declared"] else " (plan lacks RISK-BOUNDARY)"))
    for row in details["obligation_changes"]:
        before = f" {row['before']!r}" if "before" in row else ""
        after = f" -> {row['after']!r}" if "after" in row else ""
        click.echo(f"    {row['direction']} {row['object']}{row['path']}:{before}{after}")
    acceptance = details["acceptance"]
    if acceptance is None:
        click.echo("    owner acceptance: none recorded (run `keepsail policy accept`)")
    else:
        actor = acceptance["actor"]
        click.echo(f"    owner acceptance: {actor['identifier']} ({actor['type']}) at "
                   f"{acceptance['ts']}, event {acceptance['event_id']}, "
                   f"{'matches' if acceptance['matches'] else 'STALE: run policy accept again'}")


def _echo_not_established(ctx: click.Context, exc: NotEstablished) -> None:
    if ctx.obj.get("json"):
        click.echo(json_envelope(command="status", status="fail", exit_code=EXIT_VALIDATION,
                                 errors=[{"code": "not_established", "message": exc.message,
                                          "hint": exc.hint}]))
        return
    click.echo(f"keepsail: {exc.message}.")
    click.echo("  This does not mean there is none: product edits are blocked until it can be "
               "established.")
    click.echo(f"  next: {exc.hint}")


@click.command("status")
@click.argument("slug", required=False)
@click.option(
    "--all",
    "all_changes",
    is_flag=True,
    help="Show every change, including ARCHIVED + ABANDONED.",
)
@click.pass_context
def status_cmd(ctx: click.Context, slug: str | None, all_changes: bool) -> None:
    """Show current state for one change, all changes, or the change that governs the work."""
    # Mutex: `status <slug> --all` is incoherent — `--all` is a list-everything
    # flag, `<slug>` is a single-object selector. Reject at parse time with an
    # actionable error rather than silently letting one shadow the other.
    # Symmetric with `change list --active --archived` (same exit 2 + Hint).
    if all_changes and slug:
        click.echo(
            format_error(
                subcommand="status",
                message="--all cannot be combined with a slug argument",
                hint=("Use `status <slug>` to query one change OR `status --all` to list all."),
            ),
            err=True,
        )
        sys.exit(EXIT_VALIDATION)
    try:
        root = find_harness_root(Path(ctx.obj.get("workspace") or "."))
    except HarnessNotInitialized as e:
        # Route remediation to format_error's `Hint:` line per the format
        # contract (message stays one-line; remediation is a separate field).
        click.echo(
            format_error(subcommand="status", message=e.message, hint=e.hint),
            err=True,
        )
        sys.exit(EXIT_NO_CONFIG)
    from keepsail.store.changes import index_state, load_summaries

    # Listing shapes (no Change, --all) read each Change's derived summary only
    # (plan C1.2); `status <change>` reads that Change's own log.
    listed: dict[str, dict[str, Any]] | None = None
    others: list[NextStep] = []  # merged but not archived, besides the one shown
    one_log: ChangeLog | None = None
    if all_changes:
        listed = load_summaries(root)
        target = [index_state(s["state"]) for s in listed.values()
                  if isinstance(s["state"], dict)]
    elif slug:
        # A command about one Change reads only that Change's log and refreshes
        # only its index entry (plan C1.2).
        try:
            one_log = changes.read(root, slug) if changes.has_log(root, slug) else None
        except ValueError:
            one_log = None
        known = None
        if one_log is not None and one_log.exists:
            changes.refresh(root, slug, after=one_log)
            known = derive_state(one_log).get(slug) if one_log.begun else None
        # Identifier semantics: a specific slug is an object identifier, NOT a
        # filter. When the user names a specific object that doesn't exist, exit
        # with EXIT_VALIDATION + actionable error — matches `change resume
        # <unknown>` (this CLI), `git show <bad-sha>`, `docker inspect <missing>`,
        # `kubectl get pod <missing>`, `gh pr view <missing>`. Filter commands
        # (`change list`) returning empty stays exit 0.
        if known is None:
            click.echo(
                format_error(
                    subcommand="status",
                    message=f"unknown change slug: {slug!r}",
                    hint="Run `keepsail change list` to see known changes.",
                ),
                err=True,
            )
            sys.exit(EXIT_VALIDATION)
        target = [known]
    else:
        try:
            governing = changes.governing_change(root)
        except NotEstablished as exc:
            _echo_not_established(ctx, exc)
            sys.exit(EXIT_VALIDATION)
        target = [] if governing is None else [governing]
        if governing is not None:
            others = merged_changes(root, besides=governing.change_id)
        # Named: only that Change's files are looked at. Not named, the question was
        # about the whole workspace, so its caches are completed like by any listing.
        # What fails there does not matter to the answer: the Change's own log still tells.
        named = (governing is not None
                 and os.environ.get("KEEPSAIL_CHANGE_ID") == governing.change_id)
        try:
            listed = load_summaries(root, governing.change_id if governing and named else None)
        except (OSError, EventSchemaError):
            if governing is not None:
                one_log = changes.read(root, governing.change_id)

    def _summary(cs: Any) -> dict[str, Any] | None:
        return listed.get(cs.change_id) if listed is not None else None

    def _risk(cs: Any) -> dict[str, Any] | None:
        summary = _summary(cs)
        if summary is None:
            return risk_boundary_details(root, cs, log=one_log)
        return risk_boundary_details(root, cs,
                                     recorded_acceptance=summary["report"].get("acceptance"))

    def _next_text(cs: Any, step: NextStep) -> str | None:
        if cs.current_state in {"AWAITING_PLAN_REVIEW", "AWAITING_CODE_REVIEW"}:
            return (
                "Use the current review recognition contract and import applicable evidence with "
                f"`keepsail review import {cs.change_id} --evidence -`."
            )
        return step.text

    def _no_review_details(cs: Any) -> dict[str, Any] | None:
        if cs.no_review_decision is None:
            return None
        from keepsail.core.approval import ApprovalError, resolve_contract_base

        try:
            current_base: str | None = resolve_contract_base(root)
        except (ApprovalError, GitScopeError):
            current_base = None
        return {**cs.no_review_decision, "current_trusted_base": current_base,
                "base_matches": (current_base == cs.no_review_decision.get("trusted_base")
                                 if current_base is not None else None)}

    try:
        if ctx.obj.get("json"):
            from keepsail.core.state import TERMINAL_STATES
            from keepsail.store.changes import SUMMARY_FIELDS

            changes_data = []
            for cs in target:
                if all_changes and cs.current_state in TERMINAL_STATES:
                    # `--all` reads terminal Changes from the index summary only
                    # (plan C1.2): emit just those fields, never defaults standing
                    # in for facts of the log. `status <slug>` shows the full state.
                    changes_data.append({"shape": "summary",
                                         **{k: getattr(cs, k) for k in SUMMARY_FIELDS}})
                    continue
                entry = {"shape": "full", **asdict(cs)}
                entry["no_review_decision"] = _no_review_details(cs)
                entry["delivery_policy"] = delivery_details(root, cs)
                entry["risk_boundary"] = _risk(cs)
                entry["required_check_states"] = _required_check_states(
                    root, cs, _summary(cs), one_log)
                # Recognition is checked against the Change's log; listing reads no log
                # (plan C1.2), so only `status <change>` reports it.
                if slug:
                    entry["approval_recognition"] = approval_recognition(root, cs)
                step = next_step(root, cs)
                entry["merged"] = step.merged
                entry["next"] = _next_text(cs, step)
                changes_data.append(entry)
            click.echo(
                json_envelope(
                    command="status",
                    status="pass",
                    exit_code=EXIT_OK,
                    data={"changes": changes_data,
                          "other_merged": [other.merged for other in others],
                          "trusted_policy_error": _trusted_policy_error(root),
                          "legacy_trust_files": legacy_trust_files(root)},
                )
            )
        else:
            notice = legacy_trust_notice(root)
            if notice is not None:
                click.echo(notice)
            trusted_error = _trusted_policy_error(root)
            if trusted_error is not None:
                click.echo(f"keepsail: trusted review policy is not usable: {trusted_error}")
            for cs in target:
                click.echo(f"{cs.change_id}: {cs.current_state}")
                click.echo(f"  last: {cs.last_event_type} @ {cs.last_event_at}")
                if cs.effective_approval is not None:
                    approval_id = cs.effective_approval.get("approval_id")
                    click.echo(f"  effective approval: {approval_id}")
                if cs.pending_revision is not None:
                    candidate_id = cs.pending_revision.get("candidate_id")
                    candidate_status = cs.pending_revision.get("status")
                    click.echo(f"  plan candidate: {candidate_id} ({candidate_status})")
                if cs.implementation_assessments:
                    click.echo(
                        f"  implementation assessments: {len(cs.implementation_assessments)}"
                    )
                if cs.coverage_manifest:
                    click.echo(f"  actual coverage: {len(cs.coverage_manifest)} file record(s)")
                if cs.current_code_subject is not None:
                    click.echo(f"  code subject: {cs.current_code_subject.get('subject_id')}")
                delivery = delivery_details(root, cs)
                if delivery is not None and delivery["status"] == "resolved":
                    click.echo(f"  trusted policy: {delivery['policy_digest']} "
                               f"at {delivery['trusted_base']}")
                    click.echo(f"  code review required: {delivery['code_review_required']} "
                               f"({delivery['code_review_reason']})")
                    checks = ", ".join(f"{item['source']}/{item['id']}"
                                       for item in delivery["required_checks"]) or "none"
                    click.echo(f"  required checks: {checks} "
                               f"({delivery['builtin_checks_version']})")
                    click.echo(f"  required project checks: {delivery['required_project_checks']}")
                    click.echo(f"  recorded subject matches committed diff: "
                               f"{delivery['subject_matches']}")
                elif delivery is not None:
                    click.echo(f"  delivery policy unavailable: {delivery['reason']}")
                _echo_required_checks(_required_check_states(root, cs, _summary(cs), one_log))
                recognition = approval_recognition(root, cs) if slug else None
                if recognition is not None and not recognition["recognized"]:
                    click.echo(f"  plan approval not recognized: {recognition['reason']}")
                _echo_risk_boundary(_risk(cs))
                if cs.no_review_decision is not None:
                    decision = _no_review_details(cs)
                    assert decision is not None
                    click.echo(f"  code review not required: {decision.get('reason')}")
                    click.echo(f"  decision base: {decision.get('trusted_base')}")
                    click.echo(f"  decision policy: {decision.get('policy_digest')}")
                    click.echo(f"  current trusted base: {decision.get('current_trusted_base')} "
                               f"(matches: {decision.get('base_matches')})")
                if cs.evidence_references:
                    click.echo(f"  external evidence: {len(cs.evidence_references)} record(s)")
                # `scope` is `dict[str, Any]` defaulting to {} — empty dict is
                # correctly falsy, so this skips changes that haven't reached
                # `plan_ready` yet (scope is populated from plan_ready payload).
                if cs.scope:
                    click.echo(f"  scope: {cs.scope}")
                step = next_step(root, cs)
                if step.merged is not None and not step.is_merged:
                    click.echo(f"  whether it was merged cannot be told: {step.merged['reason']}")
                nxt = _next_text(cs, step)
                if nxt:
                    click.echo(f"  next: {nxt}")
            for other in others:
                click.echo(other.text)
    except (ValueError, GitScopeError) as e:
        click.echo(format_error(subcommand="status", message=str(e)), err=True)
        sys.exit(EXIT_VALIDATION)
    sys.exit(EXIT_OK)
