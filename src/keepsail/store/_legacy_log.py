"""A private, frozen copy of the previous release's reader of `.harness/events.jsonl`.

Used only by core/log_switch.py for the one-time switch decision (plan
docs/plans/2026-12-06-delivery-cost-from-axioms.md C1.4). The former single log
legitimately holds lines the current reader no longer accepts: compact
`attestation/v2` lifecycle snapshots and `historical_change_recovered`
envelopes. The decision must fold that log exactly as the previous release
(commit 24179fa) did, so this module keeps that release's expansion, recovery
validation, transition table and reducer, unchanged except for local names.

Frozen: never extend or "fix" this module to follow the current lifecycle; it
describes how the former log was read. A line the former reader could not read
raises here, and the switch refuses.
"""
from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Iterable, Iterator
from copy import deepcopy
from dataclasses import asdict, dataclass
from hashlib import sha256
from typing import Any

from keepsail.core.approval import (
    authorizing_event,
    has_unresolved_candidate,
    validate_approval,
    validate_implementation_assessment,
    validate_retained_lineage,
)
from keepsail.core.canonical_record import ApprovalError, canonical_json, digest_record
from keepsail.core.completion_transaction import decode_completion
from keepsail.core.emit_validation import EmitPreconditionError
from keepsail.core.events import (
    HISTORICAL_KNOWLEDGE_EVENT_TYPES,
    KNOWLEDGE_EVENT_TYPES,
    KNOWN_EVENT_TYPES,
    Actor,
    Event,
    EventSchemaError,
    _event_from_object,
    parse_event_line,
    serialize_event,
)
from keepsail.core.parse_ts import parse_ts
from keepsail.core.recognition import (
    RECOGNITION_VERSION,
    Recognition,
    evidence_is_recognized,
    recognition_policy_digest,
)
from keepsail.core.record_lines import record_lines
from keepsail.core.review_evidence import (
    evidence_digest,
    resolve_review_reference,
    validate_evidence,
    validate_evidence_supersession,
)
from keepsail.core.scope_match import GitScopeError
from keepsail.core.state import TERMINAL_STATES, ChangeState
from keepsail.core.subjects import missing_coverage, validate_code_subject, validate_plan_subject

__all__ = ["legacy_states"]

log = logging.getLogger("keepsail.legacy_log")

RECOVERY_EVENT = "historical_change_recovered"
PROTOCOL = "historical-merge-recovery/v1"
_KNOWN: frozenset[str] = KNOWN_EVENT_TYPES | frozenset({RECOVERY_EVENT})
_INVALID = "__INVALID__"
CLOCK_DRIFT_WARN_THRESHOLD_S = 60


def legacy_states(text: str) -> dict[str, ChangeState]:
    """Fold the former log as the previous release did; raise on what it could not read.

    Strict: a line that does not parse as an event could hold an unfinished
    Change, so it raises instead of being skipped.
    """
    lines = list(_effective_lines(record_lines(text, keepends=True)))
    for number, line in enumerate(lines, start=1):
        if line.strip():
            try:
                parse_event_line(line)
            except Exception as exc:
                raise ValueError(f"line {number}: {exc}") from exc
    return dict(_fold(lines, _effective=True))


@dataclass
class _LegacyState(ChangeState):
    """The previous release's ChangeState, which also carried the current verification."""

    current_verification: dict[str, Any] | None = None


# --- transition table (previous release core/transitions.py) ---------------------

_KNOWLEDGE: frozenset[str] = KNOWLEDGE_EVENT_TYPES | HISTORICAL_KNOWLEDGE_EVENT_TYPES
_INFORMATIONAL: frozenset[str] = _KNOWLEDGE | frozenset(
    {
        "verification_passed",
        "verification_failed",
        "scope_drift_detected",
        "merged_reverted",
        "pr_opened",
        "sensor_timeout_exceeded",
        "sensor_crashed",
        "gate_bypassed",
        "gate_bypass_disclosed",
        "review_round_started",
        "review_result_imported",
        "review_run_failed",
        "review_round_closed",
        "review_round_authorized",
        "review_budget_exceeded",
        "review_evidence_imported",
        "implementation_recorded",
        "plan_revision_submitted",
        "plan_withdrawn",
        "policy_authorization_imported",
        "policy_change_accepted",
    }
)

# Per spec §3.7 Reachability table — explicit (current_state, event_type) -> target.
# Order: happy path → reject/restart loops → terminal.
_TRANSITIONS: dict[tuple[str, str], str] = {
    # === Happy path ===
    ("INTENT_DECLARED", "plan_ready"): "AWAITING_PLAN_REVIEW",
    ("AWAITING_PLAN_REVIEW", "plan_approved"): "PLAN_APPROVED",
    ("AWAITING_PLAN_REVIEW", "plan_rejected"): "PLAN_REJECTED",
    ("AWAITING_PLAN_REVIEW", "review_verdict_recorded"): "AWAITING_PLAN_REVIEW",
    # A new approved plan candidate replaces the effective approval while work
    # is already underway.  The shared emit validator requires the candidate
    # and approval references; the transition table only describes the state
    # effect.
    ("IMPLEMENTATION_IN_PROGRESS", "plan_approved"): "IMPLEMENTATION_IN_PROGRESS",
    ("AWAITING_CODE_REVIEW", "plan_approved"): "IMPLEMENTATION_IN_PROGRESS",
    ("CODE_REVIEW_REJECTED", "plan_approved"): "IMPLEMENTATION_IN_PROGRESS",
    ("READY_TO_MERGE", "plan_approved"): "IMPLEMENTATION_IN_PROGRESS",
    ("IMPLEMENTATION_IN_PROGRESS", "plan_rejected"): "IMPLEMENTATION_IN_PROGRESS",
    ("AWAITING_CODE_REVIEW", "plan_rejected"): "AWAITING_CODE_REVIEW",
    ("CODE_REVIEW_REJECTED", "plan_rejected"): "CODE_REVIEW_REJECTED",
    ("READY_TO_MERGE", "plan_rejected"): "READY_TO_MERGE",
    ("PLAN_REJECTED", "plan_ready"): "AWAITING_PLAN_REVIEW",  # revise + resubmit
    ("PLAN_APPROVED", "implementation_started"): "IMPLEMENTATION_IN_PROGRESS",
    ("IMPLEMENTATION_IN_PROGRESS", "implementation_complete"): "AWAITING_CODE_REVIEW",
    ("AWAITING_CODE_REVIEW", "code_review_passed"): "READY_TO_MERGE",
    ("AWAITING_CODE_REVIEW", "code_review_not_required"): "READY_TO_MERGE",
    ("AWAITING_CODE_REVIEW", "code_review_failed"): "CODE_REVIEW_REJECTED",
    ("AWAITING_CODE_REVIEW", "review_verdict_recorded"): "AWAITING_CODE_REVIEW",
    # Per §3.4 implementation_complete is single-fire; §3.7 line 438: user re-submits
    # by re-running code-reviewer which emits new code_review_passed/failed.
    ("CODE_REVIEW_REJECTED", "code_review_passed"): "READY_TO_MERGE",
    ("CODE_REVIEW_REJECTED", "code_review_failed"): "CODE_REVIEW_REJECTED",
    ("CODE_REVIEW_REJECTED", "review_verdict_recorded"): "CODE_REVIEW_REJECTED",
    ("READY_TO_MERGE", "merged"): "ARCHIVED",
    # === Withdraw paths (§3.6) ===
    # NOTE: implementation_restarted / implementation_invalidated are universal
    # (`* → PLAN_APPROVED` / `* → IMPLEMENTATION_IN_PROGRESS` per §3.6 lines 373-374)
    # and handled in _target_state below, not in this per-state table.
    ("AWAITING_CODE_REVIEW", "implementation_withdrawn"): "READY_TO_MERGE",
    ("READY_TO_MERGE", "implementation_withdrawn"): "READY_TO_MERGE",
}


