"""`keepsail attest` — Layer-2 CI merge gate (HG-DF item C).

`attest write <slug>` writes a completed change's delivery record
(`.harness/attestations/v4/<slug>.jsonl`, `attestation/v4`); `attest verify
--base --head` is the CI gate that fails when any changed file lacks a newly
added record of a complete delivery meeting the trusted base's obligations.
The `git` boundary lives here (patchable in tests), mirroring how `cli/pr.py`
keeps the `gh` boundary at the CLI import site.

Exit codes:
- `attest write`: 0 ok / 1 the delivery cannot be recorded (named) / 3 no `.harness/`.
- `attest verify`: 0 pass / 2 blocker(s) (EXIT_VALIDATION) / 3 no `.harness/` /
  4 git failure (EXIT_EXTERNAL_TOOL, FAIL-CLOSED — never a vacuous pass).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any, NoReturn

import click

from keepsail.cli.errors import events_command, format_error, keepsail_command
from keepsail.cli.output import json_envelope
from keepsail.core.clock import utc_now_iso
from keepsail.core.events import Actor, Event, EventSchemaError, serialize_event
from keepsail.core.identity import resolve_identity
from keepsail.core.paths import (
    HarnessNotInitialized,
    find_harness_root,
)
from keepsail.core.scope_match import GitScopeError
from keepsail.core.ulid import new_event_id
from keepsail.engineering.attestation import (
    build_attestation,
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
from keepsail.store import changes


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


def _disclosure(root: Path, slug: str, reason: str) -> Event:
    """The event that discloses a gate bypass (it changes no lifecycle state)."""
    return Event(
        event_id=new_event_id(),
        type="gate_bypass_disclosed",
        change_id=slug,
        timestamp=utc_now_iso(),
        actor=Actor(type="human", identifier=resolve_identity(root, None)),
        framework="plain",
        payload={"reason": reason},
    )


def _refuse(slug: str, message: str, hint: str | None = None) -> NoReturn:
    """End `attest write` with one error; by default the delivery is what is missing."""
    click.echo(format_error(subcommand="attest write", message=message, hint=hint or (
        "Complete the lifecycle first (plan approval, done, code review or the "
        "no-review decision, and passing check conclusions for the frozen code): "
        f"see `keepsail status {slug}`.")), err=True)
    sys.exit(EXIT_GENERIC)


@attest_group.command("write")
@click.argument("slug")
@click.option(
    "--disclose-gate-bypass",
    "disclose_reason",
    default=None,
    help="Disclose+justify that the gate was bypassed during this change "
    "(clears the merge-gate blocker). Recorded only when the delivery record can be written.",
)
@click.pass_context
def attest_write(ctx: click.Context, slug: str, disclose_reason: str | None) -> None:
    """Write the delivery record .harness/attestations/v4/<slug>.jsonl (attestation/v4)."""
    try:
        root = find_harness_root(Path(ctx.obj.get("workspace") or "."))
    except HarnessNotInitialized as e:
        click.echo(
            format_error(subcommand="attest write", message=e.message, hint=e.hint),
            err=True,
        )
        sys.exit(EXIT_NO_CONFIG)
    try:
        log = changes.read(root, slug)
        if disclose_reason:
            _ = log.lines  # a log that is not text cannot be written to
    except (ValueError, OSError) as e:
        if disclose_reason and isinstance(e, (changes.LogUnreadable, EventSchemaError)):
            raise  # reported like for every command that writes events
        _refuse(slug, str(e))
    after, event = log, None
    if disclose_reason:
        # The record is made with the disclosure in it before the disclosure is written, so a
        # delivery that cannot be recorded leaves no disclosure behind. A log that is absent or
        # cut off is taken as it is: the record or the writer refuses it.
        event = _disclosure(root, slug, disclose_reason)
        if log.content.endswith(b"\n"):
            after = log.appended((serialize_event(event) + "\n").encode("utf-8"))
    try:
        record = build_attestation(root, slug, log=after)
    except (ValueError, GitScopeError, OSError) as e:
        _refuse(slug, str(e))
    if event is not None:
        try:
            changes.emit(root, event, based_on=log)
        except changes.LogChanged as e:
            _refuse(slug, str(e), "Run the command again.")
        except changes.EmitPreconditionError as e:
            _refuse(slug, str(e), f"Look at `{events_command(slug)}`: this log does not take "
                                  "the disclosure.")
    try:
        out = write_attestation(root, slug, record)
    except (ValueError, OSError) as e:
        if event is None:
            _refuse(slug, str(e))
        _refuse(slug, f"the disclosure is recorded, but the delivery record is not written: {e}",
                f"Remove the cause, then run `{keepsail_command('attest', 'write', slug)}` "
                "without the disclosure.")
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
@click.option("--repository-id", help="Trusted host repository identity, reported as given.")
@click.option("--target-ref", help="Trusted host's full target branch ref, reported as given.")
@click.pass_context
def attest_verify(ctx: click.Context, base: str, head: str, repository_id: str | None,
                  target_ref: str | None) -> None:
    """Fail if any changed file lacks a verified attestation/v4 delivery record."""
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
    # covering) attestation. Disclosure only — never changes pass/fail.
    disclosures = {slug: verdict.independence[slug] for slug in verdict.attestations}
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
                           f"policy={decision['policy_version'] or 'none'} "
                           f"{decision['policy_digest'] or ''}".rstrip())
                click.echo(f"  code review required: {decision['code_review_required']} "
                           f"({decision['reason']}); required checks: {checks} "
                           f"({decision['builtin_checks_version']})")
                click.echo(f"  required project checks: {decision['required_project_checks']}")
                for workflow in decision["candidate_workflows"]:
                    click.echo(f"  ci checks ran under the candidate's {workflow} "
                               "(accepted by the owner's policy acceptance)")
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
                gb = verdict.gate_bypasses[slug]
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
                    hint="Each changed file must be covered by a verified attestation/v4 record.",
                ),
                err=True,
            )
    sys.exit(EXIT_OK if verdict.ok else EXIT_VALIDATION)
