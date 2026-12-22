"""`change` subgroup — declare / abandon / list / resume lifecycle changes.

Per cli-command-surface §3.2:
- `change start <slug>` — emits `intent_declared` (the very first event in any
  change's history). Like every emit it refreshes that Change's derived caches,
  so the next reader need not fold the log again.
- `change abandon <slug>` — emits `intent_abandoned`. Same post-emit refresh.
- `change list` — replays events.jsonl through the reducer (no disk write) and
  prints per-change current_state. Supports `--state`, `--active`, `--archived`,
  `--abandoned` filters (mutually compatible — the `--active` shortcut excludes
  terminal states; the others positively select a state).
- `change resume <slug>` — emits an agent-ready Markdown context dump (current
  state + recent ~20 events + scope + pending sensors) consumed by Ralph Loop /
  adapter `inject_context` (adapter-architecture §3.5). v0.1 `pending_sensors`
  is always `[]` because no sensors are registered yet (Phase 3/5/8/11 wire
  them); this is the documented v0.1 contract, not a bug.

Helper functions for `resume` (`_tail_events_for_change`, `_event_to_dict`,
`_render_resume_markdown`) live inline in this module — they total <60 lines
and only one command consumes them. Per Phase 2 convention they get factored
into a dedicated `cli/resume_renderer.py` only if they grow past ~80 lines.
"""
from __future__ import annotations

import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

import click

from keepsail.cli.errors import format_error
from keepsail.cli.output import json_envelope
from keepsail.core.clock import utc_now_iso
from keepsail.core.emit_validation import EmitPreconditionError
from keepsail.core.events import (
    Actor,
    Event,
    EventSchemaError,
    parse_event_line,
)
from keepsail.core.identity import resolve_identity
from keepsail.core.merged_change import MergeFinding, find_merge, merge_details, merge_notice
from keepsail.core.paths import (
    HarnessNotInitialized,
    find_harness_root,
)
from keepsail.core.reducer import derive_state
from keepsail.core.slug import SlugError, validate_slug
from keepsail.core.state import STATES, ChangeState
from keepsail.core.ulid import new_event_id
from keepsail.exit_codes import EXIT_NO_CONFIG, EXIT_OK, EXIT_VALIDATION
from keepsail.store import changes
from keepsail.store.changes import ChangeLog, LogSwitchError, LogUnreadable, NotEstablished

# v0.1 default recent-event window for `change resume`. The number 20 mirrors
# adapter-architecture §3.5 `read_recent_events(change_id, limit=20)` so the
# Markdown dump and the (future) AgentAdapter.inject_context payload show the
# same tail length and the agent's context window is predictable.
_RESUME_RECENT_EVENT_LIMIT = 20

@click.group("change")
def change_group() -> None:
    """Declare / abandon / list lifecycle changes."""


@change_group.command("recover-completion")
@click.argument("slug")
@click.pass_context
def recover_completion(ctx: click.Context, slug: str) -> None:
    """Resume an interrupted no-review completion without rewriting history."""
    try:
        validate_slug(slug)
        root = find_harness_root(Path(ctx.obj.get("workspace") or "."))
        after = changes.recover_completion(root, slug)
        recovered = after is not None
        if after is not None:
            changes.refresh(root, slug, after=after)
        data = {"change_id": slug, "recovered": recovered}
        if ctx.obj.get("json"):
            click.echo(json_envelope(command="change recover-completion", status="pass",
                                     exit_code=EXIT_OK, data=data))
        elif not ctx.obj.get("quiet"):
            click.echo(f"completion recovery {'finished' if recovered else 'not needed'}: {slug}")
    except (ValueError, OSError, HarnessNotInitialized) as exc:
        click.echo(format_error(subcommand="change recover-completion", message=str(exc)), err=True)
        raise SystemExit(EXIT_VALIDATION) from exc


