"""The one delivery record: ``attestation/v4`` and its offline merge-gate verification.

One canonical JSON line committed at ``.harness/attestations/v4/<change>.jsonl``.
It binds the trusted base, the trusted recognition policy (or its absence),
the plan/code recognition bases, the owner's recorded policy acceptance when
the delivery changes a risk boundary, the required-check conclusions and the
derived lifecycle snapshot of the Change.

One verification path covers every policy situation of the trusted base:

* no enabled recognition policy -- the lifecycle, knowledge, check, bypass and
  skip obligations; plan scope is the coverage (no review recognition exists);
* ``review-recognition/v1`` -- additionally recognized plan and code review
  evidence, the recomputed code subject and its manifest, actual coverage and,
  for a risk-boundary change, the plan declaration and the owner's acceptance;
* ``review-recognition/v2`` -- the same, with code review or the no-review
  binding as the policy requires and its built-in check contract.

Everything is read from committed Git objects: no network, no host API.  The
effective policy and the required checks are read directly from the trusted
base commit.  Whether the trusted base itself passed the gate is the host's
branch protection and CI responsibility.
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from keepsail.core.approval import (
    ApprovalError,
    canonical_json,
    digest_record,
    evidence_is_recognized,
    validate_approval,
    validate_code_subject,
)
from keepsail.core.attestation_format import SCHEMA as SNAPSHOT_SCHEMA
from keepsail.core.attestation_format import expand_snapshot
from keepsail.core.attestation_replay import (
    _knowledge_attestation,
    _new_contract_blockers,
    _review_reference_blockers,
    check_recognized_attestation,
    code_subject_blockers,
    derive_independence,
    events_from_replay,
    gate_bypass_disclosure,
)
from keepsail.core.check_conclusions import validate_conclusions, verify_check_conclusions
from keepsail.core.completion_transaction import wrap_derived_completion
from keepsail.core.delivery_policy import verify_v2_review_evidence
from keepsail.core.git_diff import DiffEntry, canonical_path, parse_name_status_z
from keepsail.core.git_objects import regular_blob_bytes
from keepsail.core.reducer import derive_state
from keepsail.core.risk_boundary import (
    PolicySide,
    RiskBoundary,
    delivery_risk_boundary,
    read_checks,
    read_policy_side,
    require_matching_acceptance,
    require_risk_boundary_declaration,
    validate_authorization_record,
)
from keepsail.core.scope_match import resolve_commit

SCHEMA = "attestation/v4"
DIRECTORY = ".harness/attestations/v4"
POLICY_VERSIONS = frozenset({"review-recognition/v1", "review-recognition/v2"})
NO_POLICY_BUILTIN = "keepsail-baseline/v1"
_KEYS = frozenset({"schema_version", "change_id", "trusted_base", "policy",
                   "recognition_basis", "authorization", "check_conclusions", "lifecycle",
                   "digest"})
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_COMMIT = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
_CHANGE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")


def attestation_path(change: str) -> str:
    """The repository-relative path of a Change's record."""
    return f"{DIRECTORY}/{change}.jsonl"


# --------------------------------------------------------------------------- #
# Envelope
# --------------------------------------------------------------------------- #
def _pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in items:
        if key in result:
            raise ApprovalError("duplicate attestation key")
        result[key] = value
    return result


def policy_identity(side: PolicySide) -> dict[str, str | None]:
    """The ``policy`` field for one trusted base: its enabled version and digest, or none."""
    if side.state != "enabled":
        return {"version": None, "policy_digest": None}
    version = "review-recognition/v1" if side.v1 is not None else "review-recognition/v2"
    return {"version": version, "policy_digest": side.digest}


def _validate_policy(value: object) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != {"version", "policy_digest"}:
        raise ApprovalError("attestation policy must name its version and digest")
    if value["version"] is None:
        if value["policy_digest"] is not None:
            raise ApprovalError("an attestation without a recognition policy has no digest")
    elif (value["version"] not in POLICY_VERSIONS or not isinstance(value["policy_digest"], str)
          or _SHA256.fullmatch(value["policy_digest"]) is None):
        raise ApprovalError("invalid attestation recognition policy")
    return value


