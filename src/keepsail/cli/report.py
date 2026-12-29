"""`report` — roll up the event stream into an honest value summary (Stage 1).

Per docs/plans/2026-07-15-value-report-stage1.md (+ Stage 2, PR #83). Reads the
existing event stream plus the gate-block telemetry log
(`.harness/gate-blocks.jsonl`); emits nothing. Mirrors cli/status.py's find-root
+ json-envelope patterns.
"""
from __future__ import annotations

import sys
from dataclasses import asdict
from pathlib import Path

import click

from keepsail.cli.errors import format_error
from keepsail.cli.output import json_envelope
from keepsail.core.parse_ts import parse_ts
from keepsail.core.paths import HarnessNotInitialized, find_harness_root
from keepsail.engineering.delivery_policy import delivery_details, risk_boundary_details
from keepsail.engineering.value_report import (
    CostBreakdownRow,
    ValueReport,
    build_value_report_from_summaries,
)
from keepsail.exit_codes import EXIT_NO_CONFIG, EXIT_OK
from keepsail.store.changes import index_state
from keepsail.store.history import load_index


def _fmt_tokens(n: int | None) -> str:
    return "unknown" if n is None else f"{n:,}"


def _fmt_tokens_cell(n: int | None) -> str:
    return "—" if n is None else f"{n:,}"


def _breakdown_lines(r: ValueReport) -> list[str]:
    """Aggregate the per-record breakdown to one row per (role, source) for the
    human view; every group is shown, never capped (per-record detail stays in
    --json). Unknown tokens render '—', never 0."""
    if not r.cost_breakdown:
        return []
    groups: dict[tuple[str, str], list[CostBreakdownRow]] = {}
    for row in r.cost_breakdown:
        groups.setdefault((row.role, row.source), []).append(row)
    lines = [
        "",
        "Review cost breakdown (review-side only, self-reported, partial)",
        "  role/source                tokens",
    ]
    for (role, source), rows in sorted(groups.items()):
        known = [row.tokens for row in rows if row.tokens is not None]
        tokens_cell = _fmt_tokens_cell(sum(known) if known else None)
        label = _one_line(f"{role}/{source}")
        lines.append(f"  {label:<22} {tokens_cell:>10}")
    for row in r.cost_breakdown:
        lines.append("  external conclusion: " + _one_line(
            f"{row.change_id} {row.record_id} {row.outcome}; "
            f"process={row.source}/{row.process_version}; issuer={row.issuer}; "
            f"subject={row.subject_id}; historical_only={row.historical_only}; "
            f"supersedes={row.supersedes or '(none)'}"
        ))
    lines.append("  External records have no invocation count.")
    lines.append("  per-record detail: keepsail --json report -> .cost_breakdown")
    return lines


def _one_line(text: str) -> str:
    """Reduce a field to safe, single-line, single-spaced text.

    One rule for one row: a reopen row is a single line, so nothing
    interpolated into it may break the line, forge column alignment, or steer the
    terminal. Applied per field rather than to the finished row so the separators
    stay intact.

    Non-printables become spaces and are then collapsed with the rest of the
    whitespace. This is a whitelist on purpose (AUTH-008): the two rounds before it
    each excluded one more class of character — newlines, then all whitespace — and
    each missed the next one, because `str.split()` only knows `str.isspace()` and
    `\\x1b` is not whitespace. A reason carrying `\\x1b[1A\\x1b[2K` moved the cursor up
    and erased the row printed above it, so one record could delete another
    from the display — understating the count, which is the direction
    `derive_reopens` exists to prevent. `str.isprintable()` is False for C0
    and C1 controls, bidi overrides, NBSP and the earlier rounds' newlines and tabs
    at once, and True for ordinary text in any script.

    Rendering only. `--json` still carries the recorded bytes.
    """
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())


def _fmt_when(ts: str) -> str:
    """`YYYY-MM-DD HH:MM UTC` when the timestamp parses, else the raw string.

    The zone marker is not decoration. This surface asks a human to falsify the
    record from memory, and time is the field memory keys on: a reviewer in UTC+8
    who reopened at 18:18 local reads an unlabelled `10:18` as somebody else's
    act — the exact misreading the count exists to prevent (AUTH-002).

    Marked rather than converted to local time: `report` also runs in CI and in
    other people's shells, where "local" is a different answer for the same row.

    Never drops the value: an unparseable timestamp still identifies which
    reopen a row is, and the row must appear either way.
    """
    parsed = parse_ts(ts)
    return parsed.strftime("%Y-%m-%d %H:%M UTC") if parsed is not None else ts