@change_group.command("start")
@click.argument("slug")
@click.option("--description", default="", help="Human-readable change description.")
@click.option(
    "--framework",
    type=click.Choice(["openspec", "spec-kit", "superpowers", "plain"]),
    default="plain",
    help="Record the framework used by this change on the intent event.",
)
@click.option(
    "--as",
    "as_identity",
    default=None,
    help="Author identity recorded on the event "
    "(default: env KEEPSAIL_ACTOR, else `git config user.email`, else `cli`).",
)
@click.pass_context
def start(
    ctx: click.Context, slug: str, description: str, framework: str,
    as_identity: str | None,
) -> None:
    """Declare a new change by emitting `intent_declared`."""
    # Slug validation runs BEFORE find_harness_root so users get a fast,
    # location-independent error on a bad slug regardless of cwd.
    try:
        validate_slug(slug)
    except SlugError as e:
        click.echo(
            format_error(
                subcommand="change start",
                message=str(e),
                hint="See cli-command-surface §2.3 for slug rules.",
            ),
            err=True,
        )
        sys.exit(EXIT_VALIDATION)
    try:
        root = find_harness_root(Path(ctx.obj.get("workspace") or "."))
    except HarnessNotInitialized as e:
        click.echo(
            format_error(subcommand="change start", message=e.message, hint=e.hint),
            err=True,
        )
        sys.exit(EXIT_NO_CONFIG)
    ev = Event(
        event_id=new_event_id(),
        type="intent_declared",
        change_id=slug,
        timestamp=utc_now_iso(),
        actor=Actor(type="human", identifier=resolve_identity(root, as_identity)),
        framework=framework,  # type: ignore[arg-type]  # click.Choice restricts to Framework
        payload={"description": description or slug},
    )
    try:
        after = changes.emit(root, ev)
    except EmitPreconditionError as e:
        click.echo(
            format_error(subcommand="change start", message=str(e)),
            err=True,
        )
        sys.exit(EXIT_VALIDATION)
    # B-3 wiring (Task 1.9): keep the derived caches current after every emit so
    # downstream gate decisions don't read a lagged cache.
    changes.refresh(root, slug, after=after)
    click.echo(f"started change {slug}")
    sys.exit(EXIT_OK)


@change_group.command("abandon")
@click.argument("slug")
@click.option("--reason", default="", help="Optional human-readable abandonment reason.")
@click.pass_context
def abandon(ctx: click.Context, slug: str, reason: str) -> None:
    """Abandon an existing change by emitting `intent_abandoned`."""
    # Symmetric with `change start`: validate slug BEFORE find_harness_root so
    # users get a fast, actionable error on a bad slug regardless of cwd, and
    # don't fall through to the (confusing) lifecycle-state-rule error.
    try:
        validate_slug(slug)
    except SlugError as e:
        click.echo(
            format_error(
                subcommand="change abandon",
                message=str(e),
                hint="See cli-command-surface §2.3 for slug rules.",
            ),
            err=True,
        )
        sys.exit(EXIT_VALIDATION)
    try:
        root = find_harness_root(Path(ctx.obj.get("workspace") or "."))
    except HarnessNotInitialized as e:
        click.echo(
            format_error(subcommand="change abandon", message=e.message, hint=e.hint),
            err=True,
        )
        sys.exit(EXIT_NO_CONFIG)
    ev = Event(
        event_id=new_event_id(),
        type="intent_abandoned",
        change_id=slug,
        timestamp=utc_now_iso(),
        actor=Actor(type="human", identifier="cli"),
        framework="plain",
        payload={"reason": reason},
    )
    try:
        after = changes.emit(root, ev)
    except EmitPreconditionError as e:
        click.echo(
            format_error(subcommand="change abandon", message=str(e)),
            err=True,
        )
        sys.exit(EXIT_VALIDATION)
    # B-3 wiring (Task 1.9): same rationale as `change start`.
    changes.refresh(root, slug, after=after)
    click.echo(f"abandoned {slug}")
    sys.exit(EXIT_OK)


