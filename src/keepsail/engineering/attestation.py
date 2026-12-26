"""Layer-2 CI merge gate -- attestation write + verify logic.

The CLI calls this layer to write and verify the one delivery record format,
``attestation/v4`` (``keepsail.core.attestation_v4``). Verification reads
local Git objects and replays retained evidence; it does not fetch trust,
review or check conclusions from the network.

What this proves: for every changed file in a PR, a newly added, committed
attestation of a complete, correctly ordered lifecycle reaching READY_TO_MERGE
covers it, and that delivery meets the obligations of the trusted base (plan
and code review recognition or the no-review decision, required checks,
knowledge, risk-boundary acceptance, disclosure). It does NOT prove the file was
edited through the gated path, nor that a local history was not forged by its
owner (``p-owner-env-not-adversary``).

Attestation files of the retired formats (v1 event slices, v2/v3 records)
already committed in a repository are left untouched and are not verified; a
diff that adds or modifies one is refused.
"""

from __future__ import annotations

import posixpath
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from keepsail.core.attestation_replay import (
    derive_independence as derive_independence,
)
from keepsail.core.attestation_replay import (
    gate_bypass_disclosure as gate_bypass_disclosure,
)
from keepsail.core.attestation_v4 import (
    DIRECTORY,
    attestation_path,
    parse_v4_line,
    serialize_v4,
    verify_v4_delivery,
)
from keepsail.core.canonical_record import ApprovalError
from keepsail.core.change_log import ChangeLog
from keepsail.core.git_diff import DiffEntry, parse_name_status_z
from keepsail.core.git_diff import canonical_path as canonical_path
from keepsail.core.git_subject import is_attestation_path
from keepsail.core.record_lines import record_lines
from keepsail.core.scope_match import GitScopeError

ATTESTATIONS_DIRNAME = ".harness/attestations"
REQUIRED_STATE = "READY_TO_MERGE"
OLD_FORMAT_MESSAGE = (
    "attestation formats v1-v3 are no longer written or verified; write the delivery "
    "record with `keepsail attest write <change>` (attestation/v4)")


# --------------------------------------------------------------------------- #
# git --name-status parsing
# --------------------------------------------------------------------------- #
def parse_name_status(raw: str) -> list[DiffEntry]:
    """Parse ``git diff --name-status`` output into a ``DiffEntry`` list.

    NUL-delimited output uses the strict parser. Otherwise each non-blank line
    is tab-separated: ``STATUS<TAB>PATH`` (A/M/D) or ``R<score><TAB>OLD<TAB>NEW``
    (rename/copy). Paths are canonicalized; blank and status-only lines are skipped.
    """
    if "\0" in raw:
        return parse_name_status_z(raw)
    entries: list[DiffEntry] = []
    for line in record_lines(raw):
        if not line.strip():
            continue
        parts = line.split("\t")
        status = parts[0].strip()
        paths = tuple(canonical_path(p) for p in parts[1:] if p)
        if not status or not paths:
            continue
        entries.append(DiffEntry(status=status, paths=paths))
    return entries


