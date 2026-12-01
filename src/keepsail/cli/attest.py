"""`keepsail attest` — Layer-2 CI merge gate (HG-DF item C).

`attest write <slug>` snapshots a change's committed attestation
(`.harness/attestations/<slug>.jsonl`); `attest verify --base --head` is the CI
gate that fails when any changed file lacks a complete, ordered, scope-covering
attestation. The `git` boundary lives here (patchable in tests), mirroring how
`cli/pr.py` keeps the `gh` boundary at the CLI import site.

Exit codes:
- `attest write`: 0 ok / 1 no events for the slug / 3 no `.harness/`.
- `attest verify`: 0 pass / 2 blocker(s) (EXIT_VALIDATION) / 3 no `.harness/` /
  4 git failure (EXIT_EXTERNAL_TOOL, FAIL-CLOSED — never a vacuous pass).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

import click

from keepsail.cli.errors import format_error
from keepsail.cli.output import json_envelope
from keepsail.core.paths import (
    HarnessNotInitialized,
    events_path,
    find_harness_root,
)
from keepsail.engineering.attestation import (
    ATTESTATION_FORMAT,
    ATTESTATIONS_DIRNAME,
    gate_bypass_for_attestation,
    independence_for_attestation,
    parse_name_status,
    verify_attestations,
    write_attestation,
)
from keepsail.exit_codes import (
    EXIT_EXTERNAL_TOOL,
    EXIT_GENERIC,
    EXIT_NO_CONFIG,
    EXIT_OK,
    EXIT_VALIDATION,
)


class _GitError(Exception):
    """`git diff` failed — translated to a FAIL-CLOSED exit 4 by the CLI."""


_INDEPENDENCE_LABELS: dict[str, str] = {
    "code_review": "code review independence",
    "plan_review": "plan review independence",
}


def _independence_line(role: str, item: dict[str, Any]) -> str:
    """One plain-ASCII disclosure line for one role of a validated attestation.

    Disclosure only — this never affects the verify pass/fail. The `ci` class is
    forward-compat (not producible via the current CLI; see design §4.1 row 2).

    The role is named in the prefix, which the code-review-only version did not do.
    Leaving one row as the bare `review independence:` beside a labelled plan row would
    read as "the review" and quietly claim the plan row's absence of meaning — the same
    kind of leftover narrower wording this cut had to widen elsewhere.
    """
    label = _INDEPENDENCE_LABELS[role]
    cls, who = item["classification"], item.get("reviewer")
    if cls == "external-evidence":
        process = item["process"]
        return (
            f"{label}: external evidence - process={process['id']}/{process['version']}, "
            f"issuer={item['issuer']}, evidence={item['evidence_id']}, "
            f"subject={item['subject_id']}, "
            f"importer={item['importer']} (independence not verified)"
        )
    if cls == "self-signed":
        return f"{label}: self-signed (self-review) - {who}"
    if cls == "independent":
        return f"{label}: independent - {who}"
    if cls == "skipped":
        if item.get("override"):
            return f"{label}: skipped (OVERRIDE: {item.get('reason')}) - {who}"
        return f"{label}: skipped - {who}"
    if cls == "ci":
        return f"{label}: ci"
    return f'{label}: unattributed (legacy "cli" placeholder)'


@click.group("attest")
def attest_group() -> None:
    """Lifecycle attestation: snapshot evidence + verify it covers a diff."""


@attest_group.command("write")
@click.argument("slug")
@click.option("--format", "output_format",
              type=click.Choice(["v2", "v3", "v1-bootstrap"] if ATTESTATION_FORMAT == "v2"
                                else ["v1-bootstrap"]),
              default=None,
              help=("Output version; an activated delivery policy selects v3 by default. "
                    "Otherwise the knowledge policy selects v2 or v1. Explicit formats never "
                    "fall back. "
                    "v1-bootstrap is limited to reader-first upgrades."
                    if ATTESTATION_FORMAT == "v2" else
                    "Output version; default is v1. Explicit formats never fall back. "
                    "v1-bootstrap is limited to reader-first upgrades."))
@click.option(
    "--disclose-gate-bypass",
    "disclose_reason",
    default=None,
    help="Disclose+justify that the gate was bypassed during this change "
    "(clears the merge-gate blocker).",
)
@click.pass_context
def attest_write(ctx: click.Context, slug: str, disclose_reason: str | None,
                 output_format: str | None) -> None:
    """Snapshot the per-change event slice to .harness/attestations/<slug>.jsonl."""
    try:
        root = find_harness_root(Path(ctx.obj.get("workspace") or "."))
    except HarnessNotInitialized as e:
        click.echo(
            format_error(subcommand="attest write", message=e.message, hint=e.hint),
            err=True,
        )
        sys.exit(EXIT_NO_CONFIG)
    if disclose_reason:
        from keepsail.core.clock import utc_now_iso
        from keepsail.core.events import Actor, Event
        from keepsail.core.identity import resolve_identity
        from keepsail.core.ulid import new_event_id
        from keepsail.core.writer import EventWriter

        # Informational event: emit with skip_validation and do NOT refresh derived
        # state (mirrors `_record_bypass` discipline — must not mutate the FSM).
        ev = Event(
            event_id=new_event_id(),
            type="gate_bypass_disclosed",
            change_id=slug,
            timestamp=utc_now_iso(),
            actor=Actor(type="human", identifier=resolve_identity(root, None)),
            framework="plain",
            payload={"reason": disclose_reason},
        )
        EventWriter(events_path(root)).emit(ev, skip_validation=True)
    try:
        out = write_attestation(events_path(root), root / ATTESTATIONS_DIRNAME, slug,
                                format_version=output_format)
    except ValueError as e:
        click.echo(
            format_error(
                subcommand="attest write",
                message=str(e),
                hint=(
                    "Run the lifecycle for this change first - events.jsonl must "
                    "contain its events before an attestation can be written."
                ),
            ),
            err=True,
        )
        sys.exit(EXIT_GENERIC)
    rel = out.relative_to(root).as_posix()
    if ctx.obj.get("json"):
        click.echo(
            json_envelope(
                command="attest write",
                status="pass",
                exit_code=EXIT_OK,
                data={"change": slug, "attestation_path": rel},
            )
        )
    elif not ctx.obj.get("quiet"):
        click.echo(f"keepsail: wrote attestation {rel}")
    sys.exit(EXIT_OK)


def _git_name_status(base: str, head: str, cwd: Path) -> str:
    """Run `git diff --name-status base...head` in *cwd*.

    Raises ``_GitError`` on a non-zero git exit (the CLI translates that into a
    FAIL-CLOSED exit 4 — an unreachable merge-base must never become a pass).
    """
    # @knowledge:d-policy-replay-offline-v3
    proc = subprocess.run(
        ["git", "diff", "--name-status", "-z", "--find-renames", f"{base}...{head}"],
        cwd=str(cwd),
        capture_output=True,
    )
    if proc.returncode != 0:
        raise _GitError(proc.stderr.decode("utf-8", errors="replace").strip()
                        or f"git diff failed (exit {proc.returncode})")
    try:
        output = proc.stdout.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise _GitError("git diff contains a non-UTF-8 path") from exc
    if output and not output.endswith("\0"):
        raise _GitError("git diff output is incomplete")
    return output


@attest_group.command("verify")
@click.option("--base", required=True, help="Base ref/SHA (e.g. PR base.sha).")
@click.option("--head", required=True, help="Head ref/SHA (e.g. PR head.sha).")
@click.option("--repository-id", help="Trusted host repository identity for v3 evidence.")
@click.option("--target-ref", help="Trusted host's full target branch ref for v3 evidence.")
@click.pass_context
def attest_verify(ctx: click.Context, base: str, head: str, repository_id: str | None,
                  target_ref: str | None) -> None:
    """Fail if any changed file lacks a complete, ordered, scope-covering attestation."""
    try:
        root = find_harness_root(Path(ctx.obj.get("workspace") or "."))
    except HarnessNotInitialized as e:
        click.echo(
            format_error(subcommand="attest verify", message=e.message, hint=e.hint),
            err=True,
        )
        sys.exit(EXIT_NO_CONFIG)
    try:
        raw = _git_name_status(base, head, root)
        entries = parse_name_status(raw)
    except (_GitError, ValueError) as e:
        click.echo(
            format_error(
                subcommand="attest verify",
                message=f"git diff failed: {e}",
                hint="Ensure a full checkout (fetch-depth: 0) with a reachable merge-base.",
            ),
            err=True,
        )
        sys.exit(EXIT_EXTERNAL_TOOL)  # FAIL-CLOSED — never a vacuous pass

    verdict = verify_attestations(root, entries, base=base, head=head,
                                  repository_id=repository_id, target_ref=target_ref)
    # HG-12 cut 1: disclose review independence for each validated (newly-ADDED,
    # scope-covering) attestation. Disclosure only — never changes pass/fail.
    disclosures = {
        slug: (verdict.independence[slug] if slug in verdict.independence else
               independence_for_attestation(root / verdict.attestation_paths[slug]))
        for slug in verdict.attestations
    }
    # One item per (attestation, role). `role` is carried explicitly rather than left
    # implicit in position: the list used to be code-review-only, so a reader who
    # remembers that shape must be able to see which role a row speaks for.
    independence = [
        {"slug": slug, "role": role, **disclosures[slug][role]}
        for slug in verdict.attestations
        for role in ("code_review", "plan_review")
    ]
    # Kept OFF the independence item on purpose (GitHub #96), and the reason is now the
    # SECOND half of what this comment used to say. The first half — "independence is
    # scoped to code review" — stopped being true when plan review joined the disclosure,
    # and an implementer finding that premise gone is exactly who would fold this back on.
    # The surviving reason stands alone: `derive_independence` counts every
    # `review_budget_exceeded` WHATEVER ROLE raised it, so the figure is per-change and
    # belongs to no single role's row; attaching it to one would re-open the
    # misattribution #96 closed, and now that there are two rows it would also print
    # twice. One entry per holding attestation, never a sum across slugs: `attest verify`
    # covers a whole base..head range, and summing would present two changes held three
    # times each as one change held six times.
    holds_by_slug: dict[str, int] = {
        slug: held
        for slug in verdict.attestations
        if (held := int(disclosures[slug].get("review_budget_rounds_held") or 0))
    }
    # Built straight from the dict: it is already keyed in `verdict.attestations` order
    # and already holds exactly the holding slugs, so re-filtering that list would be
    # two loops where only one carries meaning.
    budget_holds = [{"slug": slug, "rounds_held": rounds} for slug, rounds in holds_by_slug.items()]
    data: dict[str, Any] = {
        "subjects": verdict.subjects,
        "covered": verdict.covered,
        "attestations": verdict.attestations,
        "blockers": verdict.blockers,
        "independence": independence,
        "budget_holds": budget_holds,
        "trusted_base": base,
        "head": head,
        "repository_id": repository_id,
        "target_ref": target_ref,
        "policy_basis": verdict.policy_basis,
        "delivery_decisions": verdict.delivery_decisions,
    }
    if ctx.obj.get("json"):
        click.echo(
            json_envelope(
                command="attest verify",
                status="pass" if verdict.ok else "fail",
                exit_code=EXIT_OK if verdict.ok else EXIT_VALIDATION,
                data=data,
                errors=[{"code": "validation", "message": b} for b in verdict.blockers],
            )
        )
    else:
        # Human path only — disclosure lines must NEVER print before the `--json`
        # branch or they would corrupt the single-line JSON envelope.
        if not ctx.obj.get("quiet"):
            for slug, decision in verdict.delivery_decisions.items():
                checks = ", ".join(f"{item['source']}/{item['id']}"
                                   for item in decision["required_checks"]) or "none"
                click.echo(f"delivery policy [{slug}]: base={decision['trusted_base']} "
                           f"policy={decision['policy_digest']}")
                click.echo(f"  code review required: {decision['code_review_required']} "
                           f"({decision['reason']}); required checks: {checks} "
                           f"({decision['builtin_checks_version']})")
                click.echo(f"  required project checks: {decision['required_project_checks']}")
            # Iterates slugs rather than the flattened `independence` list, which now
            # carries two rows per attestation: driving the hold line off that list
            # would print it once per role.
            for slug in verdict.attestations:
                for role in _INDEPENDENCE_LABELS:
                    click.echo(_independence_line(role, disclosures[slug][role]))
                # In the SAME per-slug loop as the lines above, so a range covering two
                # attestations attributes each hold by adjacency the way every other
                # disclosure line here already does. A separate loop printed two
                # byte-identical lines the reader could not attribute to a change.
                #
                # `report`'s wording verbatim (cli/report.py:127) — one number, one
                # phrasing. Emitted only when non-zero; a "held 0 round(s)" line on
                # every clean change would be noise.
                if rounds_held := holds_by_slug.get(slug):
                    click.echo(
                        f"round budget: held {rounds_held} automatic round(s) "
                        "for a human funding decision (distinct rounds, not retries)"
                    )
            for slug in verdict.attestations:
                gb = (verdict.gate_bypasses[slug] if slug in verdict.gate_bypasses else
                      gate_bypass_for_attestation(root / verdict.attestation_paths[slug]))
                if gb["bypassed"]:
                    click.echo(
                        f"gate bypass: {gb['bypassed']} bypass(es), "
                        f"{gb['disclosed']} disclosure(s) - "
                        + "; ".join(r for r in gb["reasons"] if r)
                    )
        if verdict.ok:
            if not ctx.obj.get("quiet"):
                click.echo(f"attest verify: PASS ({len(verdict.subjects)} file(s) covered)")
        else:
            click.echo(
                format_error(
                    subcommand="attest verify",
                    message=f"{len(verdict.blockers)} blocker(s):\n  - "
                    + "\n  - ".join(verdict.blockers),
                    hint="Each changed file must be in a complete lifecycle attestation's scope.",
                ),
                err=True,
            )
    sys.exit(EXIT_OK if verdict.ok else EXIT_VALIDATION)