@change_group.command("list")
@click.option(
    "--state",
    "state_filter",
    type=click.Choice(STATES),
    help="Show only changes in this state (one of the 10 lifecycle states, uppercase).",
)
@click.option("--active", is_flag=True, help="Exclude ARCHIVED + ABANDONED.")
@click.option("--archived", is_flag=True, help="Show only ARCHIVED.")
@click.option("--abandoned", is_flag=True, help="Show only ABANDONED.")
@click.pass_context
def list_cmd(
    ctx: click.Context,
    state_filter: str | None,
    active: bool,
    archived: bool,
    abandoned: bool,
) -> None:
    """List changes derived from events.jsonl with optional filtering."""
    # `--active`, `--archived`, `--abandoned` partition the state space into
    # disjoint slices; combining them never makes sense. Reject at parse time
    # so users get an actionable error instead of an always-empty result.
    if sum((active, archived, abandoned)) > 1:
        click.echo(
            format_error(
                subcommand="change list",
                message="--active, --archived, --abandoned are mutually exclusive",
                hint=(
                    "Use `--active` to exclude terminal states, "
                    "`--archived` for ARCHIVED only, or "
                    "`--abandoned` for ABANDONED only."
                ),
            ),
            err=True,
        )
        sys.exit(EXIT_VALIDATION)
    try:
        root = find_harness_root(Path(ctx.obj.get("workspace") or "."))
    except HarnessNotInitialized as e:
        click.echo(
            format_error(subcommand="change list", message=e.message, hint=e.hint),
            err=True,
        )
        sys.exit(EXIT_NO_CONFIG)
    derived = changes.load_change_index(root)
    rows = []
    for _cid, cs in derived.items():
        if state_filter and cs.current_state != state_filter:
            continue
        if active and cs.current_state in ("ARCHIVED", "ABANDONED"):
            continue
        if archived and cs.current_state != "ARCHIVED":
            continue
        if abandoned and cs.current_state != "ABANDONED":
            continue
        rows.append(asdict(cs))
    if ctx.obj.get("json"):
        click.echo(
            json_envelope(
                command="change list",
                status="pass",
                exit_code=EXIT_OK,
                data={"changes": rows},
            )
        )
    else:
        for r in rows:
            click.echo(f"{r['change_id']}\t{r['current_state']}\t{r['last_event_at']}")
    sys.exit(EXIT_OK)


def _tail_events_for_change(log: ChangeLog, slug: str, limit: int) -> list[Event]:
    """Return up to `limit` most-recent events for `slug`, chronological order.

    "Chronological" here = events.jsonl append order (per lifecycle §3.8.3 the
    append order IS causal order; timestamps are audit-only). So "oldest first"
    is whatever was appended first.

    Tolerance: skips malformed lines (same policy as the reducer per §3.8.1
    layered-validation). A resume dump that omits a malformed line is preferable
    to crashing the command.

    It filters the log value's expanded lines in memory (no read here).
    """
    matched: list[Event] = []
    for line in log.effective_lines:
        if not line.strip():
            continue
        try:
            ev = parse_event_line(line)
        except EventSchemaError:
            # Reducer policy: warn + skip. Resume's caller is a human / agent
            # context dump — silent skip is fine; the reducer-driven `status`
            # already surfaces malformed lines via its own logging path.
            continue
        if ev.change_id == slug:
            matched.append(ev)
    # Append order = chronological; tail = last `limit`. Slice preserves order.
    return matched[-limit:]


def _event_to_dict(ev: Event) -> dict[str, Any]:
    """Render an Event as a JSON-serializable dict for the --json envelope.

    Uses dataclasses.asdict so nested Actor flattens correctly. Mirrors the
    on-disk events.jsonl shape (the line we'd have written) so JSON consumers
    can treat resume's recent_events identically to raw log lines.
    """
    return asdict(ev)


