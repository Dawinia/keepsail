"""Per-Change report facts kept in each Change's derived summary (plan C1.2).

`keepsail report` is a listing command: it must not read every Change log. When
a Change log is (re)folded into its summary.json (`keepsail.store`), its report
summary is computed here from that log alone: the per-event facts
`engineering.value_report` uses (timestamps, finding ids and dispositions,
review cost rows, authorizations, reopens, bypass/disclosure order, skips and
no-review decisions), keyed by (change_id, event_id), plus the latest owner
acceptance of a risk-boundary change. The report rebuilds lightweight events
from these facts and computes exactly what it computed from the full log.
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any, cast

from keepsail.core.events import (
    Actor,
    ActorType,
    Event,
    EventSchemaError,
    effective_event_lines,
    parse_event_line,
)

REPORT_SUMMARY_VERSION = "report-summary/v1"

_ACCEPTANCE_EVENT = "policy_change_accepted"  # core.risk_boundary.ACCEPTANCE_EVENT
_RUN_KEYS = ("run_id", "source", "usage", "reported_cost_usd")
_RESULT_KEYS = ("reviewer", "round_id", "verdict", "receipt", *_RUN_KEYS)
_EVIDENCE_KEYS = ("evidence_id", "process", "usage", "kind", "decision", "reported_cost_usd",
                  "subject_id", "issuer", "supersedes")
# Event types whose facts the report uses, and the payload keys it reads.
_PAYLOAD_KEYS: dict[str, tuple[str, ...]] = {
    "review_result_imported": _RESULT_KEYS,
    "review_run_failed": _RESULT_KEYS,
    "code_review_failed": ("verdict",),
    "review_round_started": ("round_id", "reviewer", "runs"),
    "review_round_closed": ("round_id", "outcome"),
    "review_evidence_imported": ("evidence", "historical_only"),
    "review_budget_exceeded": ("reviewer", "attempted_round"),
    "review_round_authorized": ("reviewer", "reason"),
    "implementation_invalidated": ("reason",),
    "gate_bypassed": (),
    "gate_bypass_disclosed": (),
    "plan_approved": ("skipped",),
    "code_review_passed": ("skipped",),
}


def read_log_events(lines: Iterable[str]) -> list[Event]:
    """Parse effective event lines tolerantly (skip malformed) and drop replays.

    A replayed import (same run / evidence / round identity) counts once. Every
    identity includes the change_id: event ids are unique within one Change's
    log only (plan C1.3).
    """
    out: list[Event] = []
    seen: set[tuple[str, ...]] = set()
    for line in lines:
        if not line.strip():
            continue
        try:
            event = parse_event_line(line)
        except EventSchemaError:
            continue
        keys = [(event.change_id, "event", event.event_id)]
        payload = event.payload or {}
        identity = None
        if event.type in {"review_result_imported", "review_run_failed"}:
            receipt = payload.get("receipt")
            identity = payload.get("run_id") or (
                receipt.get("run_id") if isinstance(receipt, dict) else None
            )
        elif event.type == "review_evidence_imported":
            evidence = payload.get("evidence")
            identity = evidence.get("evidence_id") if isinstance(evidence, dict) else None
        elif event.type in {"review_round_started", "review_round_closed"}:
            identity = payload.get("round_id")
            if event.type == "review_round_closed" and isinstance(identity, str):
                identity += ":" + str(payload.get("outcome"))
        if isinstance(identity, str) and identity:
            keys.append((event.change_id, event.type, identity))
        if any(key in seen for key in keys):
            continue
        seen.update(keys)
        out.append(event)
    return out


def _pick(value: dict[str, Any], keys: Iterable[str]) -> dict[str, Any]:
    return {key: value[key] for key in keys if key in value}


def _verdict(value: object) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    out: dict[str, Any] = {}
    if "findings" in value:
        findings = value["findings"]
        # Only the count and each finding's id are read.
        out["findings"] = ([(_pick(item, ("id",)) if isinstance(item, dict) else None)
                            for item in findings] if isinstance(findings, list) else None)
    if "prior_findings" in value:
        prior = value["prior_findings"]
        out["prior_findings"] = ([_pick(item, ("id", "disposition")) for item in prior
                                  if isinstance(item, dict)] if isinstance(prior, list)
                                 else None)
    return out


def _run(value: dict[str, Any]) -> dict[str, Any]:
    out = _pick(value, _RUN_KEYS)
    if "receipt" in value:
        receipt = value["receipt"]
        out["receipt"] = _pick(receipt, _RUN_KEYS) if isinstance(receipt, dict) else None
    if "verdict" in value:
        verdict = _verdict(value["verdict"])
        if verdict is not None:
            out["verdict"] = verdict
    return out


def _facts(event: Event) -> dict[str, Any]:
    payload = event.payload if isinstance(event.payload, dict) else {}
    kind = event.type
    if kind == "code_review_not_required":
        kept = dict(payload)  # rendered whole by the report
    elif kind in {"review_result_imported", "review_run_failed"}:
        kept = {**_pick(payload, ("reviewer", "round_id")), **_run(payload)}
    elif kind == "code_review_failed":
        verdict = _verdict(payload.get("verdict"))
        kept = {} if verdict is None else {"verdict": verdict}
    elif kind == "review_round_started":
        kept = _pick(payload, ("round_id", "reviewer"))
        runs = payload.get("runs")
        if isinstance(runs, list):
            kept["runs"] = [_run(run) for run in runs
                            if isinstance(run, dict) and isinstance(run.get("run_id"), str)]
    elif kind == "review_evidence_imported":
        kept = _pick(payload, ("historical_only",))
        evidence = payload.get("evidence")
        if isinstance(evidence, dict):
            kept["evidence"] = _pick(evidence, _EVIDENCE_KEYS)
            process = evidence.get("process")
            if isinstance(process, dict):
                kept["evidence"]["process"] = _pick(process, ("id", "version"))
    else:
        kept = _pick(payload, _PAYLOAD_KEYS[kind])
    return {"id": event.event_id, "type": kind, "ts": event.timestamp,
            "actor": [event.actor.type, event.actor.identifier], "payload": kept}


def _is_reported(event: Event) -> bool:
    if event.type in {"plan_approved", "code_review_passed"}:
        return isinstance(event.payload, dict) and event.payload.get("skipped") is True
    return event.type in _PAYLOAD_KEYS or event.type == "code_review_not_required"


def report_summary(lines: Iterable[str], change_id: str) -> dict[str, Any]:
    """The report summary of one Change log (raw lines), whose Change is `change_id`.

    Every event of the log counts, as when the report read the log itself; an
    event naming another Change (only possible by hand) keeps its change_id.
    """
    summary: dict[str, Any] = {"version": REPORT_SUMMARY_VERSION, "events": [],
                               "other_ts": [], "acceptance": None}
    other_seen: set[tuple[str, str]] = set()
    for event in read_log_events(effective_event_lines(lines)):
        if _is_reported(event):
            facts = _facts(event)
            if event.change_id != change_id:
                facts["change_id"] = event.change_id
            summary["events"].append(facts)
        elif (event.change_id, event.timestamp) not in other_seen:
            other_seen.add((event.change_id, event.timestamp))
            summary["other_ts"].append(event.timestamp if event.change_id == change_id
                                       else [event.change_id, event.timestamp])
        if event.type == _ACCEPTANCE_EVENT and event.change_id == change_id:
            summary["acceptance"] = {
                "event_id": event.event_id,
                "actor": {"type": event.actor.type, "identifier": event.actor.identifier},
                "ts": event.timestamp, "payload": event.payload}
    return summary


def summary_events(change_id: str, summary: object
                   ) -> tuple[list[Event], list[tuple[str, str]]]:
    """(events rebuilt from a report summary, (change_id, timestamp) of its other events).

    A summary of another shape yields nothing (the index is rebuilt by
    `keepsail state rebuild`)."""
    if not isinstance(summary, dict) or summary.get("version") != REPORT_SUMMARY_VERSION:
        return [], []
    events: list[Event] = []
    for item in summary.get("events") or []:
        if not isinstance(item, dict):
            continue
        actor = item.get("actor")
        actor_type, identifier = (actor if isinstance(actor, list) and len(actor) == 2
                                  else ("human", "unknown"))
        payload = item.get("payload")
        events.append(Event(
            event_id=str(item.get("id")), type=str(item.get("type")),
            change_id=str(item.get("change_id", change_id)),
            timestamp=str(item.get("ts")),
            actor=Actor(type=cast(ActorType, actor_type), identifier=str(identifier)),
            framework="plain", payload=payload if isinstance(payload, dict) else {}))
    other: list[tuple[str, str]] = []
    for item in summary.get("other_ts") or []:
        if isinstance(item, list) and len(item) == 2:
            other.append((str(item[0]), str(item[1])))
        else:
            other.append((change_id, str(item)))
    return events, other
