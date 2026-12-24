"""CLI delivery surface for explicitly applicable, versioned knowledge."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import click

from keepsail.cli.errors import format_error
from keepsail.cli.output import Status, json_envelope
from keepsail.core.anchor_scanner import scan_sentinel_locations
from keepsail.core.approval import ApprovalError
from keepsail.core.check_runner import changed_files, run_executable_checks, select_changed
from keepsail.core.clock import utc_now_iso
from keepsail.core.decision_check import ANCHOR_KEYWORD, always_exclude, run_check
from keepsail.core.decisions import load_decisions
from keepsail.core.emit_validation import EmitPreconditionError
from keepsail.core.events import Actor, Event
from keepsail.core.git_paths import NameNotUtf8
from keepsail.core.knowledge import (
    CONCLUSION_EVENT,
    NOTE_EVENT,
    PROTOCOL,
    SUPPLY_EVENT,
    KnowledgeError,
    _inputs_from_log,
    change_revision,
    check,
    close_out_inputs,
    close_out_status,
    delivery_is_current,
    export_for_review,
    load_ledger,
    load_policy,
    policy_configuration,
    prepare,
    read_inputs,
    read_record,
    report,
    trace_facts,
)
from keepsail.core.paths import HarnessNotInitialized, find_harness_root
from keepsail.core.source_scope import load_source_scope
from keepsail.core.streams import is_terminal
from keepsail.core.ulid import new_event_id
from keepsail.exit_codes import EXIT_NO_CONFIG, EXIT_OK, EXIT_VALIDATION
from keepsail.store import changes
from keepsail.store.changes import ChangeLog


@click.group("knowledge")
def knowledge_group() -> None:
    """Knowledge records (Git) and each Change's delivery, statements and conclusions."""


def _output(
    ctx: click.Context, command: str, data: dict[str, Any], *, error: Exception | None = None
) -> None:
    code = getattr(error, "exit_code", 2) if error else 0
    warning = bool(data.get("blocking_reasons"))
    if ctx.obj.get("json"):
        click.echo(
            json_envelope(
                command=command,
                status="fail" if error else "warning" if warning else "pass",
                exit_code=code,
                data=data,
                errors=[
                    {"code": getattr(error, "code", "knowledge_invalid"), "message": str(error)}
                ]
                if error
                else [],
                ensure_ascii=not ctx.obj.get("unicode_output", False),
            )
        )
    elif error:
        click.echo(
            format_error(
                subcommand=command,
                message=str(error),
                hint="Inspect `knowledge show` and the retained evidence.",
            ),
            err=True,
        )
    else:
        # JSON inside a human context dump is intentional: it retains exact text
        # and missing observations without a second lossy rendering vocabulary.
        import json

        click.echo(json.dumps(data, ensure_ascii=False, indent=2))
    if error:
        sys.exit(code)


def _root(ctx: click.Context) -> Path:
    return find_harness_root(Path(ctx.obj.get("workspace") or "."))


def _run(ctx: click.Context, command: str, action: Any) -> None:
    try:
        data = action(_root(ctx))
    except HarnessNotInitialized as exc:
        _output(ctx, command, {}, error=KnowledgeError(str(exc), exit_code=3))
        return
    except KnowledgeError as exc:
        _output(ctx, command, exc.data, error=exc)
        return
    except (ApprovalError, EmitPreconditionError, ValueError, TypeError, KeyError) as exc:
        _output(ctx, command, {}, error=exc)
        return
    except OSError as exc:
        _output(ctx, command, {}, error=KnowledgeError(str(exc), exit_code=1))
        return
    _output(ctx, command, data)


def _submit(root: Path, event_type: str, request: dict[str, Any], *,
            log: ChangeLog | None = None) -> dict[str, Any]:
    return _submit_logged(root, event_type, request, log=log)[0]


def _submit_logged(root: Path, event_type: str, request: dict[str, Any], *,
                   log: ChangeLog | None = None) -> tuple[dict[str, Any], ChangeLog]:
    """`_submit`, plus the governing Change's log value after the operation.

    `log` is the caller's view of the Change (its command's one read); without it
    the Change is read here. The append validates again under the Change's lock.
    """
    change = str(request.get("change_id"))  # prepare diagnoses a malformed request
    if log is None or log.change_id != change:
        log = changes.read(root, change)
    payload, replay = prepare(root, event_type, request, log=log)
    if not replay:
        event = Event(
            event_id=new_event_id(),
            type=event_type,
            change_id=request["change_id"],
            timestamp=utc_now_iso(),
            actor=Actor(type="agent", identifier="knowledge-cli"),
            framework="plain",
            payload=payload,
        )
        try:
            log = changes.emit(root, event)
        except EmitPreconditionError as exc:
            # The writer rechecks under the lock. Classify a concurrent CAS loss
            # without treating its validation failure as success.
            ledger, _ = load_ledger(changes.read(root, request["change_id"]), load_policy(root))
            if change_revision(ledger, request["change_id"]) != request["expected_revision"]:
                raise KnowledgeError(
                    "knowledge revision conflict", code="knowledge_conflict", exit_code=5
                ) from exc
            raise
        changes.refresh(root, event.change_id, after=log)
    return {
        **payload["result"],
        "idempotent_replay": replay,
        "revision": change_revision(load_ledger(log, load_policy(root))[0], request["change_id"]),
    }, log