def _target_state(current: str | None, event_type: str) -> str:
    """Compute target state from current state + incoming event.

    Args:
        current: the current state (one of STATES) or None for "first event".
        event_type: the event type (CORE or EXTENSION).

    Returns:
        A state string from STATES on legal transition, or _INVALID sentinel.

    Semantics (per spec §3.7 + §3.6):
    - intent_declared: always legal; from None → INTENT_DECLARED; from existing
      state on the same change → keep current (re-emit = description update,
      not state reset). EXCEPT from ARCHIVED/ABANDONED terminal states, where
      it's _INVALID (terminal states do not accept new intent_declared).
    - intent_redeclared / plan_redeclared: legal from any non-terminal active
      state → resets to INTENT_DECLARED.
    - intent_abandoned: legal from any active state → ABANDONED.
    - implementation_restarted / implementation_invalidated: per §3.6 lines
      373-374, legal from any non-terminal active state → PLAN_APPROVED /
      IMPLEMENTATION_IN_PROGRESS respectively.
    - Informational events (verification_passed/failed, scope_drift_detected,
      pr_opened, merged_reverted, sensor_*): never change state.
    - Explicit transitions: looked up in the table.
    - Anything else: _INVALID.
    """
    # Initial state
    if event_type == "intent_declared":
        if current is None:
            return "INTENT_DECLARED"
        if current in ("ARCHIVED", "ABANDONED"):
            # Terminal states: re-declaration via intent_redeclared/plan_redeclared,
            # not bare intent_declared (which is treated as "update description" elsewhere).
            return _INVALID
        return current  # re-emit on active state = description update, no transition

    if current is None:
        # Any non-intent_declared event with no prior state = illegal
        return _INVALID

    # Terminal states block all further transitions (only intent_declared on terminal
    # was caught above and rejected). Even universal events (restart/invalidate/
    # redeclared/abandoned) are blocked once a change is ARCHIVED or ABANDONED.
    if current in TERMINAL_STATES:
        return _INVALID

    # Informational events: state unchanged
    if event_type in _INFORMATIONAL:
        return current

    # Universal re-declarations (any active state -> reset)
    if event_type in ("intent_redeclared", "plan_redeclared"):
        return "INTENT_DECLARED"

    if event_type == "intent_abandoned":
        return "ABANDONED"

    # Universal restart / invalidate (§3.6 lines 373-374: `* → ...`)
    if event_type == "implementation_restarted":
        return "PLAN_APPROVED"
    if event_type == "implementation_invalidated":
        return "IMPLEMENTATION_IN_PROGRESS"

    # Explicit transition table
    if (current, event_type) in _TRANSITIONS:
        return _TRANSITIONS[(current, event_type)]

    return _INVALID


# --- reducer (previous release core/reducer.py) ----------------------------------

