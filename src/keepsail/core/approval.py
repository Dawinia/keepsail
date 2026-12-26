"""What a plan approval authorizes, judged from values.

These predicates answer the questions the writer, the CLI and the merge gate must
answer alike: is an approval well formed, which prior approvals does it continue,
does an implementation assessment belong to it, and where does the plan review of a
Change stand. They read no file, start no process and execute no reviewer. The
records they judge come from `subjects`, `review_evidence` and `recognition`.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Literal

from keepsail.core.canonical_record import ApprovalError, _pairs
from keepsail.core.state import TERMINAL_STATES, ChangeState
from keepsail.core.subjects import PLAN_SUBJECT_VERSION, missing_coverage, validate_plan_subject


def approval_record(
    *, subject: dict[str, Any], evidence_id: str, evidence_digest: str, skipped: bool = False
) -> dict[str, Any]:
    """Return the compact approval reference stored on a lifecycle event."""
    validated = validate_plan_subject(subject)
    if skipped:
        raise ApprovalError("a skipped conclusion cannot create plan authority")
    return {
        "version": PLAN_SUBJECT_VERSION,
        "approval_id": f"approval:{evidence_id}",
        "evidence_id": evidence_id,
        "evidence_digest": evidence_digest,
        "subject_id": validated["subject_id"],
        "change_id": validated["change_id"],
        "subject": validated,
        "skipped": bool(skipped),
    }


def validate_approval(value: object, *, change_id: str | None = None) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ApprovalError("approval must be an object")
    if value.get("version") != PLAN_SUBJECT_VERSION:
        raise ApprovalError("unrecognized approval version")
    if not isinstance(value.get("approval_id"), str) or not value["approval_id"]:
        raise ApprovalError("approval needs an approval_id")
    subject = validate_plan_subject(value.get("subject"), change_id=change_id)
    if value.get("subject_id") != subject["subject_id"]:
        raise ApprovalError("approval subject_id does not match its subject")
    if value.get("change_id") != subject["change_id"]:
        raise ApprovalError("approval change_id does not match its subject")
    if value.get("skipped") is True:
        raise ApprovalError("a skipped conclusion cannot create plan authority")
    if not isinstance(value.get("evidence_id"), str) or not value["evidence_id"]:
        raise ApprovalError("approval needs an evidence_id")
    if not isinstance(value.get("evidence_digest"), str) or not value["evidence_digest"]:
        raise ApprovalError("approval needs an evidence digest")
    if value["approval_id"] != f"approval:{value['evidence_id']}":
        raise ApprovalError("approval_id must be derived from evidence_id")
    return dict(value)


def continued_approval_lineage(
    approval: dict[str, Any], lineage: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Project only explicitly continued frozen artifacts; uncertainty keeps full text.

    This validates the reviewed declaration's bindings, not its substantive claim
    of completeness. Neither a disk file nor a heading can replace an obligation.
    """
    import re

    subject = validate_approval(approval)["subject"]
    declarations: list[tuple[str, str]] = []
    for artifact in subject["artifacts"]:
        blocks = re.findall(
            r"^```keepsail-obligation-continuation\s*\n(.*?)^```\s*$",
            artifact["content"], re.MULTILINE | re.DOTALL,
        )
        declarations.extend((artifact["path"], block) for block in blocks)
    if len(declarations) != 1:
        return lineage
    try:
        path, text = declarations[0]
        declaration = json.loads(text, object_pairs_hook=_pairs)
        if not isinstance(declaration, dict) or set(declaration) != {
            "schema_version", "current_artifact", "scope", "prior_approval", "fallback",
            "prior_approvals",
        }:
            return lineage
        if (declaration["schema_version"] != "obligation-continuation/v1"
                or declaration["current_artifact"] != path
                or declaration["scope"] != (
                    "all-current-obligations-with-explicit-historical-replacements")
                or declaration["fallback"] != "retain-full-uncovered-lineage"
                or declaration["prior_approval"] != subject.get("prior_approval")):
            return lineage
        current = {a["path"]: a for a in subject["artifacts"]}
        prior = {a["approval_id"]: validate_approval(a) for a in lineage}
        covered: dict[tuple[str, str], dict[str, Any]] = {}
        rows = declaration["prior_approvals"]
        if not isinstance(rows, list):
            return lineage
        seen = set()
        for row in rows:
            if set(row) != {"approval_id", "subject_id", "artifacts"}:
                return lineage
            aid = row["approval_id"]
            if aid in seen or aid not in prior or row["subject_id"] != prior[aid]["subject_id"]:
                return lineage
            seen.add(aid)
            originals = {a["path"]: a for a in prior[aid]["subject"]["artifacts"]}
            if not isinstance(row["artifacts"], list):
                return lineage
            for item in row["artifacts"]:
                origin, target = originals.get(item["path"]), current.get(item["continued_in"])
                if (origin is None or target is None or item["digest"] != origin["digest"]
                        or (aid, item["path"]) in covered):
                    return lineage
                if item["coverage"] == "entire-artifact-unchanged":
                    if (set(item) != {"path", "digest", "continued_in", "coverage"}
                            or target["digest"] != origin["digest"]):
                        return lineage
                elif item["coverage"] == "all-current-obligations":
                    expected = {c["id"] for c in subject["commitments"]
                                if c["artifact_path"] == target["path"]}
                    if (set(item) != {"path", "digest", "continued_in", "coverage", "commitments"}
                            or not expected or not isinstance(item["commitments"], list)
                            or len(set(item["commitments"])) != len(item["commitments"])
                            or set(item["commitments"]) != expected):
                        return lineage
                else:
                    return lineage
                covered[aid, item["path"]] = item
        if any((previous["approval_id"], artifact["path"]) not in covered
               for previous in lineage for artifact in previous["subject"]["artifacts"]):
            return lineage
        result = []
        for previous in lineage:
            aid = previous["approval_id"]
            artifacts = []
            for artifact in previous["subject"]["artifacts"]:
                binding = covered.get((aid, artifact["path"]))
                artifacts.append({**{k: v for k, v in artifact.items() if k != "content"},
                                  "continuation": binding} if binding else artifact)
            result.append({
                "schema_version": "approval-lineage-projection/v1",
                "approval_id": aid, "subject_id": previous["subject_id"],
                "evidence_id": previous["evidence_id"],
                "evidence_digest": previous["evidence_digest"],
                "prior_approval": previous["subject"].get("prior_approval"),
                "artifacts": artifacts,
            } if all((aid, a["path"]) in covered
                     for a in previous["subject"]["artifacts"]) else previous)
        return result
    except (ValueError, KeyError, TypeError):
        return lineage