@knowledge_group.command("import")
@click.option(
    "--evidence", required=True,
    help="JSON operation with a recognized process's conclusion: - or workspace file."
)
@click.pass_context
def import_evidence(ctx: click.Context, evidence: str) -> None:
    """Import a conclusion about one Change: applicability (apply / not_applicable
    exemption) or an uphold that resolves a challenge."""
    _run(
        ctx,
        "knowledge import",
        lambda root: _submit(root, CONCLUSION_EVENT, read_record(root, evidence)),
    )


@knowledge_group.command("record")
@click.option("--record", required=True, help="JSON observation or statement: - or workspace file.")
@click.pass_context
def record_evidence(ctx: click.Context, record: str) -> None:
    """Record a statement, challenge, acquisition or emitted output for one Change."""
    _run(
        ctx,
        "knowledge record",
        lambda root: _submit(root, NOTE_EVENT, read_record(root, record)),
    )


@knowledge_group.command("deliver")
@click.argument("change")
@click.option("--operation-id", required=True)
@click.option("--expected-revision", required=True)
@click.option("--scope", "scope_raw", default=None,
              help="Scope estimate the next `plan ready` will carry (same format as its "
                   "--scope); replaces the stored scope for this delivery.")
@click.pass_context
def deliver(ctx: click.Context, change: str, operation_id: str, expected_revision: str,
            scope_raw: str | None) -> None:
    """Retain the exact applicable set (record versions and texts) before printing it."""

    def action(root: Path) -> dict[str, Any]:
        scope = None
        if scope_raw is not None:
            from keepsail.cli.plan import _resolve_scope_files, _ScopeError
            try:
                scope = list(_resolve_scope_files(scope_raw))
            except _ScopeError as exc:
                raise KnowledgeError(str(exc)) from exc
        return deliver_knowledge(root, change, operation_id, expected_revision, scope=scope)

    _run(ctx, "knowledge deliver", action)


def deliver_knowledge(root: Path, change: str, operation_id: str,
                      expected_revision: str, *,
                      scope: list[str] | None = None) -> dict[str, Any]:
    """Shared supply operation; preserves CAS and replay semantics."""
    return deliver_knowledge_logged(root, change, operation_id, expected_revision,
                                    scope=scope)[0]


def deliver_knowledge_logged(root: Path, change: str, operation_id: str,
                             expected_revision: str, *, scope: list[str] | None = None,
                             log: ChangeLog | None = None,
                             ) -> tuple[dict[str, Any], ChangeLog]:
    """`deliver_knowledge` decided on `log` (the caller's view of the Change, read
    here when absent), plus the Change's log value after the operation."""
    policy = load_policy(root)
    if log is None or log.change_id != change:
        log = changes.read(root, change)
    ledger, revision = load_ledger(log, policy)
    prior = ledger["operations"].get(operation_id)
    request: dict[str, Any]
    if prior:
        request = prior["request"]
        if (
            request["change_id"] != change
            or request["expected_revision"] != expected_revision
            or "delivery" not in request
            or request.get("scope") != scope
        ):
            raise KnowledgeError("operation ID reused for a different delivery", exit_code=5)
    else:
        inputs = _inputs_from_log(policy, None, ledger, revision, log)
        view = report(root, change, inputs=inputs, scope=scope)
        if view["coverage"] == "not_recorded":
            raise KnowledgeError("no owner-activated knowledge policy", exit_code=3)
        request = {
            "schema_version": PROTOCOL,
            "operation_id": operation_id,
            "expected_revision": expected_revision,
            "change_id": change,
            "delivery": {
                k: view[k]
                for k in ("change_id", "constraints", "guidance", "basis_digest",
                          "evaluated", "context", "exemptions")
            },
        }
        if scope is not None:
            request["scope"] = scope
    result, after = _submit_logged(root, SUPPLY_EVENT, request, log=log)
    current = report(root, change, scope=scope, inputs=read_inputs(after))
    result["stale"] = not delivery_is_current(result, current)
    result["missing_observations"] = ["recipient-acquisition", "understanding", "compliance"]
    result["limits"] = ["explicit-rules-only", "single-repository"]
    return result, after


@knowledge_group.command("show")
@click.argument("record_id", required=False)
@click.option("--change", "change", default=None,
              help="Also show this Change's trace and its operation revision.")
