"""Build plan and code subjects from the workspace and Git."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

from keepsail.core.canonical_record import ApprovalError, digest_record
from keepsail.core.git_subject import _relative_path, git_change_manifest
from keepsail.core.knowledge import report
from keepsail.core.scope_match import (
    GitScopeError,
    file_text_at_commit,
    merge_base_commit,
    resolve_commit,
)
from keepsail.core.subjects import (
    CODE_SUBJECT_VERSION,
    PLAN_SUBJECT_VERSION,
    artifact_digest,
    normalize_plan_text,
)


def _artifact_snapshot(root: Path, path: str, role: str, ref: str | None) -> dict[str, str]:
    relative = _relative_path(root, path)
    try:
        if ref is None:
            content = (root / relative).read_text(encoding="utf-8")
        else:
            content = file_text_at_commit(root, ref, relative)
    except (OSError, UnicodeDecodeError, GitScopeError) as exc:
        raise ApprovalError(f"cannot snapshot adopted artifact {relative!r}: {exc}") from exc
    normalized = normalize_plan_text(content)
    return {
        "path": relative,
        "role": role,
        "content": normalized,
        "digest": artifact_digest(normalized),
    }


def make_plan_subject(
    root: Path,
    *,
    change_id: str,
    artifacts: Iterable[tuple[str, str]],
    commitments: Iterable[dict[str, Any]],
    prior_approval: str | None = None,
    ref: str | None = None,
    scope: list[str] | None = None,
    knowledge_inputs: Any,
) -> dict[str, Any]:
    """Build an immutable plan subject from a finite adopted artifact set.

    scope is the estimate the plan_ready carrying this subject will leave in effect;
    the knowledge basis is computed under it (it replaces the stored estimate) from
    ``knowledge_inputs`` (the Change's knowledge inputs, `core.knowledge.read_inputs`).
    """
    manifest = [
        _artifact_snapshot(root, path, role, ref)
        for path, role in sorted(artifacts, key=lambda pair: pair[0])
    ]
    if not manifest:
        raise ApprovalError("a plan subject must adopt at least one artifact")
    manifest_by_path = {item["path"]: item for item in manifest}
    plan_artifact = next(
        (item for item in manifest if item.get("role") == "plan"),
        manifest[0],
    )
    commitment_list: list[dict[str, Any]] = []
    for item in commitments:
        commitment = dict(item)
        identifier = commitment.get("id")
        text = commitment.get("text")
        if not isinstance(identifier, str) or not identifier:
            raise ApprovalError("commitments need a stable non-empty id")
        if not isinstance(text, str) or not text:
            raise ApprovalError(f"commitment {identifier!r} needs non-empty text")
        artifact_path = commitment.get("artifact_path", commitment.get("artifact"))
        if artifact_path is None:
            artifact_path = plan_artifact["path"]
        if not isinstance(artifact_path, str) or artifact_path not in manifest_by_path:
            raise ApprovalError(
                f"commitment {identifier!r} references an artifact outside the snapshot"
            )
        artifact_digest_value = commitment.get("artifact_digest")
        expected_digest = manifest_by_path[artifact_path]["digest"]
        if artifact_digest_value is not None and artifact_digest_value != expected_digest:
            raise ApprovalError(f"commitment {identifier!r} artifact digest does not match")
        commitment["artifact_path"] = artifact_path
        commitment["artifact_digest"] = expected_digest
        commitment_list.append(commitment)
    subject: dict[str, Any] = {
        "version": PLAN_SUBJECT_VERSION,
        "change_id": change_id,
        "artifacts": manifest,
        "commitments": commitment_list,
    }
    knowledge = report(root, change_id, scope=scope, inputs=knowledge_inputs)
    if knowledge["coverage"] != "not_recorded":
        subject["knowledge_basis"] = {
            "version": "knowledge-basis/v1", "digest": knowledge["basis_digest"]}
    if prior_approval:
        subject["prior_approval"] = prior_approval
    subject["subject_id"] = f"plan:{digest_record(subject)}"
    return subject


_AUTO_KNOWLEDGE_BASIS = object()


def make_code_subject(
    root: Path,
    *,
    change_id: str,
    approval_id: str,
    base: str,
    head: str = "HEAD",
    verification_config_digest: str | None = None,
    knowledge_basis: dict[str, Any] | None | object = _AUTO_KNOWLEDGE_BASIS,
    legacy_paths: bool = False,
    knowledge_inputs: Any = None,
) -> dict[str, Any]:
    """Build the code subject.

    Live preparation (``knowledge_basis`` omitted) computes the knowledge basis from
    ``knowledge_inputs`` (the Change's knowledge inputs), which it then requires.
    """
    requested_base = resolve_commit(root, base)
    resolved_head = resolve_commit(root, head)
    # The merge gate compares a PR with base...head (the merge-base tree to the
    # candidate tree).  Store that resolved review base in the subject so local
    # preparation, verification, and the final gate hash the same change even
    # when the target branch advanced after the candidate branch was created.
    resolved_base = merge_base_commit(root, requested_base, resolved_head)
    manifest = git_change_manifest(root, base=resolved_base, head=resolved_head,
                                   literal_paths=not legacy_paths)
    subject: dict[str, Any] = {
        "version": CODE_SUBJECT_VERSION,
        "change_id": change_id,
        "approval_id": approval_id,
        "base": resolved_base,
        # Keep HEAD as an audit locator, but do not include it in subject
        # identity.  Appending a validated attestation must not invalidate the
        # product subject merely because the evidence commit moved HEAD.
        "head": resolved_head,
        "manifest": manifest,
    }
    if not legacy_paths and any("\\" in str(row.get(key, ""))
                                for row in manifest for key in ("path", "old_path")):
        subject["path_representation"] = "git-literal/v1"
    if verification_config_digest:
        subject["verification_config_digest"] = verification_config_digest
    # Omitted means live preparation; explicit None means a retained subject
    # had no knowledge basis. Git verification must not consult mutable state.
    if knowledge_basis is _AUTO_KNOWLEDGE_BASIS:
        if knowledge_inputs is None:
            raise ApprovalError("a live code subject needs the Change's knowledge inputs")
        knowledge = report(root, change_id, extra_paths=[str(row["path"]) for row in manifest],
                           inputs=knowledge_inputs)
        knowledge_basis = None
        if knowledge["coverage"] != "not_recorded":
            knowledge_basis = {"version": "knowledge-basis/v1", "digest": knowledge["basis_digest"]}
    if knowledge_basis is not None:
        assert isinstance(knowledge_basis, dict)
        subject["knowledge_basis"] = knowledge_basis
    identity = {key: value for key, value in subject.items() if key != "head"}
    subject["subject_id"] = f"code:{digest_record(identity)}"
    return subject


__all__ = [
    "make_code_subject",
    "make_plan_subject",
]