def _fold(lines: list[str], *, _effective: bool = False) -> dict[str, _LegacyState]:
    """Full-rebuild reducer: replay events.jsonl → per-change state map.

    Returns an empty dict if `events_file` does not exist (first-run case).

    Tolerance rules:
    - Malformed JSON / missing required fields → log.warning + skip line
    - Malformed legacy last lines are skipped. A completion transaction expands
      only after its complete newline-terminated envelope validates.
    - Unknown event types → log.warning + skip (not counted in event_counts)
    - Illegal transitions (e.g. plan_ready before intent_declared) → log.warning,
      preserve current_state but still update last_event_* fields (audit trail).

    Append order = causal order. Timestamps are NOT used to reorder events;
    they're only consulted to emit a clock-drift warning when a later event
    has an earlier timestamp than the previous one for the same change_id.
    """
    state: dict[str, _LegacyState] = {}
    last_ts: dict[str, str] = {}
    raw_lines = lines if _effective else _effective_lines(lines)
    for line_num, line in enumerate(raw_lines, start=1):
        if not line.strip():
            continue
        try:
            ev = parse_event_line(line)
        except EventSchemaError as e:
            log.warning("line %d: malformed event (%s); skipping", line_num, e)
            continue

        cs = state.setdefault(ev.change_id, _LegacyState(change_id=ev.change_id))

        # clock drift detection (do not reorder; §3.8.3 — append order is causal truth).
        # Parse both timestamps via the shared core.parse_ts primitive to avoid
        # string-lex misfires across mixed ISO 8601 forms (Z vs +00:00, second vs
        # microsecond precision). Both must parse to compare; an unparseable side
        # means "no signal", NOT a drift warning. parse_ts normalizes to aware-UTC
        # so a mixed naive/aware pair compares without TypeError (the old inline
        # copy caught only ValueError and crashed on that comparison).
        prev_ts = last_ts.get(ev.change_id)
        if prev_ts:
            prev_dt = parse_ts(prev_ts)
            cur_dt = parse_ts(ev.timestamp)
            if prev_dt is not None and cur_dt is not None and cur_dt < prev_dt:
                drift = (prev_dt - cur_dt).total_seconds()
                if drift > CLOCK_DRIFT_WARN_THRESHOLD_S:
                    log.warning(
                        "events.jsonl line %d: timestamp drift %.1fs (append order preserved)",
                        line_num,
                        drift,
                    )
        last_ts[ev.change_id] = ev.timestamp

        # Invariant 5: only known event types count toward event_counts.
        if ev.type in _KNOWN:
            cs.event_counts[ev.type] = cs.event_counts.get(ev.type, 0) + 1
        else:
            log.warning("line %d: unknown event type %r; skipping", line_num, ev.type)
            continue

        # Pass current_state only if we've already seen events for this change.
        # The `if cs.last_event_id else None` gate distinguishes "brand-new change_id"
        # (None) from "active change in INTENT_DECLARED" — both look the same by
        # default value alone, but the transition table treats them differently.
        if ev.type == "code_review_failed" or (
            ev.type == "review_verdict_recorded"
            and (ev.payload or {}).get("reviewer") == "code-reviewer"
            and (ev.payload or {}).get("outcome") in {"reject", "rejected"}
        ):
            cs.no_review_decision = None
        target = _target_state(cs.current_state if cs.last_event_id else None, ev.type)
        if target == _INVALID:
            log.warning(
                "line %d: illegal transition %s --[%s]--> ? (preserving state)",
                line_num,
                cs.current_state,
                ev.type,
            )
            # Preserve current_state but still record last_event_* for audit.
            cs.last_event_id = ev.event_id
            cs.last_event_type = ev.type
            cs.last_event_at = ev.timestamp
            continue

        cs.current_state = target
        cs.last_event_id = ev.event_id
        cs.last_event_type = ev.type
        cs.last_event_at = ev.timestamp
        # Framework is a CHANGE-level attribute set at declaration. Downstream events
        # (plan_ready, intent_abandoned, sensor emissions) carry their actor's framework
        # default ("plain" for CLI / sensors with no framework context) which must NOT
        # clobber the user's original choice. intent_redeclared is the canonical channel
        # for switching frameworks mid-change.
        if ev.type in ("intent_declared", "intent_redeclared"):
            cs.framework = ev.framework

        # Payload field accumulation (subset of §3.8.4 — v0.1 scope).
        p = ev.payload or {}
        if ev.type == "intent_declared":
            cs.description = p.get("description", cs.description) or cs.description
        elif ev.type == "plan_ready":
            if "scope" in p:
                cs.scope = p["scope"]
            if "tier_hint" in p:
                cs.tier = p["tier_hint"]
            # ALWAYS replace (never merge): an empty re-submit revokes prior
            # authorization. Trusted only as a list of str — a mapping / non-str
            # must not smuggle a path into the gate carve-out.
            cs.plan_artifacts = _valid_artifacts(p.get("plan_artifacts"))
            subject = p.get("plan_subject")
            if isinstance(subject, dict):
                try:
                    validated = validate_plan_subject(subject, change_id=ev.change_id)
                except ValueError:
                    log.warning("line %d: invalid plan subject; ignoring payload", line_num)
                else:
                    cs.pending_revision = {
                        "candidate_id": validated["subject_id"],
                        "subject": validated,
                        "status": "pending",
                        "submitted_event_id": ev.event_id,
                    }
        elif ev.type == "implementation_complete":
            cs.no_review_decision = None
            if "pr_url" in p:
                cs.pr_url = p["pr_url"]
            subject = p.get("code_subject")
            if isinstance(subject, dict):
                try:
                    cs.current_code_subject = validate_code_subject(subject, change_id=ev.change_id)
                except ValueError:
                    log.warning("line %d: invalid code subject; ignoring payload", line_num)
        elif ev.type in {
            "implementation_started",
            "implementation_restarted",
            "implementation_invalidated",
        }:
            cs.no_review_decision = None
            if cs.effective_approval is not None:
                # A new implementation epoch cannot inherit code or
                # verification evidence from the previous candidate.
                cs.current_code_subject = None
                cs.current_verification = None
        elif ev.type == "merged":
            if "merge_commit_sha" in p:
                cs.merge_commit_sha = p["merge_commit_sha"]
        elif ev.type == "plan_approved":
            approval = p.get("approval")
            if isinstance(approval, dict):
                previous_subject = (
                    cs.effective_approval.get("subject_id")
                    if isinstance(cs.effective_approval, dict)
                    else None
                )
                try:
                    cs.effective_approval = validate_approval(approval, change_id=ev.change_id)
                except ValueError:
                    log.warning("line %d: invalid approval; not deriving authority", line_num)
                else:
                    if cs.pending_revision is not None and cs.pending_revision.get(
                        "candidate_id"
                    ) == cs.effective_approval.get("subject_id"):
                        cs.pending_revision = None
                    if previous_subject != cs.effective_approval.get("subject_id"):
                        # A changed commitment set keeps the plan authority only;
                        # code and verification evidence must be re-established
                        # for the newly approved subject.
                        cs.current_code_subject = None
                        cs.current_verification = None
                        cs.no_review_decision = None
            elif p.get("skipped") is True:
                # Historical baseline evidence remains readable.  It is not
                # accepted by the new writer as an authorizing record.
                cs.legacy_plan_approval = {
                    "event_id": ev.event_id,
                    "reviewer": p.get("reviewer"),
                    "reason": p.get("reason"),
                    "skipped": True,
                    "override": p.get("override") is True,
                }
            elif approval is None:
                # Preserve ordinary pre-cutover plan approvals for historical
                # Changes.  This discriminator is intentionally never accepted
                # as new-contract authority; it only keeps old streams
                # replayable with their original meaning.
                cs.legacy_plan_approval = {
                    "event_id": ev.event_id,
                    "reviewer": p.get("reviewer"),
                    "reason": p.get("reason"),
                    "skipped": False,
                    "override": False,
                }
        elif ev.type == "plan_rejected":
            candidate_id = p.get("candidate_id")
            if isinstance(cs.pending_revision, dict) and (
                candidate_id is None or candidate_id == cs.pending_revision.get("candidate_id")
            ):
                cs.pending_revision = {
                    **cs.pending_revision,
                    "status": "rejected",
                    "rejection_event_id": ev.event_id,
                }
        elif ev.type == "plan_revision_submitted":
            subject = p.get("plan_subject")
            if isinstance(subject, dict):
                try:
                    validated = validate_plan_subject(subject, change_id=ev.change_id)
                except ValueError:
                    log.warning("line %d: invalid plan revision; ignoring payload", line_num)
                else:
                    cs.pending_revision = {
                        "candidate_id": validated["subject_id"],
                        "subject": validated,
                        "status": "pending",
                        "submitted_event_id": ev.event_id,
                        "prior_approval": p.get("prior_approval"),
                    }
        elif ev.type == "plan_withdrawn":
            candidate_id = p.get("candidate_id")
            if isinstance(cs.pending_revision, dict) and candidate_id == cs.pending_revision.get(
                "candidate_id"
            ):
                cs.pending_revision = {
                    **cs.pending_revision,
                    "status": "withdrawn",
                    "withdrawal_event_id": ev.event_id,
                    "withdrawal_reason": p.get("reason"),
                }
        elif ev.type == "implementation_recorded":
            assessment = p.get("assessment")
            if isinstance(assessment, dict):
                cs.implementation_assessments.append(dict(assessment))
            coverage = p.get("coverage")
            if isinstance(coverage, list) and all(isinstance(item, dict) for item in coverage):
                cs.coverage_manifest = [dict(item) for item in coverage]
        elif ev.type == "review_evidence_imported":
            evidence = p.get("evidence")
            if isinstance(evidence, dict):
                evidence_id = evidence.get("evidence_id")
                if isinstance(evidence_id, str) and not any(
                    item.get("evidence_id") == evidence_id for item in cs.evidence_references
                ):
                    cs.evidence_references.append(dict(evidence))
        elif ev.type in {"verification_passed", "verification_failed"}:
            verification = p.get("verification")
            if isinstance(verification, dict):
                cs.current_verification = dict(verification)
                if (cs.no_review_decision is not None
                        and (verification.get("outcome") != "passed"
                             or verification.get("subject_id")
                             != cs.no_review_decision.get("subject_id"))):
                    cs.no_review_decision = None
        elif ev.type == "code_review_passed":
            cs.no_review_decision = None
            subject = p.get("code_subject")
            if isinstance(subject, dict):
                try:
                    cs.current_code_subject = validate_code_subject(subject, change_id=ev.change_id)
                except ValueError:
                    log.warning("line %d: invalid code subject; ignoring payload", line_num)
        elif ev.type == "code_review_not_required":
            cs.no_review_decision = dict(p)
        elif ev.type in ("intent_redeclared", "plan_redeclared"):
            cs.no_review_decision = None
            cs.redeclaration_history.append(
                {
                    "event_id": ev.event_id,
                    "type": ev.type,
                    "reason": p.get("reason"),
                    "at": ev.timestamp,
                }
            )
            # A redeclare rewinds to INTENT_DECLARED; the prior plan submission (and
            # its recorded artifacts) no longer authorizes anything until re-submitted.
            if ev.type == "plan_redeclared":
                cs.plan_artifacts = []
                cs.effective_approval = None
                cs.legacy_plan_approval = None
                cs.pending_revision = None
                cs.current_code_subject = None
                cs.current_verification = None
                cs.no_review_decision = None
            else:
                # A new intent is a new commitment object.  It cannot inherit
                # authority for the previous intent, although the old event
                # remains in the append-only history.
                cs.effective_approval = None
                cs.legacy_plan_approval = None
                cs.pending_revision = None

    return state