@click.pass_context
def show(ctx: click.Context, record_id: str | None, change: str | None) -> None:
    """Show knowledge records, the operation revision and optionally a Change's trace."""
    from keepsail.core.knowledge_records import records_in_workspace

    def action(root: Path) -> dict[str, Any]:
        policy, candidate = policy_configuration(root)
        log = changes.read(root, change) if change else ChangeLog(root, "")
        ledger, _ = load_ledger(log, policy)
        found = records_in_workspace(root)
        if record_id is not None and record_id not in found.records:
            raise KnowledgeError(f"unknown knowledge record {record_id!r}")
        records = [found.records[record_id]] if record_id else sorted(
            found.records.values(), key=lambda r: r.id)
        data: dict[str, Any] = {
            "coverage": "explicit-rules-only" if policy else "not_recorded",
            # Operations are compared per Change, so the revision is shown only for one.
            **({"revision": change_revision(ledger, change)} if change is not None else {}),
            "records_dir": found.records_dir,
            "errors": list(found.errors),
            "records": [{"id": r.id, "status": r.status, "authority": r.authority,
                         "applies_to": r.applies_to, "source": r.source,
                         "recognition": r.recognition, "supersedes": r.supersedes,
                         "superseded_by": r.superseded_by,
                         **({"body": r.body} if record_id else {})} for r in records],
        }
        if candidate is not None:
            data["policy_candidate"] = {"status": "candidate",
                                        "policy_digest": candidate["policy_digest"]}
        if change is not None:
            data["trace"] = report(root, change, inputs=read_inputs(log))
        return data

    _run(ctx, "knowledge show", action)


@knowledge_group.command("export")
@click.argument("change")
@click.option("--for", "kind", type=click.Choice(["plan", "code"]), required=True,
              help="The subject awaiting review whose constraints to export.")
@click.pass_context
def export(ctx: click.Context, change: str, kind: str) -> None:
    """Export the applicable constraints bound to the subject awaiting review (read-only).

    The output goes verbatim into the reviewer's packet. Valid only while that exact
    subject awaits its conclusion and the latest delivery is current. A plan revision
    submitted during implementation awaits review like a first plan does.
    """
    _run(ctx, "knowledge export", lambda root: export_for_review(
        root, change, kind, inputs=changes.knowledge_inputs(root, change)))


@knowledge_group.command("reconcile")
@click.argument("change")
@click.argument("record_id")
@click.option("--reason", required=True,
              help="Why the record still holds for the changed anchored code.")
@click.option("--operation-id", default=None, help="Defaults to a new id.")
@click.option("--expected-revision", default=None,
              help="Defaults to the Change's current knowledge revision.")
@click.pass_context
def reconcile(ctx: click.Context, change: str, record_id: str, reason: str,
              operation_id: str | None, expected_revision: str | None) -> None:
    """State in CHANGE's trace that tier-2 RECORD_ID still holds for the changed code.

    The record's text hash and the fingerprints of every file anchoring it are taken
    from the working tree; editing that code afterwards makes the statement stale. If
    the record no longer holds, do not reconcile: stop and ask the owner.
    """
    from keepsail.core.reconcile import reconcile_note

    def action(root: Path) -> dict[str, Any]:
        try:
            note = reconcile_note(root, record_id, reason)
        except ValueError as exc:
            raise KnowledgeError(str(exc)) from exc
        log = changes.read(root, change)
        ledger, _ = load_ledger(log, load_policy(root))
        request = {
            "schema_version": PROTOCOL,
            "operation_id": operation_id or f"reconcile-{record_id}-{new_event_id()}",
            "expected_revision": expected_revision or change_revision(ledger, change),
            "change_id": change,
            "record": note,
        }
        return _submit(root, NOTE_EVENT, request, log=log)

    _run(ctx, "knowledge reconcile", action)


def _note(root: Path, change: str, record: dict[str, Any], *, prefix: str,
          operation_id: str | None = None, expected_revision: str | None = None,
          log: ChangeLog | None = None) -> dict[str, Any]:
    """Append one note to CHANGE's knowledge trace (revision read now unless given).

    `log` is the command's view of the Change, when it already read one."""
    if log is None:
        log = changes.read(root, change)
    ledger, _ = load_ledger(log, load_policy(root))
    return _submit(root, NOTE_EVENT, {
        "schema_version": PROTOCOL,
        "operation_id": operation_id or f"{prefix}-{new_event_id()}",
        "expected_revision": expected_revision or change_revision(ledger, change),
        "change_id": change,
        "record": record,
    }, log=log)


CAPTURE_PROMPT = (
    "Before closing this Change: owner rulings, review findings of principle and "
    "product-level pitfalls that should bind later product work are proposed with "
    "`keepsail knowledge new` (the owner recognizes them); collaboration habits are not "
    "records. A doubt about an existing record's value is filed with `keepsail knowledge "
    "signal`. keepsail does not judge what is worth keeping."
)


@knowledge_group.command("signal")
@click.argument("record_id")
@click.option("--change", required=True, help="The Change whose trace records the doubt.")
@click.option("--reason", required=True, help="Why the record may no longer hold or have value.")
@click.option("--operation-id", default=None, help="Defaults to a new id.")
@click.option("--expected-revision", default=None,
              help="Defaults to the Change's current knowledge revision.")