def validate_retained_lineage(approval: dict[str, Any], lineage: object) -> None:
    """Normalize malformed external lineage into an explicit validation failure."""
    if not isinstance(lineage, list) or any(not isinstance(row, dict) for row in lineage):
        raise ApprovalError("retained approval lineage must be a list of objects")
    try:
        _validate_retained_lineage(approval, lineage)
    except ApprovalError:
        raise
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as exc:
        raise ApprovalError("invalid retained approval lineage structure") from exc


def _validate_retained_lineage(approval: dict[str, Any], lineage: list[dict[str, Any]]) -> None:
    """Validate the public continuation index against the current reviewed text.

    An indexed prior subject is historical identity, not a claim that its former
    source bytes can be reconstructed. An uncovered approval stays complete.
    """
    import re

    subject = validate_approval(approval)["subject"]
    declarations = []
    for artifact in subject["artifacts"]:
        for block in re.findall(r"^```keepsail-obligation-continuation\s*\n(.*?)^```\s*$",
                                artifact["content"], re.MULTILINE | re.DOTALL):
            declarations.append((artifact["path"], json.loads(block, object_pairs_hook=_pairs)))
    declaration = declarations[0][1] if len(declarations) == 1 else None
    if declaration is not None and not isinstance(declaration, dict):
        raise ApprovalError("retained continuation must be an object")
    current = {a["path"]: a for a in subject["artifacts"]}
    prior_id = subject.get("prior_approval")
    seen = set()
    for previous in lineage:
        if previous.get("approval_id") != prior_id or prior_id in seen:
            raise ApprovalError("missing, unordered or cyclic retained approval lineage")
        seen.add(prior_id)
        if previous.get("schema_version") is None:
            checked = validate_approval(previous, change_id=approval["change_id"])
            prior_id = checked["subject"].get("prior_approval")
            continue
        if (previous.get("schema_version") != "approval-lineage-projection/v1"
                or declaration is None
                or declaration.get("schema_version") != "obligation-continuation/v1"
                or declaration.get("current_artifact") != declarations[0][0]
                or declaration.get("prior_approval") != subject.get("prior_approval")
                or declaration.get("fallback") != "retain-full-uncovered-lineage"
                or declaration.get("scope") != (
                    "all-current-obligations-with-explicit-historical-replacements")):
            raise ApprovalError("retained lineage lacks a reviewed continuation")
        prior_rows = declaration.get("prior_approvals")
        if not isinstance(prior_rows, list) or any(not isinstance(row, dict) for row in prior_rows):
            raise ApprovalError("retained continuation needs prior approval objects")
        rows = [row for row in prior_rows if row["approval_id"] == prior_id]
        if len(rows) != 1 or rows[0]["subject_id"] != previous.get("subject_id"):
            raise ApprovalError("retained prior subject does not match continuation")
        bindings = {item["path"]: item for item in rows[0]["artifacts"]}
        if len(bindings) != len(rows[0]["artifacts"]) or set(bindings) != {
            a["path"] for a in previous["artifacts"]
        }:
            raise ApprovalError("retained lineage artifact set mismatch")
        for artifact in previous["artifacts"]:
            item = bindings[artifact["path"]]
            target = current.get(item["continued_in"])
            if (item != artifact.get("continuation") or item["digest"] != artifact.get("digest")
                    or "content" in artifact or target is None):
                raise ApprovalError("retained artifact binding mismatch")
            if item["coverage"] == "entire-artifact-unchanged":
                valid = target["digest"] == item["digest"]
            elif item["coverage"] == "all-current-obligations":
                expected = {c["id"] for c in subject["commitments"]
                            if c["artifact_path"] == target["path"]}
                valid = bool(expected) and set(item["commitments"]) == expected
            else:
                valid = False
            if not valid:
                raise ApprovalError("retained continuation target mismatch")
        prior_id = previous.get("prior_approval")
    if prior_id:
        raise ApprovalError("retained prior approval is unavailable")
    if any(p.get("schema_version") == "approval-lineage-projection/v1" for p in lineage):
        if declaration is None or [p["approval_id"] for p in lineage] != [
            row["approval_id"] for row in declaration["prior_approvals"]
        ]:
            raise ApprovalError("retained continuation omits a declared historical approval")