# --------------------------------------------------------------------------- #
# Write
# --------------------------------------------------------------------------- #
def build_attestation(root: Path, change: str, *,
                      log: ChangeLog | None = None) -> dict[str, Any]:
    """Freeze a completed Change's retained evidence into one ``attestation/v4`` record.

    Refuses (``ApprovalError``) whatever the merge gate would refuse that can
    be known locally: an incomplete lifecycle, an unrecognized review, unmet
    delivery or knowledge obligations, and required checks that have not all
    passed for the frozen code subject's content.
    """
    from keepsail.core.attestation_format import (
        inactive_knowledge_checkpoint,
        knowledge_trace,
        make_snapshot,
    )
    from keepsail.core.attestation_v4 import make_v4, policy_identity
    from keepsail.core.check_conclusions import (
        latest_conclusions,
        product_tree,
        verify_check_conclusions,
    )
    from keepsail.core.git_subject import resolve_contract_base
    from keepsail.core.knowledge import check, read_inputs
    from keepsail.core.review_basis import resolve_local_review_basis
    from keepsail.core.review_verdict import read_change_events
    from keepsail.core.risk_boundary import read_checks, read_policy_side
    from keepsail.core.scope_match import resolve_commit
    from keepsail.core.transition_guard import (
        require_owner_acceptance,
        validate_delivery_obligations,
    )
    from keepsail.store import changes
    from keepsail.store.context import _approval_lineage

    if log is None or log.change_id != change:
        log = changes.read(root, change)
    if not log.exists:
        raise ApprovalError(f"no events for change {change!r}")
    inputs = read_inputs(log)
    state = inputs.states.get(change)
    if state is None or state.current_state != REQUIRED_STATE:
        raise ApprovalError("an attestation requires a completed Change (READY_TO_MERGE); "
                            f"{change!r} is {state.current_state if state else 'unknown'}")
    approval = state.effective_approval
    code = state.current_code_subject
    if not isinstance(approval, dict) or not isinstance(code, dict):
        raise ApprovalError("an attestation requires an effective plan approval and a frozen "
                            "code subject")
    base = resolve_contract_base(root)
    side = read_policy_side(root, base)
    events = read_change_events(log, change)
    evidence = {item["evidence_id"]: item for item in state.evidence_references}
    plan_evidence = evidence.get(approval["evidence_id"])
    if not isinstance(plan_evidence, dict):
        raise ApprovalError("the attestation needs the retained plan review evidence")
    bases: dict[str, Any] = {"plan": None, "code": None}
    authorization: dict[str, Any] | None = None
    builtin_version = "keepsail-baseline/v1"
    if side.state == "enabled":
        basis = validate_delivery_obligations(root, log, state, code)
        builtin_version = basis.get("builtin_version", builtin_version)
        plan_basis = resolve_local_review_basis(root, state, plan_evidence, expected_base=base)
        bases["plan"] = {k: v for k, v in plan_basis.items() if k != "trusted_base"}
        if basis.get("code_review_required", True):
            review = next((event for event in reversed(events)
                           if event.type == "code_review_passed"
                           and event.payload.get("code_subject", {}).get("subject_id")
                           == code["subject_id"]), None)
            code_evidence = evidence.get(review.payload.get("evidence_id")) if review else None
            if not isinstance(code_evidence, dict):
                raise ApprovalError("the attestation needs the retained code review evidence")
            code_basis = resolve_local_review_basis(root, state, code_evidence,
                                                    expected_base=base)
            bases["code"] = {k: v for k, v in code_basis.items() if k != "trusted_base"}
        else:
            from keepsail.core.no_review import verify_no_review_binding

            no_review = next((event for event in reversed(events)
                              if event.type == "code_review_not_required"
                              and event.payload.get("subject_id") == code["subject_id"]), None)
            if no_review is None or no_review.payload.get("trusted_base") != base:
                raise ApprovalError("the attestation lacks the current no-review decision")
            verify_no_review_binding(root, no_review, code)
        accepted = None
        if basis["mode"] == "accepted":
            accepted = next((event for event in reversed(events)
                             if event.event_id == basis.get("acceptance_event_id")), None)
            if accepted is None:
                raise ApprovalError("the policy acceptance used by this delivery is not retained")
    else:
        # No enabled policy at the trusted base: a change to the required checks or
        # a listed workflow file still needs the declaration and the owner's
        # acceptance (plan C2.1).
        from keepsail.core.risk_boundary import delivery_risk_boundary

        boundary = delivery_risk_boundary(root, base=base, head=resolve_commit(root))
        accepted = (require_owner_acceptance(boundary, state, log)
                    if boundary.changed else None)
    if accepted is not None:
        # Actor and time live on the event envelope, not in the payload.
        authorization = {"acceptance": accepted.payload, "event_id": accepted.event_id,
                         "actor": {"type": accepted.actor.type,
                                   "identifier": accepted.actor.identifier},
                         "ts": accepted.timestamp}
    contract = read_checks(root, base, strict=side.v2 is not None)
    found = latest_conclusions(events, product_tree(root, code["head"]))
    conclusions = found[1] if found is not None else None
    verify_check_conclusions(root, conclusions, trusted_base=base, head=resolve_commit(root),
                             required_contract=contract, builtin_version=builtin_version,
                             risk_acceptance=(authorization or {}).get("acceptance"))
    assert conclusions is not None
    if inputs.policy is not None:
        check(root, change, inputs=inputs)  # unmet obligations fail before anything is written
        checkpoint = knowledge_trace(resolve_commit(root))
    else:
        checkpoint = inactive_knowledge_checkpoint()
    lineage = _approval_lineage(change, approval, inputs.effective_lines)
    snapshot = make_snapshot(change, inputs, checkpoint, lineage)
    return make_v4(change_id=change, trusted_base=base, policy=policy_identity(side),
                   recognition_basis=bases, authorization=authorization,
                   check_conclusions=conclusions, lifecycle=snapshot)


