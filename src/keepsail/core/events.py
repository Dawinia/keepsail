"""Event dataclasses + JSON serialization for keepsail.

Per lifecycle-event-model §2 (events.jsonl format) + §3 (5 core + 18 extension
event types). Events are the single source of truth; state.yaml is derived.

Public surface:
- CORE_EVENT_TYPES / EXTENSION_EVENT_TYPES / KNOWN_EVENT_TYPES — frozensets
- Actor + Event dataclasses (frozen — events are immutable per Axiom 7)
- parse_event_line / serialize_event — JSON ↔ Event with schema validation
- EventSchemaError — raised by parse_event_line on validation failure
"""

import json
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

# Per lifecycle-event-model §3.1-3.5: 5 core lifecycle events
CORE_EVENT_TYPES: frozenset[str] = frozenset(
    {
        "intent_declared",
        "plan_ready",
        "implementation_started",
        "implementation_complete",
        "merged",
    }
)

# Per lifecycle-event-model §3.6: extension events (sensor-emitted /
# user-initiated / system-detected / sensor lifecycle)
# Each Change's own knowledge trace (records themselves live in Git).
KNOWLEDGE_EVENT_TYPES = frozenset(
    {
        "knowledge_supplied",
        "knowledge_noted",
        "knowledge_concluded",
    }
)
# The former ledger-wide knowledge protocol. Retained in existing logs, read by
# nothing, never written again; their meaning lives in committed attestations.
HISTORICAL_KNOWLEDGE_EVENT_TYPES = frozenset(
    {
        "knowledge_proposed",
        "knowledge_imported",
        "knowledge_delivered",
        "knowledge_recorded",
        "knowledge_operation_v2",
        "knowledge_checkpointed",
    }
)

_ALL_KNOWLEDGE: frozenset[str] = KNOWLEDGE_EVENT_TYPES | HISTORICAL_KNOWLEDGE_EVENT_TYPES
EXTENSION_EVENT_TYPES: frozenset[str] = _ALL_KNOWLEDGE | frozenset(
    {
        # sensor-emitted (state-changing)
        "plan_approved",
        "plan_rejected",
        "verification_passed",
        "verification_failed",
        "code_review_passed",
        "code_review_failed",
        "code_review_not_required",
        "review_verdict_recorded",
        "review_round_started",
        "review_result_imported",
        "review_run_failed",
        "review_round_closed",
        "review_round_authorized",
        "scope_drift_detected",
        # user-initiated
        "intent_redeclared",
        "intent_abandoned",
        "plan_redeclared",
        "implementation_restarted",
        "implementation_invalidated",
        # system-detected
        "implementation_withdrawn",
        "merged_reverted",
        "pr_opened",
        # sensor lifecycle (added by SensorDispatcher on timeout / crash)
        "sensor_timeout_exceeded",
        "sensor_crashed",
        # gate-bypass disclosure (state-preserving audit signals)
        "gate_bypassed",
        "gate_bypass_disclosed",
        # round-budget brake (state-preserving: hitting the budget is a legitimate,
        # human-authorized act — it must be VISIBLE, not forbidden)
        "review_budget_exceeded",
        # New-contract external evidence and implementation accounting.  These are
        # informational by themselves; the accompanying milestone is still gated
        # by the shared approval predicates.
        "review_evidence_imported",
        "implementation_recorded",
        "plan_revision_submitted",
        "plan_withdrawn",
        "policy_authorization_imported",
        "policy_change_accepted",
        "historical_change_recovered",
    }
)

KNOWN_EVENT_TYPES: frozenset[str] = CORE_EVENT_TYPES | EXTENSION_EVENT_TYPES

ActorType = Literal["human", "agent", "adapter", "sensor", "ci"]
Framework = Literal["openspec", "spec-kit", "superpowers", "plain"]

_VALID_ACTOR_TYPES: frozenset[str] = frozenset({"human", "agent", "adapter", "sensor", "ci"})
_VALID_FRAMEWORKS: frozenset[str] = frozenset({"openspec", "spec-kit", "superpowers", "plain"})
_REQUIRED_FIELDS: frozenset[str] = frozenset(
    {
        "event_id",
        "type",
        "change_id",
        "timestamp",
        "actor",
        "framework",
    }
)


