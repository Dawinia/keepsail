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

import json
import os
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any, TypedDict

import click

from keepsail.cli.errors import format_error
from keepsail.cli.output import json_envelope
from keepsail.core.events import EventSchemaError
from keepsail.core.merged_change import MergeFinding, find_merge, merge_details, merge_notice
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
from keepsail.gates.decisions import SUGGESTIONS
from keepsail.store import changes
from keepsail.store.changes import ChangeLog, NotEstablished


class _ReviewProgress(TypedDict):
    reviewer: str
    min_independent: int
    required_sources: list[str]
    imported_sources: list[str]
    pending_sources: list[str]
    failed_sources: list[str]
    retained_sources: list[str]
    stale_sources: list[str]
    automatic_rounds_used: int
    automatic_rounds_remaining: int
    available_authorizations: list[str]
    packet: dict[str, object] | None
    source_profiles: dict[str, dict[str, object]]
    next_command: str


REVIEW_STATE_REVIEWER: dict[str, str] = {
    "AWAITING_PLAN_REVIEW": "plan-reviewer",
    "AWAITING_CODE_REVIEW": "code-reviewer",
    "CODE_REVIEW_REJECTED": "code-reviewer",
}


def _format_agent_option_value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "null"
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True)
    return str(value)


def _format_agent_options(options: dict[str, object]) -> str:
    return ", ".join(
        f"{key}={_format_agent_option_value(value)}" for key, value in sorted(options.items())
    )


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
    others: list[MergeFinding] = []  # merged but not archived, besides the one shown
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
            others = changes.merged_changes(root, besides=governing.change_id)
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

    def _reviewer_info(cs: Any) -> tuple[str | None, Any | None]:
        # New-contract Changes carry their own immutable approval/evidence
        # references.  Do not load the retired producer governance/profile
        # files just because the state happens to be an awaiting-review state.
        if (
            getattr(cs, "effective_approval", None) is not None
            or getattr(cs, "pending_revision", None) is not None
            or getattr(cs, "evidence_references", [])
        ):
            return None, None
        from keepsail.engineering.review_governance import (
            ReviewGovernanceError,
            load_review_governance,
            review_governance_path,
        )

        reviewer = REVIEW_STATE_REVIEWER.get(cs.current_state)
        if reviewer is None:
            return None, None
        if not review_governance_path(root).exists():
            return None, None
        governance = load_review_governance(root)
        if reviewer not in governance.roles:
            raise ReviewGovernanceError(f"review role {reviewer!r} is not configured")
        return reviewer, governance

    def _next_step(cs: Any, reviewer: str | None) -> str | None:
        if reviewer is None and cs.current_state in {
            "AWAITING_PLAN_REVIEW", "AWAITING_CODE_REVIEW",
        }:
            return (
                "Use the current review recognition contract and import applicable evidence with "
                f"`keepsail review import {cs.change_id} --evidence -`."
            )
        return SUGGESTIONS.get(cs.current_state)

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

    def _review_progress(
        change_id: str, reviewer: str, governance: Any
    ) -> _ReviewProgress:
        from keepsail.core.review_verdict import read_change_events
        from keepsail.core.scope_match import resolve_commit
        from keepsail.engineering.review_profiles import load_review_profiles
        from keepsail.engineering.review_runs import derive_review_execution

        log = (one_log if one_log is not None and one_log.change_id == change_id
               else changes.read(root, change_id))
        events = read_change_events(log, change_id)
        execution = derive_review_execution(events, reviewer)
        role = governance.roles[reviewer]
        # The retired local draft packet (`.harness/pending-reviews/`) is no longer
        # read: historical review data is shown without a packet.
        packet: dict[str, Any] | None = None
        contract_digest = target_head = profile_digest = None
        try:
            current_head: str | None = resolve_commit(root)
        except GitScopeError:
            current_head = None
        packet_stale = (
            packet is not None and current_head is not None and target_head != current_head
        )

        def matches_packet(round_state: Any) -> bool:
            return bool(
                packet is not None
                and round_state.contract_digest == contract_digest
                and round_state.target_head == target_head
                and round_state.profile_digest == profile_digest
            )

        latest: dict[str, Any] = {}
        stale: set[str] = set()
        for round_state in execution.rounds:
            matches = matches_packet(round_state)
            for source, run in round_state.runs.items():
                if matches:
                    latest[source] = run
                elif run.status == "imported":
                    stale.add(source)
        imported = sorted(source for source, run in latest.items() if run.status == "imported")
        stale.difference_update(imported)
        current_round = execution.rounds[-1] if execution.rounds else None
        current_round_matches = bool(current_round is not None and matches_packet(current_round))
        retained = list(execution.retained_sources) if current_round_matches else []
        if packet_stale:
            stale.update(imported)
            stale.update(retained)
            imported = []
            retained = []
        if current_round is not None and current_round_matches:
            pending = sorted(
                source for source, run in current_round.runs.items() if run.status == "pending"
            )
            failed = sorted(
                source for source, run in current_round.runs.items() if run.status == "failed"
            )
        else:
            pending = []
            failed = []
        if packet_stale:
            pending = []
            failed = []
        profiles = load_review_profiles(root)
        source_profiles: dict[str, dict[str, object]] = {}
        for source in role.participants:
            profile_payload: dict[str, object] = {
                "kind": governance.sources[source].kind,
            }
            if source in profiles.sources:
                profile_payload.update(
                    {
                        "protocol": profiles.sources[source].protocol,
                        "model": profiles.sources[source].model,
                        "cost_class": profiles.sources[source].cost_class,
                        "agent_options": profiles.sources[source].agent_options,
                    }
                )
            source_profiles[source] = profile_payload
        remaining_rounds = max(
            role.max_automatic_rounds - execution.automatic_rounds_this_change, 0
        )
        next_command = (
            "Historical review data only; retired execution commands cannot resume it. "
            "Assess this Change under the active recognition contract, snapshot an applicable "
            "plan/code subject and import recognized external evidence with "
            f"keepsail review import {change_id} --evidence <path>. "
            "Historical skip/failure is not approval."
        )
        return {
            "reviewer": reviewer,
            "min_independent": role.min_independent,
            "required_sources": list(role.participants),
            "imported_sources": imported,
            "pending_sources": pending,
            "failed_sources": failed,
            "retained_sources": retained,
            "stale_sources": sorted(stale),
            "automatic_rounds_used": execution.automatic_rounds_this_change,
            "automatic_rounds_remaining": remaining_rounds,
            "available_authorizations": list(execution.available_authorization_ids),
            "packet": None,
            "source_profiles": source_profiles,
            "next_command": next_command,
        }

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
                reviewer, governance = _reviewer_info(cs)
                merged = find_merge(root, cs)
                entry["merged"] = merge_details(root, merged)
                entry["next"] = ((merge_notice(root, merged) if merged else None)
                                 or _next_step(cs, reviewer))
                if reviewer is not None:
                    assert governance is not None
                    entry["reviewer"] = reviewer
                    # Historical review progress is folded from the Change's log,
                    # so only `status <change>` shows it; listing shapes read no
                    # Change log (plan C1.2).
                    if slug:
                        entry["review_progress"] = _review_progress(
                            cs.change_id, reviewer, governance)
                changes_data.append(entry)
            click.echo(
                json_envelope(
                    command="status",
                    status="pass",
                    exit_code=EXIT_OK,
                    data={"changes": changes_data,
                          "other_merged": [merge_details(root, other) for other in others],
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
                reviewer, governance = _reviewer_info(cs)
                if reviewer is not None and not slug:
                    # Listing shapes read no Change log (plan C1.2).
                    click.echo(f"  reviewer: {reviewer} (execution protocol); historical "
                               f"review progress: run `keepsail status {cs.change_id}`")
                elif reviewer is not None:
                    assert governance is not None
                    progress = _review_progress(cs.change_id, reviewer, governance)
                    imported = progress["imported_sources"]
                    required = progress["required_sources"]
                    click.echo(f"  reviewer: {reviewer} (execution protocol)")
                    click.echo(
                        "  historical review progress: "
                        f"{len(imported)}/{progress['min_independent']} imported source(s)"
                    )
                    click.echo(
                        "    historical automatic rounds: "
                        f"{progress['automatic_rounds_used']} used, "
                        f"{progress['automatic_rounds_remaining']} remaining"
                    )
                    packet = progress["packet"]
                    if isinstance(packet, dict):
                        packet_target = packet.get("target_head")
                        current_head = packet.get("current_head")
                        stale_suffix = "; stale" if packet.get("stale") else ""
                        click.echo(
                            f"    packet target: {packet_target} "
                            f"(current: {current_head or 'unknown'}{stale_suffix})"
                        )
                    if imported:
                        click.echo(f"    imported: {', '.join(imported)}")
                    remaining = [source for source in required if source not in imported]
                    if remaining:
                        click.echo(f"    remaining: {', '.join(remaining)}")
                    if progress["pending_sources"]:
                        click.echo(f"    pending: {', '.join(progress['pending_sources'])}")
                    if progress["failed_sources"]:
                        click.echo(f"    failed: {', '.join(progress['failed_sources'])}")
                    if progress["retained_sources"]:
                        click.echo(f"    retained: {', '.join(progress['retained_sources'])}")
                    if progress["stale_sources"]:
                        click.echo(f"    stale: {', '.join(progress['stale_sources'])}")
                    for source in required:
                        click.echo(f"    {source}:")
                        profile = progress["source_profiles"].get(source, {})
                        protocol = profile.get("protocol")
                        model = profile.get("model")
                        cost_class = profile.get("cost_class")
                        options = profile.get("agent_options")
                        if protocol:
                            click.echo(f"      protocol: {protocol}")
                        if model:
                            click.echo(f"      model: {model}")
                        if cost_class:
                            click.echo(f"      cost_class: {cost_class}")
                        if isinstance(options, dict) and options:
                            click.echo(f"      agent_options: {_format_agent_options(options)}")
                    click.echo(f"  review next: {progress['next_command']}")
                merged = find_merge(root, cs)
                if merged is not None and merged.commit is None:
                    click.echo(f"  whether it was merged cannot be told: {merged.reason}")
                nxt = ((merge_notice(root, merged) if merged else None)
                       or _next_step(cs, reviewer))
                if nxt:
                    click.echo(f"  next: {nxt}")
            for other in others:
                click.echo(merge_notice(root, other))
    except (ValueError, GitScopeError) as e:
        click.echo(format_error(subcommand="status", message=str(e)), err=True)
        sys.exit(EXIT_VALIDATION)
    sys.exit(EXIT_OK)