def write_attestation(root: Path, change: str, *, log: ChangeLog | None = None) -> Path:
    """Write ``.harness/attestations/v4/<change>.jsonl`` (idempotent); `log` is the
    command's view of the Change (read when absent)."""
    record = build_attestation(root, change, log=log)
    out_path = root / attestation_path(change)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    content = serialize_v4(record)
    if not out_path.exists() or out_path.read_bytes() != content:
        out_path.write_bytes(content)
    return out_path


# --------------------------------------------------------------------------- #
# Verification
# --------------------------------------------------------------------------- #
@dataclass
class AttestationVerdict:
    ok: bool
    blockers: list[str] = field(default_factory=list)
    subjects: list[str] = field(default_factory=list)
    covered: list[str] = field(default_factory=list)
    attestations: list[str] = field(default_factory=list)
    attestation_paths: dict[str, str] = field(default_factory=dict)
    independence: dict[str, dict[str, Any]] = field(default_factory=dict)
    gate_bypasses: dict[str, dict[str, Any]] = field(default_factory=dict)
    policy_basis: dict[str, Any] = field(default_factory=dict)
    delivery_decisions: dict[str, dict[str, Any]] = field(default_factory=dict)


def _is_attestation_path(canonical: str) -> bool:
    # Only actual attestation EVIDENCE (.jsonl) is exempt from the subject set.
    # A non-.jsonl file committed under the dir (e.g. .harness/attestations/x.py)
    # must stay a subject requiring coverage -- otherwise it would be neither
    # subject nor evidence and escape the gate entirely (fail-OPEN).
    return is_attestation_path(canonical)


def _v4_slug(path: str) -> str | None:
    if posixpath.dirname(path) != DIRECTORY or not path.endswith(".jsonl"):
        return None
    return posixpath.basename(path)[: -len(".jsonl")]


def _policy_basis(root: Path, base: str, *, repository_id: str | None,
                  target_ref: str | None) -> dict[str, Any]:
    from keepsail.core.attestation_v4 import policy_identity
    from keepsail.core.risk_boundary import read_checks, read_policy_side
    from keepsail.core.scope_match import resolve_commit

    commit = resolve_commit(root, base)
    side = read_policy_side(root, commit)
    if side.v2 is not None:
        from keepsail.core.effective_policy import load_effective_v2

        checks_digest = load_effective_v2(root, commit).checks["digest"]
    else:
        checks_digest = read_checks(root, commit, strict=False)["digest"]
    # The committed base is the effective policy; identities, when supplied by
    # the host workflow, are reported as given.
    return {"trusted_base": commit, **policy_identity(side),
            "required_checks_digest": checks_digest, "source": "committed-trusted-base",
            "repository_id": repository_id, "target_ref": target_ref}