def _reopen_lines(r: ValueReport) -> list[str]:
    """The count first, then one row per reopen: when, which change, who, why.

    A zero is printed rather than omitted: a human who remembers reopening needs to tell
    "none recorded" from "the section isn't shown". Every field is collapsed to one line
    so no hostile value can forge a second row (AUTH-004, AUTH-005), and the reason is
    never truncated. A reason that renders as nothing is reported as absent rather than
    as a blank column. This is a rendering rule only; `--json` carries the recorded bytes.
    """
    lines = [
        "",
        "Reopened implementations",
        # A reopen returns to editing; later delivery must satisfy the then-applicable
        # policy. The event alone does not prove that another review took place.
        f"  - {r.reopens_total} frozen implementation(s) returned to editing, each one "
        "requiring a new completion under the applicable delivery policy before it can merge",
    ]
    if not r.reopens:
        return lines
    lines.append(
        "    If you remember reopening fewer than this, the difference was not you."
    )
    for record in r.reopens:
        reason = _one_line(record.reason) if record.reason is not None else ""
        lines.append("    " + "  ".join((
            _one_line(_fmt_when(record.timestamp)),
            _one_line(record.change_id),
            _one_line(record.actor),
            reason or "(no reason recorded)",
        )))
    lines.append("    Reasons are recorded verbatim and verified by nothing.")
    return lines


def _bottom_line(r: ValueReport) -> str:
    return (
        f"Observed: {r.edits_blocked} held edit target(s), "
        f"{r.undisclosed_bypasses} undisclosed bypass(es). "
        "These partial metrics do not measure total verification/CI value or independent defects."
    )


def _render_human(r: ValueReport) -> str:
    window = f"{r.since or 'all'} - {r.until or 'now'}"
    lines = [
        "keepsail - what it did for you",
        f"  window: {window} - {r.changes_touched} change(s)",
        "",
        "Edit gate",
        f"  - {r.edits_blocked} distinct out-of-lifecycle edit target(s) the gate "
        "held (file x state; a conservative floor - retries collapse)",
    ]
    if r.undisclosed_bypasses:
        lines.append(
            f"  - WARNING {r.undisclosed_bypasses} gate bypass(es) went undisclosed "
            "(the gate was defeated - worth a look)"
        )
    lines += [
        "", "Review observations",
        f"  - external conclusions imported: {r.external_conclusions_imported} "
        f"(approve {r.external_approvals}, reject {r.external_rejections})",
        "  - actual reviewer invocations: unknown; external imports do not imply calls or "
        "current applicable approval",
        "", "Cost (recorded subtotals; review side only, self-reported, partial)",
        f"  - review tokens: {_fmt_tokens(r.review_tokens)}; data for "
        f"{r.review_records_with_usage}/{r.review_records_total} observable records; "
        f"{r.review_component_subtotals} component-only subtotal(s)",
        "  - main coding-agent cost and unrecorded external execution cost: unknown; "
        "record coverage does not establish complete token-component or invocation coverage",
    ]
    if r.review_reported_cost_usd is not None:
        lines.append(
            f"  - producer-reported cost: ${r.review_reported_cost_usd:,.2f} "
            f"(data for {r.review_records_with_reported_cost}/"
            f"{r.review_records_total} observable records; not a harness estimate)"
        )
    else:
        lines.append(
            f"  - monetary cost: unknown (0/{r.review_records_total} observable records)"
        )
    lines += [
        "",
        f"  Note: {r.armed_decisions} locked rule(s), verification and doc-sync also "
        "stand guard in the",
        "  prevention layer. Verify/CI failures are not counted as independent findings.",
    ]
    lines += _breakdown_lines(r)
    lines += _reopen_lines(r)
    lines += [
        "",
        _bottom_line(r),
    ]
    return "\n".join(lines)


def _render_brief(r: ValueReport) -> str:
    window = f"{r.since or 'all'}-{r.until or 'now'}"
    bits = [f"{_fmt_tokens(r.review_tokens)} recorded review tokens "
            f"({r.review_records_with_usage}/{r.review_records_total} records; partial)",
            f"{r.external_conclusions_imported} external conclusions "
            f"(approve {r.external_approvals}, reject {r.external_rejections})",
            "invocations/unrecorded cost unknown"]
    if r.edits_blocked:
        bits.append(f"{r.edits_blocked} distinct target(s) held")
    if r.undisclosed_bypasses:
        bits.append(f"{r.undisclosed_bypasses} undisclosed bypass(es)")
    return f"{window}: " + ", ".join(bits) + "."


