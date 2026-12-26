"""`checks` command group: import CI conclusions of required checks (plan C2.4).

`keepsail checks import <change> [--commit <sha>]` reads the host's check runs
for one commit through `gh api` (network) and records a conclusion for every
CI-sourced required check of the trusted base.  The commit's product content
(its tree without attestation paths) must equal the current candidate's -- the
frozen code subject when one exists, otherwise HEAD.  Only GitHub is supported;
other hosts use local (`keepsail verify`) checks.

Every listed job must be present, completed and successful for the check to
pass; a failed, cancelled, skipped/neutral, queued/in-progress or absent job is
recorded with that status, never as a pass.  Of the check runs and workflow
runs the conclusion is derived from, only what verification reads is retained
with its digest (the repository's own content and identifiers GitHub assigned,
see `core.check_conclusions.retained_ci_runs`), so the merge gate can re-derive
and verify it offline while author, committer and actor data stay out.  Local conclusions already
recorded for the same content are carried into the new record.

Exit codes: 0 every CI check passed / 2 a check did not pass or a precondition
failed (no conclusion recorded) / 3 no `.harness/` / 4 `gh` failed.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import click

from keepsail.cli.errors import format_error
from keepsail.cli.output import json_envelope
from keepsail.core.canonical_record import ApprovalError
from keepsail.core.check_conclusions import (
    candidate_commit,
    ci_record,
    make_conclusions,
    product_tree,
    reusable_records,
    trusted_checks,
)
from keepsail.core.clock import utc_now_iso
from keepsail.core.emit_validation import EmitPreconditionError
from keepsail.core.events import Actor, Event
from keepsail.core.git_objects import optional_blob_id
from keepsail.core.identity import resolve_identity
from keepsail.core.paths import HarnessNotInitialized, find_harness_root
from keepsail.core.policy_obligations import required_rows
from keepsail.core.reducer import derive_state
from keepsail.core.review_verdict import read_change_events
from keepsail.core.scope_match import GitScopeError, resolve_commit
from keepsail.core.ulid import new_event_id
from keepsail.engineering import gh
from keepsail.exit_codes import EXIT_EXTERNAL_TOOL, EXIT_NO_CONFIG, EXIT_OK, EXIT_VALIDATION
from keepsail.store import changes


@click.group("checks")
def checks_group() -> None:
    """Import required-check conclusions concluded by the host CI."""


def _items(pages: list[Any], key: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for page in pages:
        values = page.get(key) if isinstance(page, dict) else None
        if not isinstance(values, list):
            raise gh.GhError(f"unexpected GitHub API response: no {key!r} list")
        items.extend(item for item in values if isinstance(item, dict))
    return items


def _repository(pages: list[Any]) -> str:
    """``owner/name`` of the repository object ``gh`` resolved in the workspace."""
    name = pages[0].get("full_name") if len(pages) == 1 and isinstance(pages[0], dict) else None
    if not isinstance(name, str) or name.count("/") != 1 or not all(name.split("/")):
        raise gh.GhError("unexpected GitHub API response: no repository full_name")
    return name


@checks_group.command("import")
@click.argument("change")
@click.option("--commit", "commit", default=None,
              help="Commit whose check runs to import (default: HEAD).")
@click.pass_context
def import_checks(ctx: click.Context, change: str, commit: str | None) -> None:
    """Record the host CI's conclusions of CHANGE's CI-sourced required checks."""
    command = "checks import"
    try:
        root = find_harness_root(Path(ctx.obj.get("workspace") or "."))
    except HarnessNotInitialized as exc:
        click.echo(format_error(subcommand=command, message=exc.message, hint=exc.hint), err=True)
        sys.exit(EXIT_NO_CONFIG)
    try:
        log = changes.read(root, change)
        state = derive_state(log).get(change)
        if state is None or not isinstance(state.effective_approval, dict):
            raise ApprovalError("checks import requires a Change with an effective plan approval")
        trusted = trusted_checks(root)
        checked = resolve_commit(root, commit or "HEAD")
        tree = product_tree(root, checked)
        if tree != product_tree(root, candidate_commit(root, state)):
            raise ApprovalError(
                f"commit {checked} has different product content than the current candidate "
                "of this Change (attestation paths excluded); import the candidate's commit")
        rows = {key: row for key, row in required_rows(trusted.contract).items() if "ci" in row}
        if not rows:
            raise ApprovalError("the trusted base lists no CI-sourced required checks")
    except (ApprovalError, GitScopeError, OSError, ValueError) as exc:
        click.echo(format_error(subcommand=command, message=str(exc)), err=True)
        sys.exit(EXIT_VALIDATION)
    try:
        # gh runs in the workspace root, never the process directory: the
        # repository is resolved once there, recorded with the evidence, and
        # named explicitly in every later call.
        repository = _repository(gh.api_pages("repos/{owner}/{repo}", cwd=root))
        check_runs = _items(gh.api_pages(
            f"repos/{repository}/commits/{checked}/check-runs?per_page=100", cwd=root),
            "check_runs")
        workflow_runs = _items(gh.api_pages(
            f"repos/{repository}/actions/runs?head_sha={checked}&per_page=100", cwd=root),
            "workflow_runs")
    except gh.GhError as exc:
        click.echo(format_error(subcommand=command, message=f"cannot read check runs: {exc}",
                                hint="Check `gh auth status` and that HEAD is pushed."),
                   err=True)
        sys.exit(EXIT_EXTERNAL_TOOL)
    try:
        records: list[dict[str, Any]] = []
        for (source, check_id), row in rows.items():
            names = set(row["ci"]["jobs"])
            runs = [run for run in check_runs if run.get("name") in names]
            suites = {run["check_suite"].get("id") for run in runs
                      if isinstance(run.get("check_suite"), dict)}
            records.append(ci_record(
                source=source, check_id=check_id, definition=row, checked_commit=checked,
                workflow_blob=optional_blob_id(root, checked, row["ci"]["workflow"]),
                check_runs=runs, repository=repository,
                workflow_runs=[run for run in workflow_runs
                               if run.get("check_suite_id") in suites]))
        events = read_change_events(log, change)
        definitions = {key: row["definition_digest"]
                       for key, row in required_rows(trusted.contract).items()}
        from keepsail.core.baseline_contract import builtin_check_contract

        definitions.update({(row["source"], row["id"]): row["definition_digest"]
                            for row in builtin_check_contract(trusted.builtin_version)["checks"]})
        for key, record in reusable_records(events, tree, origin="local").items():
            if definitions.get(key[:2]) == key[2]:
                records.append(record)
        conclusions = make_conclusions(
            checked_commit=checked, tree=tree, trusted_base=trusted.base,
            contract=trusted.contract, builtin_version=trusted.builtin_version, records=records)
        passed = all(record["status"] == "pass" for record in records if record["origin"] == "ci")
        event = Event(
            event_id=new_event_id(),
            type="verification_passed" if passed else "verification_failed",
            change_id=change, timestamp=utc_now_iso(),
            actor=Actor(type="human", identifier=resolve_identity(root, None)),
            framework=state.framework,
            payload={"check_conclusions": conclusions,
                     "ci_import": {"host": "github", "commit": checked}})
        after = changes.emit(root, event)
        changes.refresh(root, change, after=after)
    except (ApprovalError, EmitPreconditionError, GitScopeError, OSError, ValueError) as exc:
        click.echo(format_error(subcommand=command, message=str(exc)), err=True)
        sys.exit(EXIT_VALIDATION)
    ci_rows = [record for record in records if record["origin"] == "ci"]
    exit_code = EXIT_OK if passed else EXIT_VALIDATION
    if ctx.obj.get("json"):
        click.echo(json_envelope(
            command=command, status="pass" if passed else "fail", exit_code=exit_code,
            data={"change": change, "commit": checked, "event_id": event.event_id,
                  "checks": [{"source": r["source"], "id": r["id"], "status": r["status"],
                              "jobs": r["ci"]["jobs"]} for r in ci_rows]}))
    elif not ctx.obj.get("quiet"):
        for record in ci_rows:
            jobs = ", ".join(f"{job['name']}: {job['conclusion'] or job['status'] or 'absent'}"
                             for job in record["ci"]["jobs"])
            click.echo(f"  {record['source']}/{record['id']}: {record['status']} ({jobs})")
        click.echo(f"keepsail: recorded CI conclusions for {change} at {checked} "
                   f"({'all passed' if passed else 'not all passed'})")
    sys.exit(exit_code)