def validate_implementation_assessment(
    value: object, *, approval: dict[str, Any], change_id: str
) -> dict[str, Any]:
    """Validate the auditable shape of an implementation assessment.

    This predicate checks references and completeness only.  Fields such as
    ``within_approval`` are deliberately not treated as semantic proof.
    """
    if not isinstance(value, dict):
        raise ApprovalError("implementation assessment must be an object")
    if value.get("change_id") != change_id:
        raise ApprovalError("implementation assessment belongs to another Change")
    if value.get("approval_id") != approval.get("approval_id"):
        raise ApprovalError("implementation assessment uses a different plan approval")
    affected = value.get("affected_commitments")
    if not isinstance(affected, list) or not affected or not all(
        isinstance(item, str) and item for item in affected
    ):
        raise ApprovalError("implementation assessment needs affected commitment ids")
    subject = validate_plan_subject(approval.get("subject"), change_id=change_id)
    available = {
        item["id"]
        for item in subject.get("commitments", [])
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    if not available:
        raise ApprovalError("implementation assessment has no plan commitments to reference")
    if any(item not in available for item in affected):
        raise ApprovalError("implementation assessment references an unknown commitment")
    conclusion = value.get("conclusion")
    if not isinstance(conclusion, str) or not conclusion.strip():
        raise ApprovalError("implementation assessment needs a conclusion")
    reasons = value.get("reasons")
    if not isinstance(reasons, list) or not reasons or not all(
        isinstance(item, str) and item.strip() for item in reasons
    ):
        raise ApprovalError("implementation assessment needs non-empty reasons")
    references = value.get("references")
    if not isinstance(references, list) or not references:
        raise ApprovalError("implementation assessment needs implementation references")
    for reference in references:
        if isinstance(reference, str) and reference.strip():
            continue
        if isinstance(reference, dict) and any(
            isinstance(reference.get(key), str) and reference[key].strip()
            for key in ("path", "file", "implementation", "ref")
        ):
            continue
        raise ApprovalError(
            "implementation assessment references need a path or implementation ref"
        )
    return dict(value)


def implementation_record_problems(state: ChangeState, code_subject: object = None) -> list[str]:
    """What the recorded implementation lacks for a completion under the current approval.

    An assessment belongs to one approval, so one made for an earlier approval does not
    count. With CODE_SUBJECT, the recorded coverage must also name each of its paths.
    """
    approval_id = (state.effective_approval or {}).get("approval_id")
    problems = []
    if not any(item.get("approval_id") == approval_id for item in state.implementation_assessments):
        problems.append("missing implementation assessment for the current plan approval; "
                        "record it with `keepsail implementation record`")
    if not state.coverage_manifest:
        problems.append("implementation coverage omits a changed file "
                        "(no actual coverage recorded)")
    elif code_subject is not None:
        missing = missing_coverage(code_subject, state.coverage_manifest)
        if missing:
            problems.append("implementation coverage omits a changed file: " + ", ".join(missing))
    return problems


def plan_approval_is_applicable(
    value: object, *, change_id: str, pending_candidate: object | None = None
) -> bool:
    try:
        approval = validate_approval(value, change_id=change_id)
    except ApprovalError:
        return False
    if pending_candidate is None:
        return True
    # A pending candidate is not itself a revocation: B1 remains usable for
    # implementation.  Completion predicates separately require disposition.
    return bool(approval.get("approval_id"))


def has_unresolved_candidate(state: object) -> bool:
    candidate = getattr(state, "pending_revision", None)
    if isinstance(candidate, dict):
        return candidate.get("status") in {None, "pending", "rejected"}
    return False


PlanReviewSituation = Literal["awaiting", "concluded", "withdrawn", "not_submitted", "finished"]


@dataclass(frozen=True)
class PlanReviewStanding:
    """Where a Change's plan review stands.

    The one judgement behind both `review import` (which conclusion a plan may take) and
    `knowledge export --for plan` (whether a plan awaits its review). Except for a
    finished Change it does not depend on the lifecycle state: a revision submitted
    during implementation awaits review like a first plan does.
    """

    subject: dict[str, Any] | None
    """The current candidate; the approved subject once approval has consumed it."""
    conclusion_id: str | None
    """The latest conclusion on that subject, which a further one must supersede."""
    concluded: bool
    withdrawn: bool
    finished: bool

    @property
    def situation(self) -> PlanReviewSituation:
        if self.finished:
            return "finished"
        if self.subject is None:
            return "not_submitted"
        if self.withdrawn:
            return "withdrawn"
        return "concluded" if self.concluded else "awaiting"


def plan_review_standing(state: object) -> PlanReviewStanding:
    """Judge a Change's plan review from its derived state (see PlanReviewStanding)."""
    candidate = getattr(state, "pending_revision", None)
    status = candidate.get("status") if isinstance(candidate, dict) else None
    subject = candidate.get("subject") if isinstance(candidate, dict) else None
    if not isinstance(subject, dict):
        # Approval clears the candidate; what was reviewed is the approved subject.
        approval = getattr(state, "effective_approval", None)
        subject = approval.get("subject") if isinstance(approval, dict) else None
        status = "approved"
    if not isinstance(subject, dict):
        subject = None
    prior = [item.get("evidence_id") for item in getattr(state, "evidence_references", [])
             if subject is not None and isinstance(item, dict)
             and item.get("subject_id") == subject.get("subject_id")]
    return PlanReviewStanding(
        subject=subject,
        conclusion_id=prior[-1] if prior else None,
        concluded=subject is not None and (bool(prior) or status != "pending"),
        withdrawn=status == "withdrawn",
        finished=getattr(state, "current_state", None) in TERMINAL_STATES,
    )


def authorizing_event(event_type: str) -> bool:
    return event_type in {
        "plan_approved",
        "implementation_started",
        "implementation_restarted",
        "implementation_invalidated",
        "implementation_complete",
        "code_review_passed",
        "code_review_not_required",
        "merged",
        "code_review_failed",
        "plan_rejected",
    }


__all__ = [
    "PlanReviewStanding",
    "approval_record",
    "authorizing_event",
    "has_unresolved_candidate",
    "implementation_record_problems",
    "plan_approval_is_applicable",
    "plan_review_standing",
    "validate_approval",
    "validate_implementation_assessment",
]