@click.command("report")
@click.option(
    "--since",
    default=None,
    help="Only count events and gate-block records on/after this ISO date "
    "(e.g. 2026-07-01). Unparseable = no lower bound (never errors).",
)
@click.option(
    "--until",
    default=None,
    help="Only count events and gate-block records on/before this ISO date (a bare "
    "date counts through the end of that day). Unparseable = no upper bound.",
)
@click.option("--brief", is_flag=True, help="One-line summary only.")
@click.pass_context
def report_cmd(ctx: click.Context, since: str | None, until: str | None, brief: bool) -> None:
    """Show what keepsail measurably did for you over a repo/time-window."""
    try:
        root = find_harness_root(Path(ctx.obj.get("workspace") or "."))
    except HarnessNotInitialized as e:
        click.echo(
            format_error(subcommand="report", message=e.message, hint=e.hint),
            err=True,
        )
        sys.exit(EXIT_NO_CONFIG)
    # A listing command: every Change's report facts come from its derived
    # summary.json; only a missing or stale summary's log is read (plan C1.2).
    records, summaries = load_index(root)
    r = build_value_report_from_summaries(
        summaries, since=since, until=until, workspace_root=root,
    )
    policies = []
    risk_boundaries = []
    if ctx.obj.get("json") or not brief:
        for change_id, record in records.items():
            # Unfinished Changes carry their full derived state in the index.
            state = index_state(record)
            details = delivery_details(root, state)
            if details is not None:
                policies.append({"change_id": change_id, **details})
            summary = summaries.get(change_id)
            risk = risk_boundary_details(
                root, state, recorded_acceptance=(
                    summary.get("acceptance") if isinstance(summary, dict) else None))
            if risk is not None:
                risk_boundaries.append({"change_id": change_id, **risk})
    if ctx.obj.get("json"):
        click.echo(
            json_envelope(
                command="report", status="pass", exit_code=EXIT_OK,
                data={**asdict(r), "current_delivery_policies": policies,
                      "current_risk_boundary_changes": risk_boundaries},
            )
        )
    elif brief:
        click.echo(_render_brief(r))
    else:
        click.echo(_render_human(r))
        if policies:
            click.echo("\nCurrent delivery policies (independent of report window):")
            for policy in policies:
                if policy["status"] != "resolved":
                    click.echo(f"  {policy['change_id']}: unavailable ({policy['reason']})")
                    continue
                checks = ", ".join(f"{item['source']}/{item['id']}"
                                   for item in policy["required_checks"]) or "none"
                click.echo(f"  {policy['change_id']}: base={policy['trusted_base']} "
                           f"policy={policy['policy_digest']}")
                click.echo(f"    code review required: {policy['code_review_required']} "
                           f"({policy['code_review_reason']}); required checks: {checks} "
                           f"({policy['builtin_checks_version']})")
                click.echo(f"    required project checks: {policy['required_project_checks']}")
        if risk_boundaries:
            click.echo("\nCurrent risk-boundary changes (owner-recorded acceptance):")
            for risk in risk_boundaries:
                if risk["status"] != "changed":
                    click.echo(f"  {risk['change_id']}: {risk['reason']}")
                    continue
                click.echo(f"  {risk['change_id']}: " + ("; ".join(risk["labels"]) or "changed"))
                click.echo(f"    obligation changes: {len(risk['obligation_changes'])}")
                acceptance = risk["acceptance"]
                if acceptance is None:
                    click.echo("    owner acceptance: none recorded")
                else:
                    click.echo(f"    accepted by {acceptance['actor']['identifier']} "
                               f"({acceptance['actor']['type']}) at {acceptance['ts']}, "
                               f"event {acceptance['event_id']}, matches: "
                               f"{acceptance['matches']}")
        if r.no_review_decisions:
            click.echo("\nRecorded no-review decisions (historical):")
            for decision in r.no_review_decisions:
                click.echo(f"  {decision.get('change_id')}: {decision.get('reason')}")
                click.echo(f"    base={decision.get('trusted_base')} "
                           f"policy={decision.get('policy_digest')}")
    sys.exit(EXIT_OK)
