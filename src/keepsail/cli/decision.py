"""`decision` subgroup — the tier-2 reconcile/betray verbs only.

Knowledge records are authored, recognized and checked with `keepsail knowledge`.
These two verbs stay until reconcile becomes a Change-trace statement (the
second Change of the Git-resident knowledge work); existing record texts name them.
"""
from __future__ import annotations

import sys
from pathlib import Path

import click

from keepsail.cli.errors import format_error
from keepsail.core.anchor_scanner import scan_sentinel_locations
from keepsail.core.clock import utc_now_iso
from keepsail.core.decision_check import (
    ANCHOR_KEYWORD,
    always_exclude,
    fingerprint_file,
)
from keepsail.core.decisions import (
    Decision,
    decision_tier,
    decisions_dir,
    parse_decision_file,
    write_decision,
)
from keepsail.core.identity import resolve_identity
from keepsail.core.paths import HarnessNotInitialized, find_harness_root
from keepsail.core.source_scope import load_source_scope
from keepsail.exit_codes import EXIT_NO_CONFIG, EXIT_OK, EXIT_VALIDATION


def _resolve(ctx: click.Context, sub: str) -> Path:
    try:
        return find_harness_root(Path(ctx.obj.get("workspace") or "."))
    except HarnessNotInitialized as e:
        click.echo(format_error(subcommand=sub, message=e.message, hint=e.hint), err=True)
        sys.exit(EXIT_NO_CONFIG)



@click.group("decision")
def decision_group() -> None:
    """Reconcile or betray a tier-2 knowledge record (see `keepsail knowledge` for the rest)."""


def _load_one(root: Path, sub: str, decision_id: str) -> Decision:
    path = decisions_dir(root) / f"{decision_id}.md"
    if not path.is_file():
        click.echo(
            format_error(subcommand=sub, message=f"no decision {decision_id!r}",
                         hint="Run `knowledge list` to see ids."),
            err=True,
        )
        sys.exit(EXIT_VALIDATION)
    try:
        return parse_decision_file(path)
    except ValueError as e:
        click.echo(
            format_error(subcommand=sub, message=f"{decision_id!r} is malformed: {e}",
                         hint="Fix the record file (frontmatter or check/counterexample block)."),
            err=True,
        )
        sys.exit(EXIT_VALIDATION)


@decision_group.command("reconcile")
@click.argument("decision_id")
@click.option("--justification", default="", help="Why the code still satisfies the criterion.")
@click.option("--kind", type=click.Choice(["self", "independent"]), default="self",
              help="Disclosure: self-review (same actor as the change) or independent reviewer.")
@click.pass_context
def reconcile_cmd(ctx: click.Context, decision_id: str, justification: str, kind: str) -> None:
    """Record a tier-2 re-review verdict (code still satisfies D); re-stamp the baseline."""
    root = _resolve(ctx, "decision reconcile")
    d = _load_one(root, "decision reconcile", decision_id)
    if d.status != "ratified" or decision_tier(d) != 2:
        click.echo(format_error(subcommand="decision reconcile",
                   message=f"{decision_id!r} is not a ratified tier-2 (reviewable) decision",
                   hint="reconcile applies only to a ratified decision with a ```review block."),
                   err=True)
        sys.exit(EXIT_VALIDATION)
    include, exclude = load_source_scope(root)
    locs = scan_sentinel_locations(root, file_globs=include, keyword=ANCHOR_KEYWORD,
                                   exclude_globs=exclude + always_exclude(root)
                                   ).get(decision_id, [])
    anchored = sorted({f for f, _ln in locs})
    if not anchored:
        click.echo(format_error(subcommand="decision reconcile",
                   message=f"{decision_id!r} has no code anchors to reconcile",
                   hint=f"Anchor the code with `# @knowledge:{decision_id}` first."), err=True)
        sys.exit(EXIT_VALIDATION)
    d.reconciled_anchors = {f: fingerprint_file(root, f) for f in anchored}
    d.last_reconciled_by = resolve_identity(root)
    d.last_reconciled_at = utc_now_iso()
    d.last_reconcile_kind = kind
    d.last_reconcile_justification = justification or None
    d.last_betrayed_by = d.last_betrayed_at = d.last_betray_justification = None
    write_decision(d)
    click.echo(f"reconciled {decision_id} ({len(anchored)} file(s), kind={kind}, "
               f"by {d.last_reconciled_by})")
    sys.exit(EXIT_OK)


@decision_group.command("betray")
@click.argument("decision_id")
@click.option("--justification", required=True,
              help="Why the changed code no longer satisfies the criterion.")
@click.pass_context
def betray_cmd(ctx: click.Context, decision_id: str, justification: str) -> None:
    """Record that the anchored code no longer satisfies D. Does NOT advance the
    baseline (D stays suspect); resolution is human-only (re-ratify or fix the code)."""
    root = _resolve(ctx, "decision betray")
    d = _load_one(root, "decision betray", decision_id)
    if d.status != "ratified" or decision_tier(d) != 2:
        click.echo(format_error(subcommand="decision betray",
                   message=f"{decision_id!r} is not a ratified tier-2 (reviewable) decision",
                   hint="betray applies only to a ratified decision with a ```review block."),
                   err=True)
        sys.exit(EXIT_VALIDATION)
    # Deliberate asymmetry with `reconcile`: betray does NOT require code anchors.
    # You may record a betrayal on an anchor-less tier-2 (it's dangling-down, never
    # suspect, so the stamp is inert until code anchors + a reconcile clears it) —
    # declaring "this no longer holds" should not be blocked on the code being present.
    d.last_betrayed_by = resolve_identity(root)
    d.last_betrayed_at = utc_now_iso()
    d.last_betray_justification = justification
    write_decision(d)
    click.echo(f"betrayed {decision_id} (by {d.last_betrayed_by}) — stays suspect until a "
               f"person recognizes an updated record (knowledge recognize) or the code is fixed + "
               f"reconciled")
    sys.exit(EXIT_OK)