def _merge_lines(root: Path, own: MergeFinding | None, others: list[MergeFinding]) -> list[str]:
    """What the session must know about Changes that were merged but not archived here."""
    lines: list[str] = []
    for finding in ([own] if own is not None else []) + others:
        notice = merge_notice(root, finding)
        lines += ([notice, ""] if notice else
                  [f"Whether {finding.change_id} was merged cannot be told: {finding.reason}", ""])
    return ["## Merged but not archived", *lines] if lines else []


def _render_resume_markdown(cs: ChangeState, recent: list[Event],
                            merges: list[str] | None = None) -> str:
    """Render the human-readable Markdown context dump.

    Sections (in order — matches adapter-architecture §3.5 inject_context
    template so the Markdown the CLI prints and the string an AgentAdapter
    injects into a SessionStart prompt are visually consistent):

      # change <slug>
      **State / Last event / Framework** (one-line each)
      ## Merged but not archived (only when there is something to say)
      ## Recent events    (bullet list; "(none)" placeholder when empty)
      ## Scope            (bullet per key; "(none)" placeholder when {})
      ## Pending sensors  (v0.1: always "(none)")
    """
    lines: list[str] = []
    lines.append(f"# change {cs.change_id}")
    lines.append("")
    lines.append(f"**State:** {cs.current_state}")
    last_type = cs.last_event_type or "(none)"
    last_at = cs.last_event_at or "(none)"
    lines.append(f"**Last event:** {last_type} @ {last_at}")
    lines.append(f"**Framework:** {cs.framework}")
    lines.append("")
    lines.extend(merges or [])
    lines.append("## Recent events")
    if recent:
        for ev in recent:
            lines.append(
                f"- {ev.type} @ {ev.timestamp} ({ev.actor.identifier})"
            )
    else:
        lines.append("(none)")
    lines.append("")
    lines.append("## Scope")
    # cs.scope is `dict[str, Any]` per ChangeState — render keys as bullets so
    # the agent sees structured fields, not a repr-dumped Python dict literal.
    # Values are rendered with `!r` (repr) so a Phase 3 agent-authored scope
    # value containing newlines (e.g. multi-line rationale) renders as a quoted
    # string literal like 'line1\nline2' instead of physically breaking the
    # bullet list and corrupting downstream Markdown parsing.
    if cs.scope:
        for key, value in cs.scope.items():
            lines.append(f"- {key}: {value!r}")
    else:
        lines.append("(none)")
    lines.append("")
    lines.append("## Pending sensors")
    # v0.1 contract: no sensors registered yet (Phase 3/5/8/11 wire them).
    # Placeholder makes the section's existence obvious so agents don't think
    # the dump is truncated.
    lines.append("(none)")
    return "\n".join(lines)


def _resume_inputs(root: Path, slug: str
                   ) -> tuple[Any, dict[str, ChangeState], Exception | None, ChangeLog]:
    """One read and one expansion serve the state, the knowledge report and the tail.

    ``knowledge.read_inputs`` replays the ledger and derives state from the same
    log value.  If the knowledge replay itself fails, state is derived as before
    and the failure is reported by the knowledge section, unchanged.
    """
    from keepsail.core.knowledge import KnowledgeError, read_inputs

    log = changes.read(root, slug)
    try:
        inputs = read_inputs(log)
    except (KnowledgeError, OSError, UnicodeError) as exc:
        return None, derive_state(log), exc, log
    return inputs, inputs.states, None, log


def _governing_inputs(root: Path) -> tuple[ChangeState, tuple[
        Any, dict[str, ChangeState], Exception | None, ChangeLog]] | None:
    """The governing Change with its `_resume_inputs`; None when there is none."""
    governing = changes.governing_change(root)
    if governing is None:
        return None
    try:
        return governing, _resume_inputs(root, governing.change_id)
    except EventSchemaError as exc:  # the log moved on since
        raise NotEstablished(
            f"the log of Change {governing.change_id!r} cannot be interpreted ({exc})",
            "Run `keepsail state verify`.", governing.change_id) from exc