@click.pass_context
def signal(ctx: click.Context, record_id: str, change: str, reason: str,
           operation_id: str | None, expected_revision: str | None) -> None:
    """File a doubt about a ratified record for the owner's review queue.

    The doubt goes into CHANGE's trace first, then into a signal file under the
    records directory, which merges with the Change. It has no authority and does not
    change what applies to any work; the owner closes it by recognizing the record.
    """
    from keepsail.core.decisions import compute_body_hash
    from keepsail.core.knowledge_records import records_in_workspace
    from keepsail.core.knowledge_signals import Signal, signals_in_workspace, write_signal

    def action(root: Path) -> dict[str, Any]:
        _records_policy(root)
        record = records_in_workspace(root).records.get(record_id)
        if record is None or record.status != "ratified":
            raise KnowledgeError(f"{record_id} is not a ratified knowledge record; a signal is a "
                                 "doubt about an effective record")
        text_hash = compute_body_hash(record.body)
        result = _note(root, change, {"kind": "doubt", "record_id": record_id,
                                      "text_hash": text_hash, "authority": record.authority,
                                      "reason": reason},
                       prefix=f"doubt-{record_id}", operation_id=operation_id,
                       expected_revision=expected_revision)
        if result["idempotent_replay"]:
            # A replay never writes: the file may have been closed by the owner since.
            # A doubt still unhandled is filed again by close-out.
            existing = signals_in_workspace(root).by_ref(change).get(result["record_id"])
            return {**result, "signal": existing.path if existing is not None else None}
        path = write_signal(root, Signal(
            record=record_id, kind="doubt", change=change, raised_at=utc_now_iso(),
            text_hash=text_hash, authority=record.authority, ref=result["record_id"],
            reason=reason))
        return {**result, "signal": path}

    _run(ctx, "knowledge signal", action)


@knowledge_group.command("close-out")
@click.argument("change")
@click.option("--none", "none_reason", default=None,
              help="This Change proposes no candidate; say why.")
@click.option("--operation-id", default=None, help="Defaults to a new id.")
@click.option("--expected-revision", default=None,
              help="Defaults to the Change's current knowledge revision.")
@click.pass_context
def close_out(ctx: click.Context, change: str, none_reason: str | None,
              operation_id: str | None, expected_revision: str | None) -> None:
    """Record CHANGE's knowledge close-out, required by done and the merge gate.

    Lists the candidates this Change proposed (or --none with a reason) and every fact
    of its trace -- challenges, exemptions, doubts, candidates -- and writes a signal
    file for each unresolved one not yet handled, so it reaches the owner's queue after
    the Change merges. A later fact makes the close-out stale: run it again.
    """
    from keepsail.core.knowledge_signals import Signal, write_signal

    def action(root: Path) -> dict[str, Any]:
        if load_policy(root) is None:
            raise KnowledgeError("no enabled knowledge policy at the trusted base: no close-out "
                                 "obligation", exit_code=3)
        log = changes.read(root, change)  # the command's one view of the Change
        replay = read_inputs(log)
        view = report(root, change, inputs=replay)
        status = close_out_status(replay.ledger, change, view,
                                  **close_out_inputs(root, change))
        if status["problems"]:
            raise KnowledgeError("; ".join(status["problems"]))
        candidates = status["candidates"]
        if candidates and none_reason is not None:
            raise KnowledgeError(f"this Change proposed candidates {candidates}; drop --none")
        if not candidates and not (none_reason or "").strip():
            error = KnowledgeError("this Change proposed no candidate: pass --none \"<why>\", or "
                                   "propose one first. " + CAPTURE_PROMPT)
            error.data = {"prompt": CAPTURE_PROMPT}
            raise error
        at = utc_now_iso()
        by_id = {f["id"]: f for f in status["facts"]}
        written = []
        for fid in status["unhandled"]:
            fact = by_id[fid]
            if not fact["record"]:
                raise KnowledgeError(f"{fact['kind']} {fid} names no record in this Change's "
                                     "deliveries")
            written.append(write_signal(root, Signal(
                record=fact["record"], kind=fact["kind"], change=change, raised_at=at,
                text_hash=fact["text_hash"], authority=fact["authority"], ref=fid,
                reason=fact["reason"] or fact["kind"])))
        heads = close_out_inputs(root, change)["head_signals"]
        signals = sorted(s.path for s in heads.values() if s.change == change and s.ref in by_id)
        result = _note(root, change, {
            "kind": "close-out", "candidates": candidates, "facts": sorted(by_id),
            "signals": signals, "none_reason": None if candidates else none_reason,
        }, prefix="close-out", operation_id=operation_id, expected_revision=expected_revision,
            log=log)
        from keepsail.core.knowledge import _supplied_version

        rejects = [{"knowledge_id": (_supplied_version(replay.ledger, s["version_digest"],
                                                       s.get("delivery_id")) or {}
                                     ).get("knowledge_id"), "reason": s["reason"]}
                   for s in replay.ledger["statements"]
                   if s["change_id"] == change and s.get("decision") == "reject"]
        return {**result, "candidates": candidates,
                "facts": [{k: f[k] for k in ("id", "kind", "record", "needs_handling")}
                          for f in status["facts"]],
                "signals_written": written, "signals": signals, "rejects": rejects,
                "prompt": CAPTURE_PROMPT,
                "next": "commit the signal files and candidate records with the Change"}

    _run(ctx, "knowledge close-out", action)