def _valid_artifacts(value: object) -> list[str]:
    """`plan_artifacts` is trusted only as a list of ``str``; anything else → ``[]``.

    Defends the gate carve-out: a mapping like ``{"src/evil.py": True}`` (whose keys
    ``list()`` would expose) or a scalar cannot smuggle a path into the allow-list.
    """
    if isinstance(value, list):
        return [x for x in value if isinstance(x, str)]
    return []


# --- event-log expansion (previous release core/events.py) -----------------------

def _effective_lines(lines: Iterable[str]) -> Iterator[str]:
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
            def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
                value: dict[str, Any] = {}
                for key, item in pairs:
                    if key in value:
                        raise EventSchemaError(f"duplicate compact attestation key: {key}")
                    value[key] = item
                return value

            raw = json.loads(line, object_pairs_hook=unique_object)
            for expanded in _expand_attestation(raw):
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
        record = line if line.endswith("\n") else line + "\n"
        event = _validate_recovery_record(record.encode("utf-8"))
        restored_events = _retained_history(event.payload, event.change_id)
        source = _strict_events(event.payload["source_text"], event.change_id)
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


# --- attestation/v2 expansion (previous release core/attestation_format.py) ------

_V2_SCHEMA = "attestation/v2"
_TRACE_SCHEMA = "knowledge-trace/v1"
_REPRESENTATION = "derived-not-original-event-bytes"


def _require(value: object, message: str) -> None:
    if not value:
        raise ApprovalError(message)


def _knowledge_trace(records_commit: str) -> dict[str, str]:
    body = {"schema_version": _TRACE_SCHEMA, "records_commit": records_commit}
    return {**body, "digest": digest_record(body)}


def _inactive_knowledge_checkpoint() -> dict[str, str]:
    body = {"schema_version": "knowledge-inactive/v1"}
    return {**body, "digest": digest_record(body)}


def _expand_attestation(raw: object) -> list[str]:
    """Reject malformed external records through the domain validation boundary."""
    if not isinstance(raw, dict):
        raise ApprovalError("compact attestation must be an object")
    try:
        return _expand_v2(raw)
    except ApprovalError:
        raise
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as exc:
        raise ApprovalError("invalid compact attestation structure") from exc