def _validate_bases(value: object, policy: dict[str, Any]) -> None:
    if not isinstance(value, dict) or set(value) != {"plan", "code"}:
        raise ApprovalError("attestation needs separate plan and code recognition bases")
    if policy["version"] is None:
        if value["plan"] is not None or value["code"] is not None:
            raise ApprovalError("recognition bases need a trusted recognition policy")
        return
    expected = {"mode": "current", "policy_digest": policy["policy_digest"]}
    if value["plan"] != expected:
        raise ApprovalError("plan recognition basis does not match the trusted policy")
    if value["code"] is not None and value["code"] != expected:
        raise ApprovalError("code recognition basis does not match the trusted policy")


def validate_v4(value: object) -> dict[str, Any]:
    """Check the envelope's structure and self-consistency; this grants no authority."""
    if (not isinstance(value, dict) or set(value) != _KEYS
            or value["schema_version"] != SCHEMA):
        raise ApprovalError("invalid attestation/v4 envelope")
    change, base = value["change_id"], value["trusted_base"]
    if (not isinstance(change, str) or not change or not isinstance(base, str)
            or _COMMIT.fullmatch(base) is None):
        raise ApprovalError("invalid attestation Change or trusted base")
    # The Change id names the record's path, so it must be one safe path component
    # (the kebab-case slug alphabet; historical ids may be shorter than a new slug).
    if _CHANGE.fullmatch(change) is None or len(change) > 80:
        raise ApprovalError("invalid attestation Change")
    content = {key: item for key, item in value.items() if key != "digest"}
    if value["digest"] != digest_record(content):
        raise ApprovalError("attestation digest mismatch")
    policy = _validate_policy(value["policy"])
    _validate_bases(value["recognition_basis"], policy)
    authorization = value["authorization"]
    if authorization is not None and not isinstance(authorization, dict):
        raise ApprovalError("attestation authorization must be an object or null")
    validate_conclusions(value["check_conclusions"])
    snapshot = value["lifecycle"]
    if (not isinstance(snapshot, dict) or snapshot.get("schema_version") != SNAPSHOT_SCHEMA
            or snapshot.get("change_id") != change):
        raise ApprovalError("attestation lifecycle snapshot does not match the Change")
    if snapshot.get("digest") != digest_record(
            {k: v for k, v in snapshot.items() if k != "digest"}):
        raise ApprovalError("attestation lifecycle snapshot digest does not match")
    return dict(value)


def make_v4(*, change_id: str, trusted_base: str, policy: dict[str, Any],
            recognition_basis: dict[str, Any], authorization: dict[str, Any] | None,
            check_conclusions: dict[str, Any], lifecycle: dict[str, Any]) -> dict[str, Any]:
    body = {"schema_version": SCHEMA, "change_id": change_id, "trusted_base": trusted_base,
            "policy": policy, "recognition_basis": recognition_basis,
            "authorization": authorization, "check_conclusions": check_conclusions,
            "lifecycle": lifecycle}
    return validate_v4({**body, "digest": digest_record(body)})


def serialize_v4(record: dict[str, Any]) -> bytes:
    return (canonical_json(record) + "\n").encode("utf-8")


def parse_v4_line(data: bytes) -> dict[str, Any]:
    """Strict parse of one committed record: one canonical JSON line, unique keys."""
    if not data.endswith(b"\n") or data.count(b"\n") != 1:
        raise ApprovalError("attestation must be one complete JSON line")
    try:
        value = json.loads(data.decode("utf-8"), object_pairs_hook=_pairs)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ApprovalError("invalid attestation JSON") from exc
    result = validate_v4(value)
    if serialize_v4(result) != data:
        raise ApprovalError("attestation JSON is not canonical")
    return result


# --------------------------------------------------------------------------- #
# Offline verification
# --------------------------------------------------------------------------- #
def diff_entries(root: Path, base_sha: str, head_sha: str) -> list[DiffEntry]:
    try:
        raw_diff = subprocess.check_output(
            ["git", "diff", "--name-status", "-z", "--find-renames", f"{base_sha}...{head_sha}"],
            cwd=root,
        ).decode("utf-8")
        return parse_name_status_z(raw_diff)
    except (OSError, subprocess.CalledProcessError, UnicodeDecodeError, ValueError) as exc:
        raise ApprovalError(f"cannot inspect the Git diff: {exc}") from exc