@knowledge_group.command("queue")
@click.pass_context
def queue(ctx: click.Context) -> None:
    """The owner's review queue (read-only): candidates, signals by record, due revisits."""
    from keepsail.core.knowledge_signals import build_queue

    _run(ctx, "knowledge queue", build_queue)


# --- Knowledge records (Git-resident) -------------------------------------------------

def _records_policy(root: Path) -> dict[str, Any]:
    policy = load_policy(root)
    if policy is None:
        raise KnowledgeError("no enabled knowledge-recognition policy at the trusted base; the "
                             "owner enables one before records can be recognized", exit_code=3)
    return policy


@knowledge_group.command("new")
@click.argument("record_id")
@click.option("--text", required=True, help="The record body (one line or more).")
@click.option("--authority", type=click.Choice(["constraint", "guidance"]), required=True)
@click.option("--global", "is_global", is_flag=True, help="Applies to all work.")
@click.option("--path", "paths", multiple=True, help="Applies to work touching this path prefix.")
@click.option("--source", "sources", multiple=True, required=True,
              help="Where this comes from (owner's words, review, incident); repeatable.")
@click.option("--change", "change_id", default=None,
              help="The Change proposing it (default: the active Change).")
@click.option("--revisit-after", default=None, help="YYYY-MM-DD: re-check the record from then.")
@click.option("--revisit-when", default=None, help="The condition under which to re-check it.")
@click.pass_context
def new_record(ctx: click.Context, record_id: str, text: str, authority: str, is_global: bool,
               paths: tuple[str, ...], sources: tuple[str, ...], change_id: str | None,
               revisit_after: str | None, revisit_when: str | None) -> None:
    """Propose a candidate record; it has no authority until it is recognized.

    With a Change and an enabled knowledge policy the candidate is noted in that
    Change's trace first; it leaves only through `knowledge recognize`.
    """
    from keepsail.core.decisions import (
        Decision,
        compute_body_hash,
        decisions_dir,
        is_valid_id,
        validate_applies_to,
        validate_revisit,
        write_decision,
    )

    def action(root: Path) -> dict[str, Any]:
        if not is_valid_id(record_id):
            raise ValueError(f"invalid record id {record_id!r} (use [a-z0-9_-])")
        if is_global == bool(paths):
            raise ValueError("give exactly one of --global or --path")
        directory = decisions_dir(root)
        if directory.is_dir() and any(p.stem.casefold() == record_id.casefold()
                                      for p in directory.glob("*.md")):
            raise ValueError(f"record {record_id!r} already exists")
        applies_to = validate_applies_to({"global": True} if is_global else {"paths": list(paths)})
        if revisit_when is not None and revisit_after is None:
            raise ValueError("--revisit-when needs --revisit-after (a date that triggers it)")
        revisit = (validate_revisit({"after": revisit_after,
                                     **({"when": revisit_when} if revisit_when else {})})
                   if revisit_after else None)
        change = change_id
        if change is None:
            governing = changes.governing_change(root)
            change = governing.change_id if governing is not None else None
        path = directory / f"{record_id}.md"
        record = Decision(id=record_id, status="proposed", body=text, path=path,
                          authority=authority, applies_to=applies_to,  # type: ignore[arg-type]
                          source=list(sources), revisit=revisit,
                          proposed={"change": change, "at": utc_now_iso()} if change else None)
        noted = None
        if change and load_policy(root) is not None:
            from keepsail.core.decisions import parse_decision_text, serialize_decision

            body = parse_decision_text(serialize_decision(record), record_id).body
            noted = _note(root, change, {"kind": "candidate", "record_id": record_id,
                                         "text_hash": compute_body_hash(body)},
                          prefix=f"candidate-{record_id}")
        write_decision(record)
        return {"record": record_id, "status": "proposed", "change": change,
                "noted": noted["record_id"] if noted else None,
                "path": path.relative_to(root).as_posix()}

    _run(ctx, "knowledge new", action)


@knowledge_group.command("list")
@click.option("--status", "status_filter", default=None,
              type=click.Choice(["proposed", "ratified", "superseded", "retired"]))
@click.pass_context
def list_records(ctx: click.Context, status_filter: str | None) -> None:
    """List knowledge records with status, authority and applicability."""
    from keepsail.core.knowledge_records import records_in_workspace

    def action(root: Path) -> dict[str, Any]:
        found = records_in_workspace(root)
        return {"records_dir": found.records_dir, "errors": list(found.errors), "records": [
            {"id": r.id, "status": r.status, "authority": r.authority,
             "applies_to": r.applies_to,
             "recognition": (r.recognition or {}).get("decision")}
            for r in sorted(found.records.values(), key=lambda r: r.id)
            if status_filter is None or r.status == status_filter]}

    _run(ctx, "knowledge list", action)