def _expand_v2(raw: dict[str, Any]) -> list[str]:
    # The previous release's _expand_attestation with for_v3=False (the only
    # form its event-log reader used).
    _require(set(raw) == {"schema_version", "representation", "change_id", "approval",
                          "code_subject",
                          "authorization_lineage", "lifecycle", "knowledge_checkpoint",
                          "expected_state", "historical_lifecycle_index", "digest"}
             and raw["schema_version"] == _V2_SCHEMA and raw["representation"] == _REPRESENTATION,
             "invalid compact attestation format")
    _require(raw["digest"] == digest_record({k: v for k, v in raw.items() if k != "digest"}),
             "compact attestation digest mismatch")
    _require(isinstance(raw["change_id"], str) and raw["change_id"]
             and isinstance(raw["expected_state"], str), "invalid compact attestation identity")
    _require(isinstance(raw["lifecycle"], list) and raw["lifecycle"],
             "compact attestation needs a non-empty lifecycle")
    _require(isinstance(raw["knowledge_checkpoint"], dict)
             and isinstance(raw["knowledge_checkpoint"].get("digest"), str),
             "invalid compact knowledge checkpoint")
    inactive_knowledge = raw["knowledge_checkpoint"] == _inactive_knowledge_checkpoint()
    trace = raw["knowledge_checkpoint"].get("schema_version") == _TRACE_SCHEMA
    if trace:
        _require(set(raw["knowledge_checkpoint"]) == {"schema_version", "records_commit", "digest"}
                 and raw["knowledge_checkpoint"] == _knowledge_trace(
                     raw["knowledge_checkpoint"]["records_commit"]),
                 "invalid knowledge trace reference")
    _require(not inactive_knowledge,
             "inactive knowledge sentinel is only permitted inside v3")
    index_keys = {"source_event_id", "type", "source_event_digest"}
    _require(isinstance(raw["historical_lifecycle_index"], list)
             and all(isinstance(row, dict) and set(row) == index_keys
                     and all(isinstance(row[key], str) and row[key] for key in index_keys)
                     for row in raw["historical_lifecycle_index"]),
             "invalid historical lifecycle index")
    approval = validate_approval(raw["approval"], change_id=raw["change_id"])
    validate_retained_lineage(approval, raw["authorization_lineage"])
    code = validate_code_subject(raw["code_subject"], change_id=raw["change_id"]) if (
        raw["code_subject"] is not None) else None
    result = []
    for index, row in enumerate(raw["lifecycle"]):
        _require(isinstance(row, dict) and set(row) == {
                              "type", "payload", "timestamp", "source_timestamp", "actor",
                              "framework",
                              "source_event_id",
                              "source_event_digest"}, "invalid derived lifecycle row")
        _require(isinstance(row["payload"], dict), "invalid derived lifecycle payload")
        _require(row["type"] != "code_review_not_required",
                 "no-review completion requires a v3 attestation")
        payload = deepcopy(row["payload"])
        targets = [(payload, "plan_subject", approval["subject"]),
                   (payload, "approval", approval), (payload, "code_subject", code)]
        if isinstance(payload.get("verification"), dict):
            targets.append((payload["verification"], "code_subject", code))
        for target, key, value in targets:
            ref = key + "_ref"
            if ref in target:
                _require(target.pop(ref) == "current" and key not in target and value is not None,
                         "invalid current subject reference")
                target[key] = value
        record = {
            "event_id": "derived-" + digest_record([raw["change_id"], index, row]),
            "type": row["type"], "change_id": raw["change_id"], "timestamp": row["timestamp"],
            "actor": row["actor"], "framework": row["framework"],
            "framework_state": {"representation": _REPRESENTATION,
                                "source_event_id": row["source_event_id"],
                                "source_event_digest": row["source_event_digest"],
                                "source_timestamp": row["source_timestamp"]},
            "payload": payload,
        }
        result.append(serialize_event(parse_event_line(json.dumps(record))))
    if not inactive_knowledge and not trace:
        result.append(serialize_event(Event(
            event_id="derived-checkpoint-" + raw["knowledge_checkpoint"]["digest"],
            type="knowledge_checkpointed", change_id=raw["change_id"],
            timestamp=raw["lifecycle"][-1]["timestamp"],
            actor=Actor("agent", "attestation-export/v2"),
            framework="plain", payload=raw["knowledge_checkpoint"],
        )))
    restored = _fold(result, _effective=True).get(raw["change_id"])
    _require(restored is not None and restored.current_state == raw["expected_state"]
             and restored.effective_approval == approval and restored.current_code_subject == code,
             "compact attestation expected state or current subject mismatch")
    return result


# --- historical recovery (previous release core/recovery.py) ---------------------

def _historical_recognition(raw: object) -> Recognition:
    """The previous release's _recognition_from_mapping(raw, historical=True)."""
    if not isinstance(raw, dict) or raw.get("version") != RECOGNITION_VERSION:
        raise ApprovalError("unrecognized review recognition policy version")
    if raw.get("enabled") is not True:
        raise ApprovalError("no review process is enabled by user recognition")
    process = raw.get("process")
    if not isinstance(process, dict):
        raise ApprovalError("review recognition needs one process")
    pid = process.get("id")
    pversion = process.get("version")
    if not isinstance(pid, str) or not pid or not isinstance(pversion, str) or not pversion:
        raise ApprovalError("recognized process needs id and version")
    kinds = process.get("kinds")
    issuers = process.get("issuers")
    forms = process.get("evidence_forms", ["json"])
    if not isinstance(kinds, list) or not all(isinstance(x, str) for x in kinds):
        raise ApprovalError("recognized process kinds are invalid")
    if not isinstance(issuers, list) or not all(isinstance(x, str) for x in issuers):
        raise ApprovalError("recognized process issuers are invalid")
    if not isinstance(forms, list) or not all(isinstance(x, str) for x in forms):
        raise ApprovalError("recognized evidence forms are invalid")
    requirements = process.get("requirements", {})
    if not isinstance(requirements, dict):
        raise ApprovalError("recognized review requirements must be an object")
    policy_digest = process.get("policy_digest")
    if not isinstance(policy_digest, str) or not policy_digest:
        raise ApprovalError("enabled review recognition needs a policy digest")
    if policy_digest != recognition_policy_digest(raw):
        raise ApprovalError("review recognition policy digest does not match its contents")
    return Recognition(
        version=RECOGNITION_VERSION,
        process_id=pid,
        process_version=pversion,
        kinds=frozenset(kinds),
        issuers=frozenset(issuers),
        evidence_forms=frozenset(forms),
        requirements=dict(requirements),
        policy_digest=policy_digest,
    )


def _need(condition: object, message: str) -> None:
    if not condition:
        raise ApprovalError(f"historical recovery: {message}")


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        _need(key not in out, f"duplicate JSON key {key}")
        out[key] = value
    return out


def _strict_events(text: str, change: str | None = None) -> list[Event]:
    out: list[Event] = []
    seen: set[str] = set()
    for line in record_lines(text, keepends=True):
        if not line.strip():
            continue
        raw = json.loads(line, object_pairs_hook=_unique)
        if isinstance(raw, dict) and raw.get("schema_version") == "completion-transaction/v1":
            _need(change is None, "completion transactions are not historical recovery v1 sources")
            rows = [(event, asdict(event)) for event in decode_completion(line.encode("utf-8"))]
        else:
            rows = [(parse_event_line(line), raw)]
        for event, event_raw in rows:
            _need(isinstance(event.event_id, str) and event.event_id not in seen,
                  "duplicate or malformed event ID")
            _need(isinstance(event_raw, dict) and isinstance(event_raw.get("payload", {}), dict),
                  "malformed event payload")
            seen.add(event.event_id)
            if change is not None:
                _need(set(event_raw) <= set(asdict(event)), "unsupported source event fields")
                _need(event.change_id == change, "source contains another Change")
                _need(event.type in _KNOWN and event.type != RECOVERY_EVENT,
                      "unknown or nested source event")
                _need(not event.type.startswith("knowledge_") and
                      "knowledge_basis" not in json.dumps(event.payload),
                      "recovery v1 restores only Changes delivered without the knowledge "
                      "protocol (v1 attestations); knowledge-protocol deliveries keep their "
                      "trace in their v2/v3 attestation")
            out.append(event)
    return out


