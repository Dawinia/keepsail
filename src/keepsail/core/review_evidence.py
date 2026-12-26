"""External review conclusions: their shape, references and supersession."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from keepsail.core.canonical_record import ApprovalError, digest_record

EVIDENCE_VERSION = "review-evidence/v1"
REVIEW_REFERENCE_VERSION = "review-reference/v2"


def validate_evidence(value: object, *, change_id: str | None = None) -> dict[str, Any]:
    """Validate the mechanical portion of a review evidence record."""
    if not isinstance(value, dict):
        raise ApprovalError("review evidence must be an object")
    if value.get("version") != EVIDENCE_VERSION:
        raise ApprovalError("unrecognized review evidence version")
    required = ("evidence_id", "kind", "subject_id", "decision", "process", "issuer")
    if any(not isinstance(value.get(key), str) or not value[key] for key in required[:4]):
        raise ApprovalError("review evidence needs evidence_id, kind, subject_id, and decision")
    if value["kind"] not in {"plan", "code"}:
        raise ApprovalError("review evidence kind must be plan or code")
    if value["decision"] not in {"approve", "reject"}:
        raise ApprovalError("review evidence decision must be approve or reject")
    process = value.get("process")
    if not isinstance(process, dict) or not all(
        isinstance(process.get(key), str) and process[key] for key in ("id", "version")
    ):
        raise ApprovalError("review evidence needs a process id and version")
    if not isinstance(value.get("issuer"), str) or not value["issuer"]:
        raise ApprovalError("review evidence needs an issuer")
    provenance = value.get("provenance")
    if not isinstance(provenance, dict):
        raise ApprovalError("review evidence needs provenance")
    if change_id is not None and provenance.get("change_id") not in {None, change_id}:
        raise ApprovalError("review evidence provenance belongs to another Change")
    supersedes = value.get("supersedes")
    if supersedes is not None and (not isinstance(supersedes, str) or not supersedes):
        raise ApprovalError("review evidence supersedes must be a non-empty evidence_id")
    subject = value.get("subject_id")
    if not isinstance(subject, str) or not subject:
        raise ApprovalError("review evidence needs a subject identifier")
    return dict(value)


def evidence_digest(evidence: dict[str, Any]) -> str:
    return digest_record(evidence)


def resolve_review_reference(
    payload: dict[str, Any], available: Iterable[dict[str, Any]], *, change_id: str,
    kind: str, decision: str, subject_id: str,
) -> dict[str, Any]:
    """Resolve an explicit v2 milestone against preceding imported conclusions."""
    if payload.get("review_reference_version") != REVIEW_REFERENCE_VERSION:
        raise ApprovalError("unsupported review reference version")
    if "evidence" in payload:
        raise ApprovalError("v2 review milestones reference evidence; they do not repeat its body")
    identifier, digest = payload.get("evidence_id"), payload.get("evidence_digest")
    if not isinstance(identifier, str) or not identifier or not isinstance(digest, str):
        raise ApprovalError("review reference needs evidence_id and digest")
    matches = [e for e in available if e.get("evidence_id") == identifier]
    if len(matches) != 1:
        raise ApprovalError("review reference is missing or ambiguous")
    evidence = validate_evidence(matches[0], change_id=change_id)
    if evidence_digest(evidence) != digest:
        raise ApprovalError("review reference digest mismatch")
    if (evidence["kind"] != kind or evidence["decision"] != decision
            or evidence["subject_id"] != subject_id):
        raise ApprovalError("review reference conclusion belongs to another outcome or subject")
    return evidence


def validate_evidence_reuse(
    evidence: dict[str, Any], prior: Iterable[dict[str, Any]], *, subject_id: str
) -> str:
    """Return ``new``, ``idempotent`` or raise for conflicting reuse."""
    validated = validate_evidence(evidence)
    if validated["subject_id"] != subject_id:
        raise ApprovalError("review evidence targets a different subject")
    current_digest = evidence_digest(validated)
    for old in prior:
        if old.get("evidence_id") != validated["evidence_id"]:
            continue
        if evidence_digest(old) != current_digest:
            raise ApprovalError("evidence_id was reused with different content")
        return "idempotent"
    validate_evidence_supersession(validated, prior)
    return "new"


def validate_evidence_supersession(
    evidence: dict[str, Any], prior: Iterable[dict[str, Any]]
) -> None:
    """Require replacements to name the latest conclusion for their subject."""
    validated = validate_evidence(evidence)
    same_subject = [
        item
        for item in prior
        if isinstance(item, dict) and item.get("subject_id") == validated["subject_id"]
    ]
    supersedes = validated.get("supersedes")
    if not same_subject:
        if supersedes is not None:
            raise ApprovalError(
                "review evidence supersedes a subject with no current conclusion"
            )
        return
    current = same_subject[-1]
    if supersedes != current.get("evidence_id"):
        raise ApprovalError(
            "a new conclusion for this subject must explicitly supersede the current conclusion"
        )


__all__ = [
    "EVIDENCE_VERSION",
    "evidence_digest",
    "validate_evidence",
    "validate_evidence_reuse",
    "validate_evidence_supersession",
]