def _emit_resume(ctx: click.Context, root: Path, slug: str, cs: ChangeState,
                 log: ChangeLog, inputs: Any = None, failure: Exception | None = None,
                 *, list_others: bool = False) -> None:
    """Render the resume dump for a resolved (slug, ChangeState) and print it.
    LIST_OTHERS also names the other Changes that were merged but not archived.

    Shared by the explicit-slug path and the no-arg active-change path so the
    two never drift. Honours the `--json` flag (structured envelope vs Markdown).
    """
    from keepsail.core.knowledge import KnowledgeError, report
    try:
        if failure is not None:
            raise failure
        knowledge = report(root, slug, inputs=inputs)
    except (KnowledgeError, OSError, UnicodeError) as exc:
        code = getattr(exc, "exit_code", 1)
        if ctx.obj.get("json"):
            click.echo(json_envelope(command="change resume", status="fail", exit_code=code,
                                     errors=[{"code": "knowledge_unavailable",
                                              "message": str(exc)}]))
        else:
            click.echo(format_error(subcommand="change resume", message=str(exc)), err=True)
        sys.exit(code)
    recent = _tail_events_for_change(log, slug, limit=_RESUME_RECENT_EVENT_LIMIT)
    merged = find_merge(root, cs)
    others = changes.merged_changes(root, besides=slug) if list_others else []
    if ctx.obj.get("json"):
        click.echo(
            json_envelope(
                command="change resume",
                status="pass",
                exit_code=EXIT_OK,
                data={
                    "change_id": slug,
                    "current_state": cs.current_state,
                    "framework": cs.framework,
                    "last_event_type": cs.last_event_type,
                    "last_event_at": cs.last_event_at,
                    "scope": cs.scope,
                    "merged": merge_details(root, merged),
                    "other_merged": [merge_details(root, other) for other in others],
                    "recent_events": [_event_to_dict(ev) for ev in recent],
                    # v0.1 contract: always []. Phase 8+ wires sensor backlog.
                    # TODO(phase-8): wire SensorBacklog.pending_for(slug)
                    "pending_sensors": [],
                    "knowledge": knowledge,
                },
            )
        )
    else:
        # An agent's session-start hook reads this as UTF-8 whatever the code page is.
        if hasattr(sys.stdout, "reconfigure") and not sys.stdout.isatty():
            sys.stdout.reconfigure(encoding="utf-8")
        text = _render_resume_markdown(cs, recent, _merge_lines(root, merged, others))
        if knowledge["coverage"] != "not_recorded":
            from keepsail.core.knowledge import render_knowledge

            text += "\n\n" + render_knowledge(
                {**knowledge, "change_id": slug},
                heading=f"Knowledge that applies to {slug}")
        line = _queue_line(root)
        if line:
            text += "\n" + line + "\n"
        click.echo(text)


def _queue_line(root: Path) -> str | None:
    """The owner's knowledge queue summary; best-effort, never fails a session start."""
    from keepsail.core.knowledge_signals import build_queue, queue_line

    try:
        return queue_line(build_queue(root)["summary"])
    except (OSError, ValueError):
        return None


def _emit_not_established(ctx: click.Context,
                          exc: NotEstablished | LogSwitchError | LogUnreadable) -> None:
    """Say on stdout, which a session-start hook delivers, that the active Change is
    unknown: the session must not take silence for "there is none"."""
    if ctx.obj.get("json"):
        click.echo(json_envelope(command="change resume", status="fail", exit_code=EXIT_OK,
                                 errors=[{"code": "not_established", "message": exc.message,
                                          "hint": exc.hint}]))
        return
    click.echo(f"# keepsail: the active Change is unknown\n\n{exc.message}. {exc.hint}\n\n"
               "This does not mean there is none: product edits are blocked until it can be "
               "established. Tell the human.\n")