@knowledge_group.command("bite-test")
@click.argument("record_id")
@click.pass_context
def bite_test_record(ctx: click.Context, record_id: str) -> None:
    """Run a record's executable check against the tree and its counterexample; writes nothing."""
    from keepsail.core.check_runner import bite_test
    from keepsail.core.knowledge_records import records_in_workspace

    def action(root: Path) -> dict[str, Any]:
        record = records_in_workspace(root).records.get(record_id)
        if record is None:
            raise KnowledgeError(f"unknown knowledge record {record_id!r}")
        if record.check is None:
            return {"record": record_id, "result": "no check (context-only)"}
        if record.counterexample is None:
            raise KnowledgeError(f"{record_id} has a check but no counterexample")
        verdict = bite_test(root, record.check, record.counterexample)
        if not verdict.ok:
            raise KnowledgeError(f"bite-test failed: {verdict.reason}")
        return {"record": record_id, "result": "bites", "detail": verdict.reason}

    _run(ctx, "knowledge bite-test", action)


@knowledge_group.command("recognize")
@click.argument("record_ids", nargs=-1, required=True)
@click.option("--decision", type=click.Choice(["ratify", "supersede", "retire", "reject"]),
              required=True)
@click.option("--by", "issuer", required=True, help="An issuer named by the trusted policy.")
@click.option("--process", "process_id", required=True,
              help="A recognition process named by the trusted policy.")
@click.option("--change", "change_id", required=True,
              help="The governing Change that carries this recognition; other Changes see it "
                   "after that Change merges into the trusted base.")
@click.option("--superseded-by", default=None, help="Successor record for --decision supersede.")
@click.option("--evidence", default=None,
              help="A recognized process's conclusion (JSON, - or file) instead of an "
                   "interactive confirmation.")
@click.option("--revisit-after", default=None,
              help="YYYY-MM-DD: when to re-check these records (sets revisit.after).")
@click.option("--revisit-when", default=None, help="The condition under which to re-check them.")
@click.pass_context
def recognize(ctx: click.Context, record_ids: tuple[str, ...], decision: str, issuer: str,
              process_id: str, change_id: str, superseded_by: str | None,
              evidence: str | None, revisit_after: str | None,
              revisit_when: str | None) -> None:
    """Recognize records: the only way a record gains, changes or loses authority.

    Without --evidence this needs an interactive terminal: the records and their
    changes are shown and the person confirms by typing a phrase. That
    confirmation is recorded as human_authorization. Agents must not run this.

    The same act closes the signals on the decided records: their signal files are
    deleted and a close-signals note in the --change trace names the closed facts.
    Re-ratifying an unchanged record is how the owner keeps it after a doubt.
    """
    from keepsail.core.approval import resolve_contract_base
    from keepsail.core.check_runner import bite_test
    from keepsail.core.decisions import authority_fields, write_decision
    from keepsail.core.knowledge_records import (
        apply_recognition,
        issuer_allowed,
        needs_human_authorization,
        records_at_commit,
        records_in_workspace,
    )

    def action(root: Path) -> dict[str, Any]:
        policy = _records_policy(root)
        if not issuer_allowed(policy, issuer, process_id):
            raise KnowledgeError(f"{issuer!r} via {process_id!r} is not a recognition issuer in "
                                 "the trusted knowledge-recognition policy", exit_code=2)
        current = records_in_workspace(root)
        if current.errors:
            raise KnowledgeError("knowledge records are malformed: " + "; ".join(current.errors))
        base = records_at_commit(root, resolve_contract_base(root)).records
        at = utc_now_iso()
        from keepsail.core.slug import validate_slug

        validate_slug(change_id)
        changed = apply_recognition(current.records, list(record_ids), decision, issuer=issuer,
                                    process=process_id, at=at, change_id=change_id,
                                    superseded_by=superseded_by)
        for record in changed:
            if decision == "ratify" and record.check is not None:
                if record.counterexample is None:
                    raise KnowledgeError(f"{record.id} has a check but no counterexample")
                verdict = bite_test(root, record.check, record.counterexample)
                if not verdict.ok:
                    raise KnowledgeError(f"{record.id}: bite-test failed: {verdict.reason}")
        needed = [r.id for r in changed if needs_human_authorization(base.get(r.id), r)]
        summary = []
        for record in changed:
            before = authority_fields(base[record.id]) if record.id in base else None
            after = authority_fields(record)
            summary.append({"id": record.id, "decision": decision,
                            "changed_fields": sorted(k for k in after
                                                     if before is None or before[k] != after[k])})
        if evidence is not None:
            from keepsail.core.knowledge import _evidence

            raw = {k: v for k, v in read_record(root, evidence).items() if k != "_input_digest"}
            # Same rules as any recognized conclusion: schema, recognized process and
            # issuer for the "recognition" kind, policy digest, original evidence.
            conclusion = _evidence(raw, policy)
            expected_subject = "knowledge-records:" + ",".join(sorted(record_ids))
            if (conclusion["kind"] != "recognition" or conclusion["decision"] != decision
                    or conclusion["subject_id"] != expected_subject
                    or conclusion["issuer"] != issuer
                    or conclusion["process"].get("id") != process_id):
                raise KnowledgeError(
                    "the conclusion must be a recognition of exactly these records "
                    f"(subject_id {expected_subject!r}), with this decision, issuer and process")
            auth = conclusion.get("human_authorization")
            if needed and (conclusion["authorization_effect"] != "requires-human-authorization"
                           or not isinstance(auth, dict)):
                raise KnowledgeError("these changes to effective constraints need a conclusion "
                                     "with human_authorization: " + ", ".join(needed))
            for record in changed:
                record.recognition["evidence"] = {  # type: ignore[index]
                    "evidence_id": conclusion["evidence_id"],
                    "process": conclusion["process"], "decision": conclusion["decision"]}
                if auth is not None:
                    record.recognition["human_authorization"] = {  # type: ignore[index]
                        "by": conclusion["issuer"], "at": at,
                        "statement": json.dumps(auth, ensure_ascii=False, sort_keys=True)}
        else:
            if not (is_terminal(sys.stdin) and is_terminal(sys.stdout)):
                raise KnowledgeError("recognize needs an interactive terminal (a person confirms "
                                     "it) or --evidence from a recognized process", exit_code=2)
            for record in changed:
                click.echo(f"--- {record.id}: {decision} (status {record.status}, "
                           f"authority {record.authority}, applies_to {record.applies_to})")
                click.echo(record.body)
            phrase = f"recognize {len(changed)}"
            typed = click.prompt(f"Type '{phrase}' to confirm", default="", show_default=False)
            if typed.strip() != phrase:
                raise KnowledgeError("not confirmed; nothing was written", exit_code=2)
            statement = (f"interactive confirmation '{phrase}' of {decision} for "
                         + ", ".join(
                             f"{s['id']} ({', '.join(s['changed_fields']) or 'no field change'})"
                                     for s in summary))
            for record in changed:
                record.recognition["human_authorization"] = {  # type: ignore[index]
                    "by": issuer, "at": at, "statement": statement}
        if revisit_after or revisit_when:
            from keepsail.core.decisions import validate_revisit

            if not revisit_after:
                raise KnowledgeError("--revisit-when needs --revisit-after")
            revisit = validate_revisit({"after": revisit_after,
                                        **({"when": revisit_when} if revisit_when else {})})
            for record in changed:
                record.revisit = revisit
        closing, view = _closing_signals(root, change_id, {r.id for r in changed})
        for record in changed:
            write_decision(record)
        closed = _close_signals(root, change_id, closing, log=view)
        return {"recognized": summary, "human_authorization_required": needed,
                "by": issuer, "process": process_id, **closed}

    _run(ctx, "knowledge recognize", action)


