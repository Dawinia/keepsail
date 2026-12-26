"""Plan and code subjects: what a review conclusion or an approval is about."""

from __future__ import annotations

import posixpath
from hashlib import sha256
from typing import Any

from keepsail.core.canonical_record import ApprovalError, digest_record

PLAN_SUBJECT_VERSION = "plan-authority/v1"
CODE_SUBJECT_VERSION = "code-subject/v1"


def normalize_plan_text(text: str) -> str:
    """Normalize line endings for plan artifacts only."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def artifact_digest(content: str, *, plan_text: bool = True) -> str:
    normalized = normalize_plan_text(content) if plan_text else content
    return sha256(normalized.encode("utf-8")).hexdigest()


def validate_plan_subject(subject: object, *, change_id: str | None = None) -> dict[str, Any]:
    """Validate shape, digests, and references of a plan subject."""
    if not isinstance(subject, dict):
        raise ApprovalError("plan subject must be an object")
    if subject.get("version") != PLAN_SUBJECT_VERSION:
        raise ApprovalError("unrecognized plan subject version")
    if not isinstance(subject.get("change_id"), str) or not subject["change_id"]:
        raise ApprovalError("plan subject needs a change_id")
    if change_id is not None and subject["change_id"] != change_id:
        raise ApprovalError("plan subject belongs to a different Change")
    artifacts = subject.get("artifacts")
    if not isinstance(artifacts, list) or not artifacts:
        raise ApprovalError("plan subject needs a non-empty artifact manifest")
    seen: set[str] = set()
    for artifact in artifacts:
        if not isinstance(artifact, dict):
            raise ApprovalError("plan artifact entries must be objects")
        path = artifact.get("path")
        role = artifact.get("role")
        content = artifact.get("content")
        digest = artifact.get("digest")
        if not all(isinstance(value, str) and value for value in (path, role, content, digest)):
            raise ApprovalError("plan artifact entries need path, role, content, and digest")
        assert isinstance(path, str)
        assert isinstance(content, str)
        assert isinstance(digest, str)
        normalized_path = posixpath.normpath(path)
        if (
            normalized_path != path
            or path.startswith("/")
            or path.startswith("../")
            or path == ".."
            or "\\" in path
        ):
            raise ApprovalError(f"plan artifact path is not repository-relative: {path!r}")
        if path in seen:
            raise ApprovalError(f"duplicate adopted artifact {path!r}")
        seen.add(path)
        if digest != artifact_digest(content):
            raise ApprovalError(f"artifact digest mismatch for {path!r}")
    commitments = subject.get("commitments")
    if not isinstance(commitments, list) or any(not isinstance(item, dict) for item in commitments):
        raise ApprovalError("plan subject commitments must be a list of objects")
    artifact_by_path = {item["path"]: item for item in artifacts}
    seen_commitments: set[str] = set()
    for commitment in commitments:
        identifier = commitment.get("id")
        text = commitment.get("text")
        artifact_path = commitment.get("artifact_path")
        artifact_digest_value = commitment.get("artifact_digest")
        if not all(isinstance(value, str) and value for value in (identifier, text, artifact_path)):
            raise ApprovalError("commitments need id, text, and artifact_path")
        assert isinstance(identifier, str)
        assert isinstance(artifact_path, str)
        if identifier in seen_commitments:
            raise ApprovalError(f"duplicate commitment id {identifier!r}")
        seen_commitments.add(identifier)
        artifact = artifact_by_path.get(artifact_path)
        if artifact is None or artifact_digest_value != artifact.get("digest"):
            raise ApprovalError(f"commitment {identifier!r} does not reference its snapshot")
    expected = dict(subject)
    supplied_id = expected.pop("subject_id", None)
    expected_id = f"plan:{digest_record(expected)}"
    if supplied_id != expected_id:
        raise ApprovalError("plan subject digest does not match its contents")
    return dict(subject)


def validate_code_subject(value: object, *, change_id: str | None = None) -> dict[str, Any]:
    if not isinstance(value, dict) or value.get("version") != CODE_SUBJECT_VERSION:
        raise ApprovalError("unrecognized code subject version")
    if value.get("path_representation") not in (None, "git-literal/v1"):
        raise ApprovalError("unrecognized code subject path representation")
    if not isinstance(value.get("change_id"), str) or not value["change_id"]:
        raise ApprovalError("code subject needs a change_id")
    if change_id is not None and value["change_id"] != change_id:
        raise ApprovalError("code subject belongs to another Change")
    if not isinstance(value.get("approval_id"), str) or not value["approval_id"]:
        raise ApprovalError("code subject needs an approval_id")
    if (
        not isinstance(value.get("base"), str)
        or not value["base"]
        or not isinstance(value.get("head"), str)
        or not value["head"]
    ):
        raise ApprovalError("code subject needs base and head")
    manifest = value.get("manifest")
    if not isinstance(manifest, list):
        raise ApprovalError("code subject needs a complete manifest")
    for row in manifest:
        if not isinstance(row, dict):
            raise ApprovalError("code subject manifest entries must be objects")
        if not isinstance(row.get("status"), str) or not isinstance(row.get("path"), str):
            raise ApprovalError("code subject manifest entries need status and path")
        for side in ("old", "new"):
            details = row.get(side)
            if not isinstance(details, dict):
                raise ApprovalError(f"code subject manifest entries need {side} details")
            if any(
                details.get(key) is not None and not isinstance(details.get(key), str)
                for key in ("mode", "blob")
            ):
                raise ApprovalError("code subject mode/blob details are invalid")
    expected = dict(value)
    supplied_id = expected.pop("subject_id", None)
    expected.pop("head", None)
    if supplied_id != f"code:{digest_record(expected)}":
        raise ApprovalError("code subject digest does not match its contents")
    return dict(value)


def code_subject_paths(value: object) -> set[str]:
    """Return every product path represented by a validated code subject."""
    subject = validate_code_subject(value)
    paths: set[str] = set()
    for row in subject["manifest"]:
        assert isinstance(row, dict)
        for key in ("path", "old_path"):
            path = row.get(key)
            if isinstance(path, str) and path:
                paths.add(path if subject.get("path_representation") == "git-literal/v1"
                          else posixpath.normpath(path.replace("\\", "/")))
    return paths


def missing_coverage(value: object, coverage: object) -> list[str]:
    """Return subject paths not named by an implementation coverage manifest."""
    required = code_subject_paths(value)
    covered: set[str] = set()
    if isinstance(coverage, list):
        for item in coverage:
            if isinstance(item, dict) and isinstance(item.get("path"), str):
                subject = validate_code_subject(value)
                covered.add(item["path"] if subject.get("path_representation") == "git-literal/v1"
                            else posixpath.normpath(item["path"].replace("\\", "/")))
    return sorted(required - covered)


__all__ = [
    "CODE_SUBJECT_VERSION",
    "PLAN_SUBJECT_VERSION",
    "artifact_digest",
    "code_subject_paths",
    "missing_coverage",
    "normalize_plan_text",
    "validate_code_subject",
]