def _emit_global_knowledge(ctx: click.Context, root: Path, *,
                           about: str = "no active Change") -> None:
    """Best-effort: a session-start hook must never fail the session."""
    if ctx.obj.get("json"):
        return
    from keepsail.core.approval import ApprovalError
    from keepsail.core.knowledge import (
        KnowledgeError,
        global_versions,
        load_policy,
        render_knowledge,
    )

    line = _queue_line(root)        # the owner's queue shows with or without a policy
    try:
        versions = global_versions(root) if load_policy(root) is not None else None
    except (KnowledgeError, ApprovalError, OSError, ValueError):
        versions = None
    if versions is None:
        if line:
            click.echo(line)
        return
    view = {"constraints": [v for v in versions if v["authority"] == "constraint"],
            "guidance": [v for v in versions if v["authority"] != "constraint"]}
    text = render_knowledge(view, heading=f"Global knowledge ({about})")
    click.echo(text + ("\n" + line if line else ""))


@change_group.command("resume")
@click.argument("slug", required=False)
@click.pass_context
def resume(ctx: click.Context, slug: str | None) -> None:
    """Emit an agent-ready context dump for resuming a change mid-flight.

    Per cli-command-surface §2.3 / adapter-architecture §3.5 inject_context.
    Output: Markdown summarizing current state + recent ~20 events + scope +
    pending sensors. `--json` returns the same data as a structured envelope.

    Two modes:
    - **Explicit `<slug>`**: dump context for that change. An unknown slug is a
      user error (exit 2) — see below.
    - **No slug**: dump the Change that governs the work here
      (`changes.governing_change`). This powers the Claude Code SessionStart hook,
      which can't know the change_id at install time. Best-effort context injection:
      if there is no unfinished Change, print nothing about one and exit 0 — it does
      NOT trigger the explicit-slug unknown-slug exit-2 guard. When which Change
      governs cannot be established, the output says so and why (exit 0 too, so the
      hook delivers it): it is never shown as "no active Change".
      Note: this no-active-change path emits EMPTY stdout (NOT a JSON envelope)
      even under ``--json``, because its consumer — the Claude Code SessionStart
      hook — runs plain `change resume` and wants empty output to inject nothing.

    v0.1 caveats baked into the output:
    - `pending_sensors` is always `[]` / `(none)` — no sensors registered yet.
      Phase 3/5/8/11 will populate this from a sensor backlog.
    - Recent events are tailed by reading events.jsonl in full (acceptable for
      v0.1 log sizes; Phase 8 daemon may add a slug-indexed offset table).

    Explicit-slug unknown semantics deviate from `status`/`change list` (which
    return an empty result + exit 0): resume's purpose is to dump context FOR
    THIS SLUG. If the slug doesn't exist, there's no context to dump — surface
    that as a user error (exit 2) rather than silently returning an empty shell.
    """
    # Symmetric with `change start` / `change abandon`: validate an explicit slug
    # BEFORE find_harness_root so users get a fast, actionable error on a bad
    # slug regardless of cwd. (No slug → skip; the no-arg path resolves a real,
    # already-valid change id.)
    if slug is not None:
        try:
            validate_slug(slug)
        except SlugError as e:
            click.echo(
                format_error(
                    subcommand="change resume",
                    message=str(e),
                    hint="See cli-command-surface §2.3 for slug rules.",
                ),
                err=True,
            )
            sys.exit(EXIT_VALIDATION)
    try:
        root = find_harness_root(Path(ctx.obj.get("workspace") or "."))
    except HarnessNotInitialized as e:
        click.echo(
            format_error(subcommand="change resume", message=e.message, hint=e.hint),
            err=True,
        )
        sys.exit(EXIT_NO_CONFIG)

    if slug is None:
        # No-arg active-change mode (best-effort, used by SessionStart hook).
        try:
            found = _governing_inputs(root)
        except (NotEstablished, LogSwitchError, LogUnreadable) as exc:
            _emit_not_established(ctx, exc)
            _emit_global_knowledge(ctx, root, about="the active Change could not be established")
            sys.exit(EXIT_OK)
        if found is None:
            # No active change: with an activated knowledge policy, the global records
            # still bind any work this session starts; otherwise nothing to inject.
            _emit_global_knowledge(ctx, root)
            sys.exit(EXIT_OK)
        governing, (inputs, derived, failure, log) = found
        _emit_resume(ctx, root, governing.change_id,
                     derived.get(governing.change_id, governing), log, inputs, failure,
                     list_others=True)
        sys.exit(EXIT_OK)

    inputs, derived, failure, log = _resume_inputs(root, slug)
    if slug not in derived:
        # Wording aligned with `status <unknown>` (more precise — "unknown
        # change slug" vs "unknown change") so the two identifier-query
        # commands surface the same error shape.
        click.echo(
            format_error(
                subcommand="change resume",
                message=f"unknown change slug: {slug!r}",
                hint="Run `keepsail change list` to see known changes.",
            ),
            err=True,
        )
        sys.exit(EXIT_VALIDATION)
    _emit_resume(ctx, root, slug, derived[slug], log, inputs, failure)
    sys.exit(EXIT_OK)