def _retained_history(payload: dict[str, Any], change: str) -> list[Event]:
    """Validate a self-contained envelope without network, Git or mutable files."""
    _need(payload.get("version") == PROTOCOL, "unsupported recovery reader")
    commit = payload.get("source_commit")
    pr = payload.get("pr")
    repository = payload.get("repository")
    _need(isinstance(commit, str) and re.fullmatch(r"[0-9a-f]{40}", commit),
          "invalid retained source commit")
    _need(type(pr) is int and pr > 0 and isinstance(repository, str) and
          re.fullmatch(r"[\w.-]+/[\w.-]+", repository), "invalid retained repository or PR")
    _need(payload.get("source_path") == f".harness/attestations/{change}.jsonl",
          "retained source path mismatch")
    source = payload.get("source_text")
    _need(isinstance(source, str), "missing original source bytes")
    assert isinstance(source, str)
    _need(sha256(source.encode()).hexdigest() == payload.get("source_sha256"),
          "retained source digest mismatch")
    events = _strict_events(source, change)
    _need(bool(events), "empty source")
    recognition = _historical_recognition(payload.get("historical_recognition"))
    _need(recognition.policy_digest == payload.get("historical_recognition_digest"),
          "retained historical recognition mismatch")
    for event in events:
        if event.type == "review_evidence_imported":
            record = validate_evidence(event.payload.get("evidence"), change_id=change)
            _need(evidence_digest(record) == event.payload.get("evidence_digest") and
                  evidence_is_recognized(record, recognition) and
                  record.get("provenance", {}).get("policy_digest") == recognition.policy_digest,
                  "historical recognition or retained evidence digest mismatch")
    current = None
    seen: set[str] = set()
    preceding_lines: list[str] = []
    contract_seen = False
    for event in events:
        target = _target_state(current, event.type)
        _need(target != _INVALID, "source lifecycle ordering conflict")
        if event.type == "implementation_complete":
            _need("verification_passed" in seen, "missing verification predecessor")
        # Use the native writer's predicates at the original event position.
        # Pre-cutover legacy records remain history; they cannot supply the final
        # evidence-backed approval required by this protocol.
        preceding = _fold(preceding_lines).get(change)
        contract_seen = contract_seen or any(event.payload.get(key) is not None for key in (
            "plan_subject", "approval", "evidence", "code_subject"))
        _authority_context(
            preceding, event, active_recognition=contract_seen,
            recognition_loader=lambda: recognition, check_git=lambda subject: None,
        )
        preceding_lines.append(serialize_event(event))
        current = target
        seen.add(event.type)
    _need(current == "READY_TO_MERGE", "source must retain the reviewed pre-merge history")
    state = _fold(record_lines(source))[change]
    approval = validate_approval(state.effective_approval, change_id=change)
    subject = validate_code_subject(state.current_code_subject, change_id=change)
    _need(not has_unresolved_candidate(state), "unresolved plan candidate")
    approved_position = max(i for i, e in enumerate(events) if e.type == "plan_approved")
    candidate = next((e.payload.get("plan_subject") for e in reversed(events[:approved_position])
                      if e.type in {"plan_ready", "plan_revision_submitted"}), None)
    _need(candidate == approval["subject"], "approval has no matching plan candidate")
    _need(subject["approval_id"] == approval["approval_id"], "code approval mismatch")
    verification = state.current_verification or {}
    _need(verification.get("outcome") == "passed" and
          verification.get("subject_id") == subject["subject_id"] and
          verification.get("code_subject") == subject,
          "verification does not cover final subject")
    _need(bool(state.implementation_assessments) and bool(state.coverage_manifest) and
          not missing_coverage(subject, state.coverage_manifest),
          "incomplete implementation coverage")
    evidence = {e.get("evidence_id"): e for e in state.evidence_references}
    plan = evidence.get(approval["evidence_id"])
    _need(isinstance(plan, dict), "missing retained plan review")
    assert isinstance(plan, dict)
    validate_evidence(plan, change_id=change)
    _need(plan.get("decision") == "approve" and plan.get("kind") == "plan" and
          plan.get("subject_id") == approval["subject_id"] and
          evidence_digest(plan) == approval["evidence_digest"], "plan review mismatch")
    review = next(e for e in reversed(events) if e.type == "code_review_passed")
    completion = next(e for e in reversed(events) if e.type == "implementation_complete")
    _need(completion.payload.get("code_subject") == subject,
          "completion does not cover final reviewed subject")
    code = evidence.get(review.payload.get("evidence_id"))
    _need(isinstance(code, dict), "missing retained code review")
    assert isinstance(code, dict)
    validate_evidence(code, change_id=change)
    retained_code = review.payload.get("evidence")
    if review.payload.get("review_reference_version") is not None:
        retained_code = resolve_review_reference(
            review.payload, [e.payload["evidence"] for e in events[:events.index(review)]
                             if e.type == "review_evidence_imported"
                             and not e.payload.get("historical_only")],
            change_id=change, kind="code", decision="approve", subject_id=subject["subject_id"],
        )
    _need(code.get("decision") == "approve" and code.get("kind") == "code" and
          code.get("subject_id") == subject["subject_id"] and
          retained_code == code, "code review mismatch")
    count = payload.get("prefix_count")
    _need(type(count) is int and 0 <= count <= len(events), "invalid source prefix count")
    fact = payload.get("merge_fact", {})
    _need(fact.get("state") == "MERGED" and bool(fact.get("mergedAt")) and
          fact.get("mergeCommit", {}).get("oid") == commit and
          fact.get("url") == f"https://github.com/{repository}/pull/{pr}",
          "missing retained merge fact")
    merged = parse_event_line(json.dumps(payload.get("merged_event")))
    _need(merged.type == "merged" and merged.change_id == change and
          merged.payload == {"merge_commit_sha": fact.get("mergeCommit", {}).get("oid")} and
          merged.timestamp == fact["mergedAt"] and
          merged.event_id not in {e.event_id for e in events}, "merge event mismatch")
    return [*events[count:], merged]


def _validate_recovery_header(event: Event) -> None:
    """The transport checksum cannot substitute for event type/shape checks."""
    _need(event.type == RECOVERY_EVENT, "expected a recovery event type")
    checked = parse_event_line(serialize_event(event))
    _need(isinstance(checked.event_id, str) and bool(checked.event_id) and
          isinstance(checked.actor.identifier, str) and bool(checked.actor.identifier) and
          parse_ts(checked.timestamp) is not None and isinstance(event.payload, dict) and
          (checked.framework_state is None or isinstance(checked.framework_state, dict)),
          "invalid recovery event shape")