def _require_committed_record(root: Path, record: dict[str, Any], entries: Sequence[DiffEntry],
                              head_sha: str) -> None:
    path = attestation_path(record["change_id"])
    if not any(entry.status == "A" and entry.paths == (path,) for entry in entries):
        raise ApprovalError("the attestation must be newly added in the exact diff")
    if parse_v4_line(regular_blob_bytes(root, head_sha, path)) != record:
        raise ApprovalError("the attestation does not match the committed Git blob")


def _verify_authorization(record: dict[str, Any], approval: dict[str, Any],
                          boundary: RiskBoundary | None) -> dict[str, Any] | None:
    authorization = record["authorization"]
    change = record["change_id"]
    if boundary is None or not boundary.changed:
        if authorization is not None:
            raise ApprovalError("this delivery changes no obligations but carries a policy "
                                "acceptance")
        return None
    if authorization is None:
        raise ApprovalError("this delivery changes the recognition policy or required checks "
                            "and needs the owner's recorded policy acceptance")
    validate_authorization_record(authorization)
    require_risk_boundary_declaration(approval["subject"], change_id=change)
    require_matching_acceptance(boundary, authorization["acceptance"], change_id=change,
                                plan_subject_id=approval["subject_id"])
    return {"event_id": authorization["event_id"], "actor": authorization["actor"],
            "ts": authorization["ts"], "labels": boundary.labels,
            "obligation_changes": boundary.differences,
            "target_policy_digest": boundary.target.digest,
            "target_policy_state": boundary.target.state}


def _review_validator(side: PolicySide, record: dict[str, Any]) -> Any:
    """The recognition check the trusted base's policy applies to retained review evidence."""
    change = record["change_id"]

    def verify(evidence: dict[str, Any], kind: str) -> None:
        if not isinstance(record["recognition_basis"][kind], dict):
            raise ApprovalError(f"missing {kind} recognition basis")
        if side.v1 is not None:
            provenance = evidence.get("provenance")
            if (not evidence_is_recognized(evidence, side.v1)
                    or not isinstance(provenance, dict)
                    or provenance.get("policy_digest") != side.v1.policy_digest):
                raise ApprovalError("review is not recognized by the trusted v1 policy")
            return
        assert side.v2 is not None
        recognition = side.v2.recognition_for(kind)
        if recognition is None:
            raise ApprovalError("review is not recognized by the active policy")
        verify_v2_review_evidence(evidence, recognition, change_id=change)

    return verify


