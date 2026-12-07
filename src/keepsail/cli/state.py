"""`state` subgroup — inspect / rebuild the derived state.yaml.

Per cli-command-surface §3.6:
- `state rebuild` — re-runs the reducer (Task 1.6) and rewrites state.yaml
  (Task 1.7) atomically. `--dry-run` prints derived state to stdout without
  touching disk; `--verify` is a forward-compat no-op in v0.1 (the wiring of
  rebuild-then-verify-in-one-shot is deferred — operators chain the commands).
- `state verify` — invariant checker. Replays events.jsonl through the
  reducer + transition table and reports any of:
    1. Malformed JSON / missing required fields
    2. Illegal transitions per compute_target_state
    3. Reducer non-idempotency (derive_state(events) != derive_state(events))
    4. event_counts contaminated with unknown event types
  Exit 0 = clean; exit 2 (EXIT_VALIDATION) = at least one invariant violated.
  Details go to stderr; stdout stays clean for the JSON envelope path.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import click

from keepsail.cli.errors import format_error
from keepsail.cli.output import json_envelope
from keepsail.core.events import (
    KNOWN_EVENT_TYPES,
    EventSchemaError,
    effective_event_lines,
    parse_event_line,
)
from keepsail.core.paths import (
    HarnessNotInitialized,
    change_log_paths,
    find_harness_root,
)
from keepsail.core.post_emit import refresh_state_after_emit
from keepsail.core.reducer import derive_state
from keepsail.core.transitions import INVALID, compute_target_state
from keepsail.exit_codes import EXIT_NO_CONFIG, EXIT_OK, EXIT_VALIDATION


@click.group("state")
def state_group() -> None:
    """Inspect / rebuild the derived state.yaml."""


@state_group.command("rebuild")
@click.option("--dry-run", is_flag=True, help="Print derived state to stdout instead of writing.")
@click.option(
    "--verify",
    "verify_flag",
    is_flag=True,
    help="(v0.1: no-op placeholder; chain `state verify` separately for now.)",
)
@click.pass_context
def state_rebuild(ctx: click.Context, dry_run: bool, verify_flag: bool) -> None:
    """Re-derive state.yaml from events.jsonl."""
    # `verify_flag` is intentionally unread in v0.1 — kept for forward-compat
    # so operators can pre-write `state rebuild --verify` muscle-memory.
    # v0.2 will wire it through to invoke state_verify after the write.
    _ = verify_flag
    try:
        root = find_harness_root(Path(ctx.obj.get("workspace") or "."))
    except HarnessNotInitialized as e:
        click.echo(
            format_error(subcommand="state rebuild", message=e.message, hint=e.hint),
            err=True,
        )
        sys.exit(EXIT_NO_CONFIG)
    if dry_run:
        for log in change_log_paths(root):
            for cid, cs in derive_state(log).items():
                click.echo(f"{cid}\t{cs.current_state}\t{cs.last_event_type}")
        sys.exit(EXIT_OK)
    refresh_state_after_emit(root, full=True)
    derived = change_log_paths(root)
    if ctx.obj.get("json"):
        click.echo(
            json_envelope(
                command="state rebuild",
                status="pass",
                exit_code=EXIT_OK,
                data={"changes": len(derived)},
            )
        )
    sys.exit(EXIT_OK)


@state_group.command("verify")
@click.pass_context
def state_verify(ctx: click.Context) -> None:
    """Validate events.jsonl invariants and reducer determinism.

    Walks events.jsonl and checks:
      1. Every non-blank line parses + has required fields
      2. Every transition is legal per compute_target_state
      3. derive_state is idempotent (run twice → equal output)
      4. event_counts contains only KNOWN_EVENT_TYPES

    Exit 0 = clean; exit 2 = invariant violation (stderr details).
    """
    try:
        root = find_harness_root(Path(ctx.obj.get("workspace") or "."))
    except HarnessNotInitialized as e:
        click.echo(
            format_error(subcommand="state verify", message=e.message, hint=e.hint),
            err=True,
        )
        sys.exit(EXIT_NO_CONFIG)
    logs = change_log_paths(root)
    violations: list[str] = []
    parsed_events = []
    for f in logs:
        for ln, line in enumerate(effective_event_lines(
                f.read_bytes().decode("utf-8").splitlines(keepends=True)), start=1):
            if not line.strip():
                continue
            try:
                parsed_events.append(parse_event_line(line))
            except EventSchemaError as e:
                violations.append(f"{f.parent.name} line {ln}: malformed event ({e})")

    # Check transition legality by replaying through the table directly
    # (independent of the reducer's tolerance — verify is strict).
    states_per_change: dict[str, str | None] = {}
    for ev in parsed_events:
        prev = states_per_change.get(ev.change_id)
        new = compute_target_state(prev, ev.type)
        if new == INVALID:
            violations.append(
                f"event {ev.event_id}: illegal transition {prev} --[{ev.type}]--> ?"
            )
        else:
            states_per_change[ev.change_id] = new

    # Reducer idempotency check (invariant 1 of §3.8.5).
    s1: dict[str, Any] = {}
    s2: dict[str, Any] = {}
    for f in logs:
        s1.update(derive_state(f))
        s2.update(derive_state(f))
    if s1 != s2:
        violations.append(
            "reducer not idempotent (derive_state(events) != derive_state(events))"
        )

    # Invariant 5: event_counts must only contain KNOWN_EVENT_TYPES.
    for cid, cs in s1.items():
        unknown_in_counts = set(cs.event_counts) - KNOWN_EVENT_TYPES
        if unknown_in_counts:
            violations.append(
                f"change {cid}: event_counts has unknown types {sorted(unknown_in_counts)}"
            )

    if violations:
        for v in violations:
            click.echo(
                format_error(subcommand="state verify", message=v),
                err=True,
            )
        sys.exit(EXIT_VALIDATION)

    if ctx.obj.get("json"):
        click.echo(
            json_envelope(
                command="state verify",
                status="pass",
                exit_code=EXIT_OK,
                data={"events_checked": len(parsed_events), "changes": len(s1)},
            )
        )
    else:
        click.echo(f"state verify: clean ({len(parsed_events)} events, {len(s1)} changes)")
    sys.exit(EXIT_OK)


@state_group.command("switch")
@click.option("--abandon-open", is_flag=True,
              help="Owner only: leave the former log's unfinished Changes behind (recorded).")
@click.pass_context
def state_switch(ctx: click.Context, abandon_open: bool) -> None:
    """Switch this workspace to per-Change logs (plan C1.4).

    Without --abandon-open this only reports whether the switch can happen. With
    it, the owner confirms interactively that the former log's unfinished Changes
    are left behind; the confirmation and the list are kept in the switch record.
    """
    from keepsail.core.log_switch import (
        LogSwitchError,
        ensure_switched,
        open_legacy_changes,
        switch_abandoning,
        switch_record_path,
    )

    try:
        root = find_harness_root(Path(ctx.obj.get("workspace") or "."))
    except HarnessNotInitialized as e:
        click.echo(format_error(subcommand="state switch", message=e.message, hint=e.hint),
                   err=True)
        sys.exit(EXIT_NO_CONFIG)
    if not abandon_open:
        try:
            ensure_switched(root)
        except LogSwitchError as exc:
            click.echo(format_error(subcommand="state switch", message=exc.message,
                                    hint=exc.hint), err=True)
            sys.exit(EXIT_VALIDATION)
        click.echo("state switch: per-Change logs in use")
        sys.exit(EXIT_OK)
    if switch_record_path(root).is_file():
        # After the switch the former log is never read again.
        click.echo("state switch: per-Change logs already in use")
        sys.exit(EXIT_OK)
    try:
        _, open_changes = open_legacy_changes(root)
    except LogSwitchError as exc:
        click.echo(format_error(subcommand="state switch", message=exc.message,
                                hint=exc.hint), err=True)
        sys.exit(EXIT_VALIDATION)
    if open_changes:
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            click.echo(format_error(subcommand="state switch",
                                    message="abandoning Changes needs the owner at a terminal"),
                       err=True)
            sys.exit(EXIT_VALIDATION)
        click.echo("Unfinished Changes in .harness/events.jsonl: " + ", ".join(open_changes))
        phrase = f"abandon {len(open_changes)}"
        typed = click.prompt(f"Type '{phrase}' to leave them behind", default="",
                             show_default=False)
        if typed.strip() != phrase:
            click.echo(format_error(subcommand="state switch", message="not confirmed"),
                       err=True)
            sys.exit(EXIT_VALIDATION)
        confirmation = f"interactive '{phrase}'"
    else:
        confirmation = ""
    try:
        record = switch_abandoning(root, confirmed=open_changes, confirmation=confirmation)
    except LogSwitchError as exc:
        click.echo(format_error(subcommand="state switch", message=exc.message,
                                hint=exc.hint), err=True)
        sys.exit(EXIT_VALIDATION)
    click.echo(f"state switch: per-Change logs in use; abandoned {record['abandoned']}")
    sys.exit(EXIT_OK)