@change_group.command("context")
@click.argument("slug")
@click.option("--preview", is_flag=True, help="Read current context without recording supply.")
@click.option("--entry", "entry_id", help="SessionStart entry epoch to supply and retrieve.")
@click.option("--bind-startup", help="Bind a real Codex startup once to the explicit Change.")
@click.option("--finalize-acquisition", is_flag=True,
              help="Record native acquisitions from retained complete Codex tool returns.")
@click.option("--page", type=click.IntRange(min=1), default=1, show_default=True)
@click.option("--statement", type=click.Path(exists=True, dir_okay=False, allow_dash=True),
              help="Explicit entry-statement/v1 JSON: - or workspace file; never auto-adopts.")
@click.pass_context
def context_command(ctx: click.Context, slug: str, preview: bool,
                    entry_id: str | None, bind_startup: str | None,
                    page: int, statement: str | None, finalize_acquisition: bool) -> None:
    """Retrieve the explicitly selected Change's current authority context."""
    from keepsail.cli.knowledge import _run
    from keepsail.core.knowledge import KnowledgeError
    from keepsail.daemon.context_hook import (
        finalize_acquisition as finalize,
    )
    from keepsail.daemon.context_hook import (
        record_statement,
        retrieve_context,
    )
    from keepsail.store.context import PAGE_BYTES, project_context

    ctx.obj["unicode_output"] = True

    def action(root: Path) -> dict[str, Any]:
        selected_entry = entry_id
        view = None  # the command's view of the Change, when binding read one
        if preview and (entry_id or statement or bind_startup or finalize_acquisition):
            raise KnowledgeError("--preview cannot be combined with --entry, --statement, "
                                 "--bind-startup or --finalize-acquisition")
        if preview:
            return project_context(root, slug)
        if bind_startup:
            from keepsail.store.context import bind_startup as bind
            if entry_id or statement or page != 1 or finalize_acquisition:
                raise KnowledgeError("--bind-startup requires page 1 without --entry, --statement "
                                     "or --finalize-acquisition")
            from keepsail.core.knowledge import read_inputs
            from keepsail.store import changes

            # One view: the binding's validation and the supply that follows.
            view = changes.read(root, slug)
            selected_entry = bind(root, slug, bind_startup,
                                  inputs=read_inputs(view))["entry_id"]
        if selected_entry is None:
            raise KnowledgeError("explicit --entry or --preview required", code="entry_unbound")
        if finalize_acquisition:
            if statement or page != 1:
                raise KnowledgeError("finalization requires --entry without --statement/--page")
            return finalize(root, slug, selected_entry)
        if statement:
            return record_statement(root, slug, selected_entry, statement)
        data = retrieve_context(root, slug, selected_entry, page, log=view)
        encoded = json_envelope(command="change context", status="pass", exit_code=0,
                                data=data, ensure_ascii=False)
        if len(encoded.encode("utf-8")) + 1 > PAGE_BYTES:
            raise KnowledgeError("context page exceeds tool-return budget", code="page_incomplete")
        return data

    _run(ctx, "change context", action)