class EventSchemaError(ValueError):
    """Raised when an events.jsonl line fails schema validation.

    Emit-time (CLI / adapter writes) MUST treat this strictly (reject); reducer-time
    replays MUST treat this tolerantly (warn + skip) per lifecycle §3.8.1 layered
    validation.
    """


@dataclass(frozen=True)
class Actor:
    """Who/what emitted an event. Frozen — events are immutable (Axiom 7)."""

    type: ActorType
    identifier: str


# @knowledge:d-events-per-change-append-only
@dataclass(frozen=True)
class Event:
    """A single event in events.jsonl. Frozen — events are immutable.

    Fields:
        event_id: ULID-prefixed unique id (see ulid.new_event_id)
        type: a known event type (CORE or EXTENSION). parse_event_line does NOT
            validate this against KNOWN_EVENT_TYPES — unknown types are accepted
            at parse time per lifecycle §3.8.1 layered-validation (reducer skips them).
        change_id: slug identifying the change this event belongs to
        timestamp: ISO 8601 UTC (e.g., "2026-05-27T10:00:00Z")
        actor: who emitted (human/agent/adapter/sensor/ci + identifier)
        framework: which spec-framework context (openspec/spec-kit/superpowers/plain)
        framework_state: optional opaque adapter-specific state
        payload: type-specific fields (per §3.1-3.6)
    """

    event_id: str
    type: str
    change_id: str
    timestamp: str
    actor: Actor
    framework: Framework
    framework_state: dict[str, Any] | None = None
    payload: dict[str, Any] = field(default_factory=dict)


def parse_event_line(line: str) -> Event:
    """Parse one JSON line from events.jsonl into an Event.

    This validator checks SHAPE (required fields present + actor.type / framework in
    enum) but NOT SEMANTICS (payload schema per event type / timestamp ISO format /
    event.type ∈ KNOWN_EVENT_TYPES). Semantic checks belong in:
    - emit_validation (Task 1.5) for emit-time strict rejection
    - reducer (Task 1.6) for reducer-time tolerant warn + skip

    Strict at emit-time; reducer-time callers should catch EventSchemaError and
    `log.warning + skip` per layered-validation rules (§3.8.1).

    Raises:
        EventSchemaError: on JSON parse failure, missing required fields,
            invalid actor.type, or invalid framework.
    """
    try:
        obj = json.loads(line)
    except json.JSONDecodeError as e:
        raise EventSchemaError(f"invalid JSON: {e}") from e
    return _event_from_object(obj)


def _event_from_object(obj: Any) -> Event:
    """The same shape predicate for callers that already decoded a record."""
    if not isinstance(obj, dict):
        raise EventSchemaError(f"event must be a JSON object, got {type(obj).__name__}")
    missing = _REQUIRED_FIELDS - obj.keys()
    if missing:
        raise EventSchemaError(f"missing required fields: {sorted(missing)}")
    if not obj["event_id"]:
        raise EventSchemaError("event_id must be non-empty")
    if not obj["change_id"]:
        raise EventSchemaError("change_id must be non-empty")
    if not isinstance(obj["timestamp"], str):
        # SHAPE not semantics: str-ness only (ISO validity stays a reducer/emit
        # concern). A non-str value would crash tolerant readers' string ops —
        # e.g. the reducer drift check — instead of the warn+skip they promise.
        # "" stays legal: the dispatcher stamps blank timestamps post-hoc.
        raise EventSchemaError(f"timestamp must be a string, got {type(obj['timestamp']).__name__}")
    actor_raw = obj["actor"]
    if not isinstance(actor_raw, dict):
        raise EventSchemaError("actor must be an object with 'type' and 'identifier'")
    if actor_raw.get("type") not in _VALID_ACTOR_TYPES:
        raise EventSchemaError(
            f"actor.type must be one of {sorted(_VALID_ACTOR_TYPES)}, got {actor_raw.get('type')!r}"
        )
    if "identifier" not in actor_raw:
        raise EventSchemaError("actor.identifier is required")
    if obj["framework"] not in _VALID_FRAMEWORKS:
        raise EventSchemaError(
            f"framework must be one of {sorted(_VALID_FRAMEWORKS)}, got {obj['framework']!r}"
        )
    return Event(
        event_id=obj["event_id"],
        type=obj["type"],
        change_id=obj["change_id"],
        timestamp=obj["timestamp"],
        actor=Actor(type=actor_raw["type"], identifier=actor_raw["identifier"]),
        framework=obj["framework"],
        framework_state=obj.get("framework_state"),
        payload=obj.get("payload") or {},
    )