def _validate_recovery_record(data: bytes) -> Event:
    """Validate the exact bytes all readers will consume, not a reserialization."""
    _need(data.endswith(b"\n") and data.count(b"\n") == 1,
          "recovery requires one complete newline-terminated event")
    # strict_events rejects duplicate keys like the physical knowledge ledger reader.
    text = data.decode("utf-8")
    events = _strict_events(text)
    _need(len(events) == 1, "recovery requires exactly one physical event")
    raw = json.loads(text, object_pairs_hook=_unique)
    canonical_json(raw)  # Reject non-finite/non-JSON data before it enters the log.
    _need(set(raw) <= set(asdict(events[0])) and
          set(raw["actor"]) <= {"type", "identifier"}, "unsupported recovery event fields")
    _validate_recovery_header(events[0])
    return events[0]


# --- authority predicates (previous release core/emit_validation.py) -------------

def _authority_context(
    current: _LegacyState | None, new_event: Event, *, active_recognition: bool,
    recognition_loader: Callable[[], Recognition],
    check_git: Callable[[dict[str, object]], None],
    review_evidence_validator: Callable[[dict[str, Any]], None] | None = None,
) -> None:
    """Shared authority predicates against preceding state, not later evidence.

    The native writer supplies live policy/Git checks. Historical recovery
    supplies retained recognition and validates immutable Git subjects separately;
    offline replay never fetches mutable authority or grants new authoring rights.
    """
    try:
        payload = new_event.payload or {}
        new_contract = active_recognition or bool(
            payload.get("plan_subject")
            or payload.get("approval")
            or payload.get("evidence")
            or payload.get("code_subject")
            or payload.get("review_reference_version") is not None
            or (
                current is not None
                and (
                    current.effective_approval is not None
                    or current.pending_revision is not None
                    or current.current_code_subject is not None
                )
            )
        )
        if new_event.type == "plan_ready":
            subject = payload.get("plan_subject")
            if subject is None:
                if active_recognition:
                    raise ApprovalError(
                        "active review recognition requires a complete plan subject"
                    )
            else:
                validate_plan_subject(subject, change_id=new_event.change_id)
        elif new_event.type == "plan_revision_submitted":
            validate_plan_subject(payload.get("plan_subject"), change_id=new_event.change_id)
            if current is None or current.effective_approval is None:
                raise ApprovalError("a plan revision requires an existing effective approval")
            prior = payload.get("prior_approval")
            if prior != current.effective_approval.get("approval_id"):
                raise ApprovalError("plan revision is linked to a different approval")
            if has_unresolved_candidate(current):
                raise ApprovalError(
                    "withdraw the current plan revision before submitting another candidate"
                )
        elif new_event.type == "review_evidence_imported":
            evidence = validate_evidence(payload.get("evidence"), change_id=new_event.change_id)
            if current is None:
                raise ApprovalError("review evidence requires an existing Change")
            if payload.get("subject_id") != evidence.get("subject_id"):
                raise ApprovalError("review evidence event subject does not match its evidence")
            if review_evidence_validator is not None:
                review_evidence_validator(evidence)
            else:
                recognition = recognition_loader()
                if not evidence_is_recognized(evidence, recognition):
                    raise ApprovalError("evidence process or issuer is not user-recognized")
                if recognition.policy_digest:
                    provenance = evidence.get("provenance", {})
                    if (
                        not isinstance(provenance, dict)
                        or provenance.get("policy_digest") != recognition.policy_digest
                    ):
                        raise ApprovalError("evidence policy digest is not recognized")
            subject = _current_subject(current, str(evidence["kind"]))
            historical_only = payload.get("historical_only") is True
            if subject is None:
                raise ApprovalError("review evidence requires a current subject")
            if subject.get("subject_id") != evidence.get("subject_id") and not historical_only:
                raise ApprovalError("review evidence does not match the current subject")
            for prior in current.evidence_references:
                if prior.get("evidence_id") == evidence.get("evidence_id"):
                    if evidence_digest(prior) != evidence_digest(evidence):
                        raise ApprovalError("evidence_id was reused with different content")
                    raise ApprovalError("review evidence was already imported")
            validate_evidence_supersession(evidence, current.evidence_references)
        elif new_event.type == "plan_approved":
            # Only the new evidence-backed record is writable.  Historical
            # ``skipped`` milestones remain readable in old logs.
            if not new_contract and payload.get("approval") is None:
                return
            approval = validate_approval(payload.get("approval"), change_id=new_event.change_id)
            if payload.get("evidence_id") != approval.get("evidence_id"):
                raise ApprovalError("plan approval evidence_id does not match approval")
            if current is None:
                raise ApprovalError("plan approval requires an existing Change")
            pending = current.pending_revision
            if not isinstance(pending, dict):
                raise ApprovalError("plan approval requires a current plan subject")
            if pending.get("status") == "withdrawn":
                raise ApprovalError("a withdrawn plan candidate cannot become approved")
            if pending.get("candidate_id") != approval.get("subject_id"):
                raise ApprovalError("plan approval does not match the current plan candidate")
            approved_evidence = _find_evidence(current, str(approval["evidence_id"]))
            if payload.get("review_reference_version") is not None:
                approved_evidence = resolve_review_reference(
                    payload, current.evidence_references, change_id=new_event.change_id,
                    kind="plan", decision="approve", subject_id=str(approval["subject_id"]),
                )
            if approved_evidence is None or approved_evidence.get("decision") != "approve":
                raise ApprovalError("plan approval requires its imported approving evidence")
            if evidence_digest(approved_evidence) != approval.get("evidence_digest"):
                raise ApprovalError("plan approval evidence digest does not match the import")
        elif new_event.type == "plan_rejected":
            if not new_contract:
                return
            if payload.get("review_reference_version") is not None:
                evidence = resolve_review_reference(
                    payload, current.evidence_references if current else [],
                    change_id=new_event.change_id, kind="plan", decision="reject",
                    subject_id=str(payload.get("candidate_id", "")),
                )
            else:
                evidence = validate_evidence(payload.get("evidence"), change_id=new_event.change_id)
            if evidence.get("decision") != "reject":
                raise ApprovalError("plan rejection requires rejecting evidence")
            if current is None or not isinstance(current.pending_revision, dict):
                raise ApprovalError("plan rejection requires a current plan candidate")
            if current.pending_revision.get("candidate_id") != evidence.get("subject_id"):
                raise ApprovalError("plan rejection does not match the current plan candidate")
            imported = _find_evidence(current, str(evidence["evidence_id"]))
            if imported is None or evidence_digest(imported) != evidence_digest(evidence):
                raise ApprovalError("plan rejection requires its imported evidence")
        elif new_event.type == "implementation_recorded":
            if current is None or current.effective_approval is None:
                raise ApprovalError(
                    "implementation assessment requires an applicable plan approval"
                )
            assessment = payload.get("assessment")
            coverage = payload.get("coverage")
            if not isinstance(coverage, list) or any(
                not isinstance(item, dict) for item in coverage
            ):
                raise ApprovalError("implementation assessment needs an object and coverage list")
            validate_implementation_assessment(
                assessment,
                approval=current.effective_approval,
                change_id=new_event.change_id,
            )
        elif new_event.type in {"verification_passed", "verification_failed"}:
            if not new_contract:
                return
            verification = payload.get("verification")
            if not isinstance(verification, dict):
                raise ApprovalError("new-contract verification needs a subject record")
            expected_outcome = "passed" if new_event.type == "verification_passed" else "failed"
            if verification.get("outcome") != expected_outcome:
                raise ApprovalError(
                    f"{new_event.type} outcome does not match its verification record"
                )
            code_subject = validate_code_subject(
                verification.get("code_subject"), change_id=new_event.change_id
            )
            if verification.get("subject_id") != code_subject.get("subject_id"):
                raise ApprovalError("verification subject_id does not match its code subject")
            if current is None or current.effective_approval is None:
                raise ApprovalError("verification requires an applicable plan approval")
            if code_subject.get("approval_id") != current.effective_approval.get("approval_id"):
                raise ApprovalError("verification uses a different plan approval")
            check_git(code_subject)
        elif authorizing_event(new_event.type):
            if not new_contract:
                return
            has_authority = current is not None and (
                current.effective_approval is not None
                if new_contract
                else (
                    current.effective_approval is not None
                    or current.legacy_plan_approval is not None
                )
            )
            if not has_authority:
                raise ApprovalError(
                    f"event {new_event.type!r} requires an applicable plan approval"
                )
            if (
                current is not None
                and has_unresolved_candidate(current)
                and new_event.type
                in {
                    "implementation_complete",
                    "code_review_passed",
                    "code_review_not_required",
                    "merged",
                }
            ):
                raise ApprovalError(
                    "an unresolved plan revision must be withdrawn or approved "
                    "before completion/review/merge"
                )
            if new_event.type in {
                "implementation_complete",
                "code_review_passed",
                "code_review_failed",
            }:
                subject = payload.get("code_subject")
                if current is not None and current.effective_approval is not None:
                    validated_subject = validate_code_subject(
                        subject, change_id=new_event.change_id
                    )
                    if validated_subject.get("approval_id") != current.effective_approval.get(
                        "approval_id"
                    ):
                        raise ApprovalError("code subject uses a different plan approval")
                    if new_event.type == "implementation_complete":
                        if not current.implementation_assessments:
                            raise ApprovalError(
                                "implementation completion requires an implementation assessment"
                            )
                        if not current.coverage_manifest:
                            raise ApprovalError(
                                "implementation completion requires a coverage manifest"
                            )
                        missing = missing_coverage(validated_subject, current.coverage_manifest)
                        if missing:
                            raise ApprovalError(
                                "implementation coverage omits: " + ", ".join(missing)
                            )
                        verification = current.current_verification
                        if not isinstance(verification, dict):
                            raise ApprovalError(
                                "implementation completion requires current verification"
                            )
                        if verification.get("outcome") != "passed":
                            raise ApprovalError(
                                "implementation completion requires a passed verification"
                            )
                        if verification.get("subject_id") != validated_subject.get("subject_id"):
                            raise ApprovalError(
                                "implementation completion uses a different verification subject"
                            )
                    elif new_event.type in {"code_review_passed", "code_review_failed"}:
                        evidence_id = payload.get("evidence_id")
                        review_evidence = (
                            _find_evidence(current, str(evidence_id))
                            if isinstance(evidence_id, str)
                            else None
                        )
                        expected_decision = (
                            "approve" if new_event.type == "code_review_passed" else "reject"
                        )
                        if payload.get("review_reference_version") is not None:
                            review_evidence = resolve_review_reference(
                                payload, current.evidence_references,
                                change_id=new_event.change_id, kind="code",
                                decision=expected_decision,
                                subject_id=str(validated_subject["subject_id"]),
                            )
                        if (
                            review_evidence is None
                            or review_evidence.get("kind") != "code"
                            or review_evidence.get("decision") != expected_decision
                        ):
                            raise ApprovalError(
                                "code review outcome requires matching imported evidence"
                            )
                        if review_evidence.get("subject_id") != validated_subject.get("subject_id"):
                            raise ApprovalError(
                                "code review evidence uses a different code subject"
                            )
                    check_git(validated_subject)
            elif new_event.type == "merged":
                if current is None:
                    raise ApprovalError("merge requires an existing Change")
                if not isinstance(current.current_code_subject, dict):
                    raise ApprovalError("merge requires a current code subject")
                verification = current.current_verification
                if not isinstance(verification, dict) or verification.get("outcome") != "passed":
                    raise ApprovalError("merge requires current passed verification")
        elif new_event.type == "plan_withdrawn":
            if current is None or not isinstance(current.pending_revision, dict):
                raise ApprovalError("plan withdrawal requires a current revision candidate")
            pending = current.pending_revision
            if payload.get("candidate_id") != pending.get("candidate_id"):
                raise ApprovalError("plan withdrawal does not match the current candidate")
            if pending.get("status") not in {"pending", "rejected"}:
                raise ApprovalError("only pending or rejected candidates can be withdrawn")
            if payload.get("effective_approval") != (current.effective_approval or {}).get(
                "approval_id"
            ):
                raise ApprovalError("plan withdrawal is linked to a different approval")
    except (ApprovalError, GitScopeError, TypeError, KeyError) as exc:
        raise EmitPreconditionError(str(exc)) from exc


def _current_subject(state: object, kind: str) -> dict[str, object] | None:
    if kind == "code":
        subject = getattr(state, "current_code_subject", None)
        return subject if isinstance(subject, dict) else None
    pending = getattr(state, "pending_revision", None)
    if isinstance(pending, dict):
        subject = pending.get("subject")
        if isinstance(subject, dict):
            return subject
    approval = getattr(state, "effective_approval", None)
    if isinstance(approval, dict):
        subject = approval.get("subject")
        return subject if isinstance(subject, dict) else None
    return None


def _find_evidence(state: object, evidence_id: str) -> dict[str, object] | None:
    for evidence in getattr(state, "evidence_references", []):
        if isinstance(evidence, dict) and evidence.get("evidence_id") == evidence_id:
            return evidence
    return None