def _closing_signals(root: Path, change: str, decided: set[str],
                     ) -> tuple[dict[str, Any], ChangeLog]:
    """The signal files and trace facts a recognition of DECIDED closes (computed first,
    so an unknown Change refuses before any record is written), and the view of the
    Change they were computed on (the close-signals note is appended against it)."""
    from keepsail.core.knowledge_signals import signals_in_workspace

    paths = sorted(p for p, s in signals_in_workspace(root).signals.items()
                   if s.record in decided)
    log = changes.read(root, change)
    replay = read_inputs(log)
    facts: list[str] = []
    if change in replay.states:
        view = report(root, change, inputs=replay)
        facts = sorted(f["id"] for f in trace_facts(replay.ledger, change, view)
                       if f["needs_handling"] and f["record"] in decided)
    elif paths:
        raise KnowledgeError(f"Change {change} is not in this checkout's log, so the closing of "
                             f"{len(paths)} signal(s) cannot be recorded; recognize from the "
                             "checkout that runs that Change")
    return {"decided": sorted(decided), "paths": paths, "facts": facts}, log


def _close_signals(root: Path, change: str, closing: dict[str, Any], *,
                   log: ChangeLog | None = None) -> dict[str, Any]:
    from keepsail.core.knowledge_signals import delete_signals

    if not (closing["paths"] or closing["facts"]):
        return {"closed_signals": [], "closed_facts": []}
    note = _note(root, change, {"kind": "close-signals", "record_ids": closing["decided"],
                                "facts": closing["facts"], "signals": closing["paths"]},
                 prefix="close-signals", log=log)
    return {"closed_signals": delete_signals(root, closing["paths"]),
            "closed_facts": closing["facts"], "close_signals_note": note["record_id"]}


def _resolve_root(ctx: click.Context, sub: str) -> Path:
    try:
        return find_harness_root(Path(ctx.obj.get("workspace") or "."))
    except HarnessNotInitialized as e:
        click.echo(format_error(subcommand=sub, message=e.message, hint=e.hint), err=True)
        sys.exit(EXIT_NO_CONFIG)


@knowledge_group.command("check")
@click.option("--change", "change", default=None,
              help="Also check this Change's knowledge delivery obligations.")
@click.option("--paths", multiple=True,
              help="With --change: declared independent action paths (segment prefixes).")
