"""Knowledge operations shared by the command line and the hooks."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from keepsail.core.clock import utc_now_iso
from keepsail.core.emit_validation import EmitPreconditionError
from keepsail.core.events import Actor, Event
from keepsail.core.knowledge import (
    PROTOCOL,
    SUPPLY_EVENT,
    KnowledgeError,
    _inputs_from_log,
    change_revision,
    delivery_is_current,
    load_ledger,
    load_policy,
    prepare,
    read_inputs,
    report,
)
from keepsail.core.ulid import new_event_id
from keepsail.store import changes
from keepsail.store.changes import ChangeLog


def submit_logged(root: Path, event_type: str, request: dict[str, Any], *,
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
    result, after = submit_logged(root, SUPPLY_EVENT, request, log=log)
    current = report(root, change, scope=scope, inputs=read_inputs(after))
    result["stale"] = not delivery_is_current(result, current)
    result["missing_observations"] = ["recipient-acquisition", "understanding", "compliance"]
    result["limits"] = ["explicit-rules-only", "single-repository"]
    return result, after