def serialize_event(event: Event) -> str:
    """Render an Event as one compact JSON line for events.jsonl.

    Per §2 format requirement: single line, no trailing newline (caller appends).
    Compact separators (no space after `:` or `,`) for space efficiency.
    """
    return json.dumps(asdict(event), separators=(",", ":"), sort_keys=False)


def effective_event_lines(lines: Iterable[str]) -> Iterator[str]:
    """One offline lifecycle view; physical knowledge-prefix hashing is unchanged.

    Malformed legacy lines retain existing caller-specific tolerance. A malformed
    recovery envelope fails closed rather than exposing partial restored authority.
    """
    history: dict[str, list[str]] = {}
    identifiers: set[str] = set()
    for physical_line in lines:
        line = physical_line.rstrip("\r\n")
        try:
            raw = json.loads(line)
        except (ValueError, TypeError):
            raw = None
        if isinstance(raw, dict) and raw.get("schema_version") == "completion-transaction/v1":
            from keepsail.core.completion_transaction import decode_completion

            pair = decode_completion(physical_line.encode("utf-8"))
            if any(completed.event_id in identifiers for completed in pair):
                raise EventSchemaError("completion transaction has a conflicting event ID")
            for completed in pair:
                identifiers.add(completed.event_id)
                expanded = serialize_event(completed)
                history.setdefault(completed.change_id, []).append(expanded)
                yield expanded
            continue
        if isinstance(raw, dict) and raw.get("schema_version") == "attestation/v2":
            from keepsail.core.attestation_format import expand_attestation

            def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
                value: dict[str, Any] = {}
                for key, item in pairs:
                    if key in value:
                        raise EventSchemaError(f"duplicate compact attestation key: {key}")
                    value[key] = item
                return value

            raw = json.loads(line, object_pairs_hook=unique_object)
            for expanded in expand_attestation(raw):
                event = parse_event_line(expanded)
                if event.event_id in identifiers:
                    raise EventSchemaError("compact attestation has a conflicting derived event ID")
                identifiers.add(event.event_id)
                history.setdefault(event.change_id, []).append(expanded)
                yield expanded
            continue
        if isinstance(raw, dict) and str(raw.get("schema_version", "")).startswith("attestation/"):
            raise EventSchemaError("unsupported attestation format")
        try:
            event = _event_from_object(raw)
        except EventSchemaError:
            yield line
            continue
        if event.type == "code_review_not_required":
            raise EventSchemaError("no-review completion requires a completion transaction")
        if event.type != "historical_change_recovered":
            history.setdefault(event.change_id, []).append(line)
            identifiers.add(event.event_id)
            yield line
            continue
        from keepsail.core.recovery import (
            retained_history,
            strict_events,
            validate_recovery_record,
        )

        record = line if line.endswith("\n") else line + "\n"
        event = validate_recovery_record(record.encode("utf-8"))
        restored_events = retained_history(event.payload, event.change_id)
        source = strict_events(event.payload["source_text"], event.change_id)
        expected = [serialize_event(e) for e in source[:event.payload["prefix_count"]]]
        preceding = [serialize_event(parse_event_line(raw))
                     for raw in history.get(event.change_id, [])]
        if preceding != expected:
            raise EventSchemaError("recovery envelope does not extend its exact source prefix")
        source_ids = {e.event_id for e in source}
        restored_ids = {e.event_id for e in restored_events}
        if (event.event_id in identifiers | source_ids | restored_ids or
                any(e.event_id in identifiers for e in restored_events)):
            raise EventSchemaError("recovery envelope has a conflicting event ID")
        identifiers.add(event.event_id)
        for restored in restored_events:
            history.setdefault(event.change_id, []).append(serialize_event(restored))
            identifiers.add(restored.event_id)
            yield serialize_event(restored)