def verify_attestations(
    root: Path,
    diff_entries: list[DiffEntry],
    *,
    base: str,
    head: str,
    repository_id: str | None = None,
    target_ref: str | None = None,
) -> AttestationVerdict:
    """Core merge-gate verdict. Fail-closed: any blocker -> not ok.

    A subject file (every changed path that is not attestation evidence) passes
    only if it is in the validated coverage of an ``attestation/v4`` record
    newly ADDED in this diff that covers at least one subject of this diff.
    """
    from keepsail.core.git_objects import regular_blob_bytes

    blockers: list[str] = []
    subjects: set[str] = set()
    added: list[tuple[str, str]] = []
    touches_evidence = False
    for e in diff_entries:
        for p in e.paths:
            if not _is_attestation_path(p):
                subjects.add(p)
                continue
            touches_evidence = True
            slug = _v4_slug(p)
            if slug is None:
                blockers.append(f"old-format attestation {p} ({e.status}): {OLD_FORMAT_MESSAGE}")
            elif e.status != "A":
                blockers.append(f"attestation file changed with status {e.status!r} (only "
                                f"newly-ADDED attestations are allowed): {list(e.paths)}")
            else:
                added.append((slug, p))

    covered: set[str] = set()
    validated: list[str] = []
    validated_paths: dict[str, str] = {}
    independence: dict[str, dict[str, Any]] = {}
    gate_bypasses: dict[str, dict[str, Any]] = {}
    delivery_decisions: dict[str, dict[str, Any]] = {}
    policy_basis: dict[str, Any] = {}
    if subjects or touches_evidence:
        try:
            policy_basis = _policy_basis(root, base, repository_id=repository_id,
                                         target_ref=target_ref)
        except (ApprovalError, GitScopeError, ValueError, TypeError) as exc:
            blockers.append(f"trusted review policy cannot be read: {exc}")
    for slug, relative in added:
        if sum(s == slug for s, _ in added) != 1:
            blockers.append(f"attestation {slug}: ambiguous duplicate slug in the diff")
            continue
        if policy_basis == {}:
            continue  # the trusted policy is unreadable; reported once above
        try:
            record = parse_v4_line(regular_blob_bytes(root, head, relative))
            if record["change_id"] != slug:
                raise ApprovalError("filename and Change differ")
            result = verify_v4_delivery(root, record, base=base, head=head,
                                        entries=diff_entries)
        except (ApprovalError, GitScopeError, OSError, ValueError, KeyError, TypeError) as exc:
            prefix = f"attestation {slug}: "
            blockers.append(prefix + str(exc).replace(prefix, ""))
            continue
        this_covered = set(result["coverage"])
        if not (this_covered & subjects):
            blockers.append(f"attestation {slug}: its coverage includes no file in this diff "
                            "(stale or forward-planted)")
            continue
        covered |= this_covered
        validated.append(slug)
        validated_paths[slug] = relative
        independence[slug] = result["independence"]
        gate_bypasses[slug] = result["gate_bypass"]
        delivery_decisions[slug] = {
            "trusted_base": result["trusted_base"],
            "policy_version": result["policy_version"],
            "policy_digest": result["policy_digest"],
            "code_review_required": result["code_review_required"],
            "reason": result["code_review_reason"],
            "required_checks_digest": result["required_checks_digest"],
            "required_checks": result["required_checks"],
            "required_project_checks": result["required_project_checks"],
            "required_total_checks": result["required_total_checks"],
            "builtin_checks_version": result["builtin_checks_version"],
            "candidate_workflows": result["candidate_workflows"],
            "risk_boundary": result.get("risk_boundary"),
        }

    if subjects and policy_basis:
        from keepsail.core.transition_guard import risk_boundary_change_required

        try:
            if (risk_boundary_change_required(root, base=base, head=head, changed_paths=subjects)
                    and not any(delivery.get("risk_boundary")
                                for delivery in delivery_decisions.values())):
                blockers.append("a change to the recognition policy or required checks needs a "
                                "verified attestation carrying the owner's policy acceptance")
        except (ApprovalError, GitScopeError, ValueError, KeyError, TypeError) as exc:
            blockers.append(f"delivery obligations are invalid: {exc}")
    for f in sorted(subjects - covered):
        blockers.append(f"changed file not covered by any complete lifecycle: {f}")

    return AttestationVerdict(
        ok=not blockers,
        blockers=blockers,
        subjects=sorted(subjects),
        covered=sorted(covered),
        attestations=validated,
        attestation_paths=validated_paths,
        independence=independence,
        gate_bypasses=gate_bypasses,
        policy_basis=policy_basis,
        delivery_decisions=delivery_decisions,
    )