@click.option("--changed", is_flag=True, help="Only run checks whose anchored files moved.")
@click.pass_context
def check_records(ctx: click.Context, change: str | None, paths: tuple[str, ...],
                  changed: bool) -> None:
    """Record conformance (anchors, text locks, executable checks; up=block(2), down=warn,
    record error=3) and, with --change, that Change's delivery and reconcile obligations.

    Honors the GLOBAL --json flag (ctx.obj["json"]) → frozen json_envelope shape.
    """
    if paths and change is None:
        raise click.UsageError("--paths needs --change")
    root = _resolve_root(ctx, "knowledge check")
    try:
        result = run_check(root)                   # pure layer, unchanged
    except NameNotUtf8 as exc:  # a file that cannot be read by its name is not passed over
        click.echo(format_error(subcommand="knowledge check", message=str(exc)), err=True)
        sys.exit(EXIT_VALIDATION)

    decisions, _ = load_decisions(root)
    violated = {v.id for v in result.integrity_violations}
    ratified_tier1 = [d for d in decisions
                      if d.status == "ratified" and d.check and d.id not in violated]
    to_run = ratified_tier1
    if changed:
        cf = changed_files(root)
        if cf is not None:                        # None -> not a git repo -> FULL (never under-run)
            include, exclude = load_source_scope(root)
            amap = scan_sentinel_locations(root, file_globs=include, keyword=ANCHOR_KEYWORD,
                                           exclude_globs=exclude + always_exclude(root))
            to_run = select_changed(ratified_tier1, amap, cf)
    check_failures = run_executable_checks(root, to_run) if not result.errors else []

    obligations: dict[str, Any] | None = None
    obligation_error: str | None = None
    if change is not None:
        try:
            obligations = check(root, change, paths=list(paths) or None,
                                inputs=changes.knowledge_inputs(root, change))
        except (KnowledgeError, ApprovalError, ValueError) as exc:
            obligation_error = str(exc)
            obligations = getattr(exc, "data", None) or {}

    hard = len(ratified_tier1)
    context = sum(1 for d in decisions if d.status == "ratified" and not d.check)

    status: Status
    if result.errors:
        exit_code, status = EXIT_NO_CONFIG, "fail"
    elif result.integrity_violations or check_failures or result.dangling_up or obligation_error:
        exit_code, status = EXIT_VALIDATION, "fail"
    elif result.dangling_down or result.unhashed_ratified or result.legacy_stamped:
        exit_code, status = EXIT_OK, "warning"
    else:
        exit_code, status = EXIT_OK, "pass"

    if ctx.obj.get("json"):
        click.echo(
            json_envelope(
                command="knowledge check",
                status=status,
                exit_code=exit_code,
                data={
                    "dangling_up": [
                        {"id": d.id, "file": d.file, "line": d.line}
                        for d in result.dangling_up
                    ],
                    "dangling_down": list(result.dangling_down),
                    "integrity_violations": [
                        {"id": v.id, "file": v.file}
                        for v in result.integrity_violations
                    ],
                    "unhashed_ratified": list(result.unhashed_ratified),
                    "check_failures": [
                        {"id": f.id, "exit_code": f.exit_code, "detail": f.detail}
                        for f in check_failures
                    ],
                    "legacy_stamped": list(result.legacy_stamped),
                    "hard_context": {"hard": hard, "context": context},
                    "obligations": obligations,
                    "obligation_error": obligation_error,
                },
                errors=[
                    {"code": e.kind, "message": e.detail, "file": e.file}
                    for e in result.errors
                ],
            )
        )
    else:
        for e in result.errors:
            click.echo(f"ERROR [{e.kind}] {e.file}: {e.detail}", err=True)
        for v in result.integrity_violations:
            click.echo(
                f"INTEGRITY-LOCK {v.file} @knowledge:{v.id} "
                f"(ratified body changed without re-ratification → re-ratify)",
                err=True,
            )
        for f in check_failures:
            click.echo(f"CHECK-FAILED @knowledge:{f.id} (exit {f.exit_code}: {f.detail})",
                       err=True)
        for did in result.unhashed_ratified:
            click.echo(f"warning: {did} ratified before text-lock (no hash; "
                       f"re-ratify to lock)")
        for d in result.dangling_up:
            click.echo(
                f"DANGLING-UP {d.file}:{d.line} @knowledge:{d.id} (no ratified decision)",
                err=True,
            )
        for did in result.dangling_down:
            click.echo(f"warning: dangling-down {did} (ratified, no code anchor)")
        for did in result.legacy_stamped:
            click.echo(f"warning: {did} still carries retired reconcile stamps "
                       f"(reconciled_* / last_betray*); they are ignored — remove them")
        if obligation_error:
            click.echo(f"OBLIGATIONS {change}: {obligation_error}", err=True)
        elif obligations is not None:
            click.echo(f"obligations {change}: met")
        ratio = f" ({round(100 * hard / (hard + context))}% hard)" if hard + context else ""
        click.echo(f"hard:context = {hard}:{context}{ratio}")
        if status == "pass":
            click.echo("knowledge check: clean")
    sys.exit(exit_code)