def verify_v4_delivery(root: Path, value: object, *, base: str, head: str,
                       entries: Sequence[DiffEntry] | None = None) -> dict[str, Any]:
    """Verify one committed delivery record against the trusted base, offline.

    Raises ``ApprovalError`` naming the first failed obligation family.
    """
    record = validate_v4(value)
    base_sha, head_sha = resolve_commit(root, base), resolve_commit(root, head)
    if record["trusted_base"] != base_sha:
        raise ApprovalError("the attestation is bound to a different trusted base; write it "
                            "again against the current target (`keepsail attest write`)")
    change = record["change_id"]
    if entries is None:
        entries = diff_entries(root, base_sha, head_sha)
    _require_committed_record(root, record, entries, head_sha)
    side = read_policy_side(root, base_sha)
    if record["policy"] != policy_identity(side):
        raise ApprovalError("the delivery does not use the trusted base's recognition policy")
    # Also without an enabled policy at the base: a required-check or workflow
    # change still needs the declaration and the owner's acceptance (plan C2.1).
    boundary: RiskBoundary | None = delivery_risk_boundary(root, base=base_sha, head=head_sha)
    snapshot = record["lifecycle"]
    approval = validate_approval(snapshot.get("approval"), change_id=change)
    code = validate_code_subject(snapshot.get("code_subject"), change_id=change)
    authorization = _verify_authorization(record, approval, boundary)
    if boundary is not None:
        required_contract = boundary.base_checks
    else:
        required_contract = read_checks(root, base_sha, strict=False)
    if side.v2 is not None:
        builtin_version = side.v2.builtin_checks_version
        required, reason = side.v2.review_requirement(code["manifest"])
    elif side.v1 is not None:
        builtin_version = NO_POLICY_BUILTIN
        required, reason = True, "trusted v1 policy requires code review for every delivery"
    else:
        builtin_version = NO_POLICY_BUILTIN
        required, reason = True, "no recognition policy in the trusted base"
    if side.state == "enabled" and (record["recognition_basis"]["code"] is None) != (
            not required):
        raise ApprovalError("code recognition basis disagrees with the trusted policy")
    with tempfile.TemporaryDirectory(prefix="keepsail-v4-delivery-") as temp:
        replay_path = Path(temp) / "lifecycle.jsonl"
        lines = expand_snapshot(snapshot)
        replay_path.write_text("\n".join(wrap_derived_completion(lines)) + "\n",
                               encoding="utf-8", newline="\n")
        state = derive_state(replay_path).get(change)
        if state is None:
            raise ApprovalError("the lifecycle snapshot has no matching Change")
        blockers = check_recognized_attestation(
            replay_path, change, builtin_version=builtin_version, repository_root=root,
            code_review_required=required)
        events = events_from_replay(replay_path, change)
        if side.state == "enabled":
            recognition = side.v1 if side.v1 is not None else (
                side.v2.recognition_for("plan") if side.v2 is not None else None)
            if recognition is None:
                raise ApprovalError("the trusted policy has no plan review process")
            blockers.extend(_new_contract_blockers(
                root, state, change, entries, recognition=recognition, base=base_sha,
                head=head_sha, attestation_path=replay_path,
                evidence_validator=_review_validator(side, record),
                code_review_required=required))
        else:
            blockers.extend(code_subject_blockers(
                root, state, change, entries, approval_id=str(approval["approval_id"]),
                base=base_sha, head=head_sha))
            blockers.extend(_review_reference_blockers(events, change))
        _knowledge_attestation(root, replay_path, state, base=base_sha, head=head_sha)
    disclosure = gate_bypass_disclosure(events)
    independence = derive_independence(events)
    if disclosure["undisclosed"]:
        blockers.append(
            f"the gate was bypassed {disclosure['undisclosed']} time(s) during this change "
            f"without disclosure (a deliberate `attest write {change} --disclose-gate-bypass "
            '"<reason>"` is required to merge)')
    for role, label in (("code_review", "code review"), ("plan_review", "plan review")):
        if independence[role]["skipped"] and not independence[role]["override"]:
            blockers.append(f"{label} was skipped without --override (a deliberate "
                            "`review skip --override --reason ...` is required to merge)")
    conclusions = record["check_conclusions"]
    if (conclusions["required_checks_digest"] != required_contract["digest"]
            or conclusions["builtin_checks_version"] != builtin_version):
        blockers.append("check conclusions were recorded for another required-check contract "
                        "or built-in baseline than the trusted base requires")
    acceptance = (record["authorization"] or {}).get("acceptance")
    checks_summary = verify_check_conclusions(
        root, record["check_conclusions"], trusted_base=base_sha, head=head_sha,
        required_contract=required_contract, builtin_version=builtin_version,
        risk_acceptance=acceptance)
    if blockers:
        raise ApprovalError("; ".join(blockers))
    coverage = [row["path"] for row in state.coverage_manifest
                if isinstance(row, dict) and isinstance(row.get("path"), str)]
    if side.state != "enabled" and not coverage:
        # No review recognition and no recorded coverage: the plan's declared scope.
        coverage = [canonical_path(path) for path in state.scope.get("files", [])
                    if isinstance(path, str)]
    return {"change": change, "trusted_base": base_sha, "head": head_sha,
            "policy_version": record["policy"]["version"],
            "policy_digest": record["policy"]["policy_digest"],
            "target_policy_digest": boundary.target.digest if boundary is not None else None,
            "required_checks_digest": required_contract["digest"],
            "required_checks": [{"source": item["source"], "id": item["id"]}
                                for item in required_contract["checks"]],
            **checks_summary,
            "builtin_checks_version": builtin_version,
            "code_review_required": required, "code_review_reason": reason,
            "coverage": coverage, "risk_boundary": authorization,
            "independence": independence, "gate_bypass": disclosure}
