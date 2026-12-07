"""Produce v3 attestations from retained evidence and the committed trusted base."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from keepsail.core.approval import (
    ApprovalError,
    resolve_contract_base,
)
from keepsail.core.attestation_format import (
    inactive_knowledge_checkpoint,
    knowledge_trace,
    make_attestation,
)
from keepsail.core.attestation_v3 import make_v3
from keepsail.core.attestation_v3_verify import verify_v3_transition as verify_v3_transition
from keepsail.core.check_conclusions import (
    latest_conclusions,
    product_tree,
    verify_check_conclusions,
)
from keepsail.core.context import _approval_lineage
from keepsail.core.git_objects import regular_blob_text
from keepsail.core.knowledge import check, read_inputs
from keepsail.core.review_basis import resolve_local_review_basis
from keepsail.core.review_verdict import read_change_events
from keepsail.core.scope_match import resolve_commit
from keepsail.core.transition_guard import validate_delivery_obligations
from keepsail.core.verification_config import parse_verification_config, required_check_contract


def build_v3_attestation(root: Path, events_file: Path, change: str) -> dict[str, Any]:
    """Freeze existing evidence; creating a record does not activate its policy."""
    inputs = read_inputs(root, events_file=events_file)
    state = inputs.states.get(change)
    if state is None or state.current_state != "READY_TO_MERGE":
        raise ApprovalError("v3 attestation requires a completed Change")
    approval = state.effective_approval
    code = state.current_code_subject
    if not isinstance(approval, dict) or not isinstance(code, dict):
        raise ApprovalError("v3 attestation requires current plan and code subjects")
    base = resolve_contract_base(root)
    basis = validate_delivery_obligations(root, events_file, state, code)
    if "builtin_version" not in basis and basis["mode"] != "accepted":
        raise ApprovalError("v3 under a v1 policy requires an accepted risk-boundary change")
    policy_digest = basis["policy_digest"]
    config = parse_verification_config(regular_blob_text(root, base, ".harness/verification.yaml"))
    evidence = {item["evidence_id"]: item for item in state.evidence_references}
    plan_evidence = evidence.get(approval["evidence_id"])
    events = read_change_events(events_file, change)
    tree = product_tree(root, code["head"])
    found = latest_conclusions(events, tree)
    acceptance = next((event.payload for event in reversed(events)
                       if event.event_id == basis.get("acceptance_event_id")), None)
    verify_check_conclusions(root, found[1] if found is not None else None,
                             trusted_base=base, head=resolve_commit(root),
                             required_contract=required_check_contract(config),
                             builtin_version=basis.get("builtin_version", "keepsail-baseline/v1"),
                             risk_acceptance=acceptance)
    if not isinstance(plan_evidence, dict):
        raise ApprovalError("v3 attestation needs retained plan review evidence")
    plan_basis = resolve_local_review_basis(root, events_file, state, plan_evidence,
                                            expected_base=base)
    code_basis = None
    if basis.get("code_review_required", True):
        review = next((event for event in reversed(events) if event.type == "code_review_passed"
                       and event.payload.get("code_subject", {}).get("subject_id")
                       == code["subject_id"]), None)
        code_evidence = evidence.get(review.payload.get("evidence_id")) if review else None
        if not isinstance(code_evidence, dict):
            raise ApprovalError("v3 attestation needs retained code review evidence")
        code_basis = resolve_local_review_basis(root, events_file, state, code_evidence,
                                                expected_base=base)
    else:
        from keepsail.core.no_review import verify_no_review_binding

        no_review = next((event for event in reversed(events)
                          if event.type == "code_review_not_required"
                          and event.payload.get("subject_id") == code["subject_id"]), None)
        if no_review is None or no_review.payload.get("trusted_base") != base:
            raise ApprovalError("v3 attestation lacks the current no-review decision")
        verify_no_review_binding(root, no_review, code)
    authorization = None
    if basis["mode"] == "accepted":
        accepted = next((event for event in reversed(events)
                         if event.event_id == basis.get("acceptance_event_id")), None)
        if accepted is None:
            raise ApprovalError("the policy acceptance used by this delivery is not retained")
        # Actor and time live on the event envelope, not in the payload.
        authorization = {"acceptance": accepted.payload, "event_id": accepted.event_id,
                         "actor": {"type": accepted.actor.type,
                                   "identifier": accepted.actor.identifier},
                         "ts": accepted.timestamp}
    if inputs.policy is not None:
        check(root, change, inputs=inputs)  # unmet obligations fail before anything is written
        checkpoint = knowledge_trace(resolve_commit(root))
    else:
        checkpoint = inactive_knowledge_checkpoint()
    lineage = _approval_lineage(root, change, approval, lines=inputs.effective_lines,
                                effective=True)
    snapshot = make_attestation(change, inputs, checkpoint, lineage, for_v3=True,
                                conclusions_tree=tree)
    bases = {"plan": {k: v for k, v in plan_basis.items() if k != "trusted_base"},
             "code": ({k: v for k, v in code_basis.items() if k != "trusted_base"}
                      if code_basis is not None else None)}
    return make_v3(change_id=change, trusted_base=base, policy_digest=policy_digest,
                   recognition_basis=bases, authorization=authorization, snapshot=snapshot)
