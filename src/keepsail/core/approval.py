"""Pure predicates for plan authority and externally supplied review evidence.

The lifecycle event log remains the source of truth, but the meaning of an
authorizing event is deliberately kept in one small module.  This module does
not execute reviewers, load local model profiles, or make semantic claims about
an agent's prose.  It only answers the mechanical questions that the writer,
CLI, attestation gate, and tests must answer consistently:

* is a structured record canonical and supported;
* does a plan/evidence record identify the exact object it claims to cover;
* is a plan approval still applicable to the current candidate; and
* is a committed code subject bound to the complete Git change set.

The I/O helpers are intentionally thin.  All decisions are represented as
plain mappings so the event payload can preserve the original evidence without
introducing a second persistence format.
"""

from __future__ import annotations

import json
import os
import posixpath
import subprocess
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Any, Literal

import yaml

from keepsail.core.paths import review_recognition_path
from keepsail.core.record_lines import record_lines
from keepsail.core.scope_match import (
    GitScopeError,
    file_text_at_commit,
    merge_base_commit,
    resolve_commit,
)
from keepsail.core.state import TERMINAL_STATES

PLAN_SUBJECT_VERSION = "plan-authority/v1"
CODE_SUBJECT_VERSION = "code-subject/v1"
EVIDENCE_VERSION = "review-evidence/v1"
REVIEW_REFERENCE_VERSION = "review-reference/v2"
RECOGNITION_VERSION = "review-recognition/v1"


class ApprovalError(ValueError):
    """A record cannot be used as authority or evidence."""


class DuplicateKeyError(ApprovalError):
    """A JSON object contains the same key more than once."""


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise DuplicateKeyError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def load_json_record(path: Path) -> dict[str, Any]:
    """Read one JSON object with duplicate-key rejection."""
    return load_json_input(path)


def load_json_input(source: str | Path, *, input_digest: bool = False) -> dict[str, Any]:
    """Read a file or explicit CLI stdin once, using the same strict object parser.

    Path objects always name files, including Path('-'); only the CLI string '-'
    selects stdin. Callers retain responsibility for their existing path boundary.
    """
    try:
        data = sys.stdin.buffer.read() if source == "-" else Path(source).read_bytes()
        value = json.loads(data.decode("utf-8"), object_pairs_hook=_pairs)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ApprovalError(f"cannot read JSON record {source}: {exc}") from exc
    if not isinstance(value, dict):
        raise ApprovalError(f"JSON record {source} must be an object")
    if input_digest:
        value["_input_digest"] = sha256(data).hexdigest()
    return value


def canonical_json(value: object) -> str:
    """Serialize structured records deterministically for identity hashes."""
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise ApprovalError(f"record is not canonically serializable: {exc}") from exc


def digest_record(value: object) -> str:
    return sha256(canonical_json(value).encode("utf-8")).hexdigest()


def normalize_plan_text(text: str) -> str:
    """Normalize line endings for plan artifacts only."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def artifact_digest(content: str, *, plan_text: bool = True) -> str:
    normalized = normalize_plan_text(content) if plan_text else content
    return sha256(normalized.encode("utf-8")).hexdigest()


def _relative_path(root: Path, raw: str) -> str:
    p = Path(raw)
    try:
        resolved = (p if p.is_absolute() else root / p).resolve()
        relative = resolved.relative_to(root.resolve()).as_posix()
    except (OSError, RuntimeError, ValueError) as exc:
        raise ApprovalError(f"artifact path is outside the workspace: {raw!r}") from exc
    if not relative or relative == "." or relative.startswith("../"):
        raise ApprovalError(f"artifact path is invalid: {raw!r}")
    return relative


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
    from keepsail.core.knowledge import report
    knowledge = report(root, change_id, scope=scope, inputs=knowledge_inputs)
    if knowledge["coverage"] != "not_recorded":
        subject["knowledge_basis"] = {
            "version": "knowledge-basis/v1", "digest": knowledge["basis_digest"]}
    if prior_approval:
        subject["prior_approval"] = prior_approval
    subject["subject_id"] = f"plan:{digest_record(subject)}"
    return subject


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


@dataclass(frozen=True)
class Recognition:
    """One user-recognized evidence process."""

    version: str
    process_id: str
    process_version: str
    kinds: frozenset[str]
    issuers: frozenset[str]
    evidence_forms: frozenset[str]
    # Opaque owner-selected requirements are retained and covered by the
    # policy digest.  The core only recognizes the process structurally; it
    # does not interpret the reviewer's substantive judgment.
    requirements: dict[str, Any]
    policy_digest: str | None = None


def recognition_policy_digest(raw: dict[str, Any]) -> str:
    """Digest the recognition policy without its self-referential digest field."""
    process = raw.get("process")
    if not isinstance(process, dict):
        raise ApprovalError("review recognition needs one process")
    process_without_digest = {
        key: value for key, value in process.items() if key != "policy_digest"
    }
    return digest_record(
        {
            "version": raw.get("version"),
            "enabled": raw.get("enabled"),
            "process": process_without_digest,
        }
    )


SIGNED_PLAN_FORM = "signed-plan-decision"
SIGNED_PLAN_MIGRATION = (
    "the trusted policy recognizes signed-plan-decision plan conclusions, which this "
    "keepsail version no longer verifies; with the previous keepsail version, deliver one "
    "signed transition that changes the plan process to a json owner conclusion, merge it, "
    "and only then upgrade (see docs/getting-started.md, 'Upgrading from signed policy "
    "transitions')"
)


def _recognition_from_mapping(raw: object) -> Recognition:
    """Parse an enabled v1 policy.

    A policy listing ``signed-plan-decision`` is refused with migration guidance
    (never reinterpreted as an unsigned form), whether it is the trusted base or
    a candidate.
    """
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
    if SIGNED_PLAN_FORM in forms:
        raise ApprovalError(SIGNED_PLAN_MIGRATION)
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


def load_recognition(root: Path, *, ref: str | None = None) -> Recognition:
    """Load the owner-recognized policy from the working tree or a Git ref."""
    path = review_recognition_path(root)
    try:
        text = (
            path.read_text(encoding="utf-8")
            if ref is None
            else file_text_at_commit(
                root, resolve_commit(root, ref), path.relative_to(root).as_posix()
            )
        )
        raw = yaml.safe_load(text)
    except FileNotFoundError as exc:
        raise ApprovalError("review recognition policy is not configured") from exc
    except (GitScopeError, OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise ApprovalError(f"review recognition policy is invalid: {exc}") from exc
    return _recognition_from_mapping(raw)


def _git_metadata_present(root: Path) -> bool:
    """Distinguish an uninitialized workspace from unreadable Git authority."""
    if any(os.environ.get(key) for key in ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE")):
        return True
    resolved = root.resolve()
    for directory in (resolved, *resolved.parents):
        try:
            (directory / ".git").lstat()
        except FileNotFoundError:
            pass
        else:
            return True  # Includes linked worktrees and broken metadata links.
        try:
            (directory / "HEAD").stat()
            (directory / "objects").stat()
        except FileNotFoundError:
            continue
        return True  # Bare repositories have no .git directory.
    return False


def _contract_base_candidates(root: Path, *, fresh: bool = False, seconds: float | None = None
                               ) -> tuple[tuple[str, str, str], ...]:
    """The trusted refs and their object identities, resolved once per operation.

    Within one CLI or hook operation (``git_fact_scope``) the first answer is
    pinned and every later resolution in the same operation uses it, so one
    command evaluates everything against one trusted base (plan C6.1).  A base
    that moves during a command is seen by the next command
    (docs/limitations.md).  ``fresh=True`` reads the refs again without
    touching the pin: it is for the re-checks right before a write that refuse
    a base that moved mid-operation.
    """
    from keepsail.core.git_facts import active_cache, root_key

    cache = active_cache()
    if cache is None or fresh:
        return _read_contract_base_candidates(root, seconds)
    return cache.pinned(("contract-base-candidates", root_key(root)),
                        lambda: _read_contract_base_candidates(root, seconds))


def _read_contract_base_candidates(root: Path, seconds: float | None = None
                                    ) -> tuple[tuple[str, str, str], ...]:
    """Read current trusted refs and their object identities in one Git query."""
    try:
        if not _git_metadata_present(root):
            return ()
    except OSError:
        # Let Git and the existing fail-closed error path decide when inspection
        # itself is inconclusive.
        pass
    refs = ("refs/remotes/origin/HEAD", "refs/remotes/origin/main", "refs/heads/main")
    try:
        output = _git(root, "for-each-ref",
                      "--format=%(refname)%09%(objectname)%09%(objecttype)%09%(symref)", *refs,
                      local_only=True, seconds=seconds)
    except GitScopeError as exc:
        try:
            configured = _git_metadata_present(root)
        except OSError as metadata_error:
            raise ApprovalError("cannot inspect trusted baseline refs") from metadata_error
        if configured:
            raise ApprovalError("cannot inspect trusted baseline refs") from exc
        return ()
    records: dict[str, tuple[str, str]] = {}
    for line in record_lines(output):
        fields = line.split("\t")
        if len(fields) < 3 or fields[0] not in refs:
            continue
        # Only a symbolic origin/HEAD names the remote's default branch.
        if fields[0] == refs[0] and (len(fields) < 4 or not fields[3]):
            continue
        records[fields[0]] = (fields[1], fields[2])
    return tuple((ref, records[ref][0], records[ref][1]) for ref in refs if ref in records)


def recognition_contract_active(root: Path) -> bool:
    """Return whether the owner has enabled the new recognition contract.

    A missing policy and an explicitly disabled policy are the first-cutover
    legacy mode.  Any other malformed or enabled policy fails closed: an
    operator must not be able to downgrade an active contract by making its
    recognition record unreadable.
    """
    # An enabled trusted base remains active even if the candidate replaces,
    # damages, or removes its own copy.  Evaluate it before the working tree so
    # a policy proposal cannot choose the authority for its own delivery.
    for ref, oid, _kind in _contract_base_candidates(root):
        try:
            commit = resolve_commit(root, oid)
            base_text = file_text_at_commit(
                root, commit, ".harness/review-recognition.yaml"
            )
        except GitScopeError:
            continue
        try:
            base_raw = yaml.safe_load(base_text)
        except yaml.YAMLError as exc:
            raise ApprovalError(f"review recognition policy is invalid at {ref}: {exc}") from exc
        if not isinstance(base_raw, dict) or not isinstance(base_raw.get("enabled"), bool):
            raise ApprovalError(f"review recognition policy at {ref} is malformed")
        if base_raw["enabled"] is True:
            if base_raw.get("version") == "review-recognition/v2":
                from keepsail.core.effective_policy import load_effective_v2

                load_effective_v2(root, commit)
            else:
                _recognition_from_mapping(base_raw)
            return True
        # A disabled candidate is not authoritative by itself; continue to
        # inspect the remaining local base candidates before choosing legacy.
    # Preserve the legacy structural check for workspaces without an active
    # trusted policy.  This signals that strict event checks are needed; it does
    # not make the candidate an authority for review evidence.
    path = review_recognition_path(root)
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise ApprovalError(f"review recognition policy is invalid: {exc}") from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("enabled"), bool):
        raise ApprovalError("review recognition policy needs a boolean enabled field")
    if raw["enabled"] is True:
        load_recognition(root)
        return True
    return False


def evidence_is_recognized(evidence: dict[str, Any], recognition: Recognition) -> bool:
    process = evidence.get("process")
    if not isinstance(process, dict):
        return False
    form = evidence.get("form", "json")
    if not isinstance(form, str):
        return False
    # Signed plan decisions are no longer verified, for any policy version: the
    # form is never recognized; a trusted policy listing it is refused with a
    # migration message.  The reserved v2 maintainer identity existed only for it.
    if form == SIGNED_PLAN_FORM:
        return False
    if recognition.version == "review-recognition/v2":
        reserved = (evidence.get("kind") == "plan"
                    and process.get("id") == "maintainer-plan-review"
                    and process.get("version") == "maintainer-plan-review/v1"
                    and evidence.get("issuer") == "maintainer")
        if reserved:
            return False
    return (
        process.get("id") == recognition.process_id
        and process.get("version") == recognition.process_version
        and evidence.get("kind") in recognition.kinds
        and evidence.get("issuer") in recognition.issuers
        and form in recognition.evidence_forms
    )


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


def _git(root: Path, *args: str, local_only: bool = False, seconds: float | None = None) -> str:
    """Output as Git wrote it. No text mode: it would turn a CR in a path into LF.
    LOCAL_ONLY: a partial clone does not fetch what it lacks. SECONDS: give up then."""
    command = f"`git {' '.join(args)}`"
    env = {**os.environ, "GIT_NO_LAZY_FETCH": "1"} if local_only else None
    try:
        proc = subprocess.run(["git", *args], cwd=root, capture_output=True, check=True,
                              env=env, timeout=seconds)
    except (OSError, subprocess.SubprocessError) as exc:
        raise GitScopeError(f"{command} failed: {exc}") from exc
    try:
        return proc.stdout.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise GitScopeError(f"{command} printed a name that is not UTF-8, which keepsail does "
                            f"not support: {exc}") from exc


def resolve_contract_base(root: Path, *, fresh: bool = False) -> str:
    """Resolve the new contract's default base without old review policy.

    Pinned for the operation (see ``_contract_base_candidates``); ``fresh=True``
    re-reads the refs for a re-check right before a write.
    """
    return resolve_contract_base_ref(root, fresh=fresh)[1]


def resolve_contract_base_ref(root: Path, *, fresh: bool = False,
                              seconds: float | None = None) -> tuple[str, str]:
    """The base ``resolve_contract_base`` returns, with the full name of the ref it came from."""
    for ref, oid, kind in _contract_base_candidates(root, fresh=fresh, seconds=seconds):
        if kind == "commit":
            return ref, oid
        if kind == "tag":
            try:
                return ref, resolve_commit(root, oid)
            except GitScopeError:
                continue
    raise ApprovalError("new-contract code subjects require a reachable trusted baseline")


def load_trusted_recognition(root: Path, *, expected_base: str | None = None) -> Recognition:
    """Use the same resolved target commit as the merge verifier, never a candidate.

    With ``expected_base`` this is the re-check before a write: the refs are read
    again, so a base that moved since the command resolved it is refused.
    """
    base = resolve_contract_base(root, fresh=expected_base is not None)
    if expected_base is not None and expected_base != base:
        raise ApprovalError("trusted recognition baseline changed during review import")
    return load_recognition(root, ref=base)


def _tree_entries(root: Path, ref: str) -> dict[str, tuple[str, str]]:
    from keepsail.core.git_facts import is_object_id, memoized, root_key

    # The raw listing of a full commit id is an immutable fact reused within one
    # operation; parsing is redone on every call.
    raw = memoized(("ls-tree-r", root_key(root), ref),
                   lambda: _git(root, "ls-tree", "-rz", ref), cacheable=is_object_id(ref),
                   root=root)
    entries: dict[str, tuple[str, str]] = {}
    for line in raw.split("\0"):
        if "\t" not in line:
            continue
        left, path = line.split("\t", 1)
        fields = left.split()
        if len(fields) >= 3:
            entries[path] = (fields[0], fields[2])
    return entries


def _name_status(raw: str) -> list[tuple[str, tuple[str, ...]]]:
    """Parse Git's NUL protocol, preserving whitespace and non-ASCII paths."""
    if not raw:
        return []
    if not raw.endswith("\0"):
        raise GitScopeError("incomplete Git name-status output")
    fields = raw[:-1].split("\0")
    rows = []
    index = 0
    while index < len(fields):
        status = fields[index]
        count = 2 if status.startswith(("R", "C")) else 1
        paths = tuple(fields[index + 1:index + 1 + count])
        if not status or status[0] not in "ACDMRTUXB" or len(paths) != count or not all(paths):
            raise GitScopeError("invalid Git name-status output")
        rows.append((status, paths))
        index += count + 1
    return rows


def is_attestation_path(path: str) -> bool:
    """Match the attestation evidence locations: v4 records and committed v1-v3 files.

    Retired formats stay evidence (never product content) though the gate no
    longer verifies them.
    """
    parts = path.split("/")
    return (parts[:2] == [".harness", "attestations"]
            and (len(parts) == 3 or (len(parts) == 4 and parts[2] in {"v2", "v3", "v4"}))
            and ".." not in parts and posixpath.splitext(parts[-1])[1] == ".jsonl")


def _attestation_only(paths: Iterable[str]) -> bool:
    return all(is_attestation_path(p) for p in paths)


def git_change_manifest(root: Path, *, base: str, head: str,
                        literal_paths: bool = False) -> list[dict[str, Any]]:
    """Build a deterministic mode/content manifest, including renames."""
    base_sha = resolve_commit(root, base)
    head_sha = resolve_commit(root, head)
    from keepsail.core.git_facts import memoized, root_key

    statuses = memoized(
        ("diff-name-status", root_key(root), base_sha, head_sha),
        lambda: _git(root, "diff", "--name-status", "-z", "--find-renames",
                     f"{base_sha}..{head_sha}"),
        cacheable=True, root=root,  # both sides are resolved full object ids
    )
    base_tree = _tree_entries(root, base_sha)
    head_tree = _tree_entries(root, head_sha)
    result: list[dict[str, Any]] = []
    for status, raw_paths in _name_status(statuses):
        paths = (list(raw_paths) if literal_paths else
                 [posixpath.normpath(p.replace("\\", "/")) for p in raw_paths])
        old_path = paths[0] if status.startswith("R") or status.startswith("C") else None
        new_path = paths[-1]
        row: dict[str, Any] = {"status": status, "path": new_path}
        if old_path is not None:
            row["old_path"] = old_path
        row["old"] = {
            "mode": base_tree.get(old_path or new_path, (None, None))[0],
            "blob": base_tree.get(old_path or new_path, (None, None))[1],
        }
        row["new"] = {
            "mode": head_tree.get(new_path, (None, None))[0],
            "blob": head_tree.get(new_path, (None, None))[1],
        }
        # Attestation JSONL is evidence about the product change, not product
        # content itself.  Keep this exemption deliberately narrow: executable
        # files and arbitrary neighboring files under the same directory remain
        # part of the subject.
        if _attestation_only((old_path or new_path, new_path)):
            continue
        result.append(row)
    return sorted(result, key=lambda row: (str(row.get("path")), str(row.get("old_path", ""))))


def implementation_coverage(
    root: Path, *, include_paths: Iterable[str] = (),
) -> tuple[list[dict[str, str]], dict[str, Any]]:
    """Snapshot complete committed and tracked workspace paths, without staging files.

    Untracked files enter only through explicit inclusion or ordinary git add.
    This mechanical manifest makes no within-approval judgment.
    """
    head = resolve_commit(root)
    base = merge_base_commit(root, resolve_contract_base(root), head)
    committed = git_change_manifest(root, base=base, head=head, literal_paths=True)
    staged = _git(root, "diff", "--cached", "--name-status", "-z", "--find-renames", "HEAD")
    workspace = _git(root, "diff", "--name-status", "-z", "--find-renames")
    index = _git(root, "ls-files", "--stage", "-z")
    paths = set()
    for row in committed:
        paths.add(row["path"])
        if row.get("old_path"):
            paths.add(row["old_path"])
    for _, changed in (*_name_status(staged), *_name_status(workspace)):
        if not _attestation_only(changed):
            paths.update(changed)
    included = sorted({_relative_path(root, p) for p in include_paths})
    for path in included:
        if not (root / path).is_file():
            raise ApprovalError(f"--include-path must name an existing file: {path}")
        if not _attestation_only((path,)):
            paths.add(path)
    identities: dict[str, Any] = {}
    try:
        for path in sorted(paths):
            source = root / path
            if source.is_symlink():
                identities[path] = {"symlink": os.readlink(source)}
            elif source.is_file():
                identities[path] = {"digest": sha256(source.read_bytes()).hexdigest(),
                                    "mode": source.stat().st_mode}
            elif source.is_dir():
                identities[path] = {"gitlink": _git(source, "rev-parse", "HEAD").strip(),
                                    "dirty": _git(source, "status", "--porcelain",
                                                  "--untracked-files=no")}
            else:
                identities[path] = None
    except OSError as exc:
        raise ApprovalError(f"cannot snapshot implementation coverage: {exc}") from exc
    if (head != resolve_commit(root)
            or staged != _git(root, "diff", "--cached", "--name-status", "-z",
                              "--find-renames", "HEAD")
            or workspace != _git(root, "diff", "--name-status", "-z", "--find-renames")
            or index != _git(root, "ls-files", "--stage", "-z")):
        raise ApprovalError("Git inputs changed while generating implementation coverage; retry")
    basis = {"schema_version": "git-workspace-coverage/v1", "base": base, "head": head,
             "committed_manifest_digest": digest_record(committed),
             "workspace_digest": digest_record([staged, workspace, index, identities]),
             "include_paths": included}
    return [{"path": p} for p in sorted(paths)], basis


def validate_generated_coverage(root: Path, payload: dict[str, Any]) -> None:
    """Native writer rechecks the observed object under its normal append lock."""
    basis = payload.get("coverage_basis")
    if not isinstance(basis, dict) or not isinstance(basis.get("include_paths"), list):
        raise ApprovalError("invalid generated coverage basis")
    if any(not isinstance(p, str) for p in basis["include_paths"]):
        raise ApprovalError("invalid generated coverage inclusion")
    coverage, current = implementation_coverage(root, include_paths=basis["include_paths"])
    if current != basis or coverage != payload.get("coverage"):
        raise ApprovalError("implementation coverage inputs changed before append; retry")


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
        from keepsail.core.knowledge import report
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
    "CODE_SUBJECT_VERSION",
    "EVIDENCE_VERSION",
    "PLAN_SUBJECT_VERSION",
    "RECOGNITION_VERSION",
    "ApprovalError",
    "DuplicateKeyError",
    "PlanReviewStanding",
    "Recognition",
    "approval_record",
    "artifact_digest",
    "authorizing_event",
    "canonical_json",
    "code_subject_paths",
    "digest_record",
    "evidence_digest",
    "evidence_is_recognized",
    "git_change_manifest",
    "has_unresolved_candidate",
    "load_json_record",
    "load_recognition",
    "make_code_subject",
    "make_plan_subject",
    "missing_coverage",
    "normalize_plan_text",
    "plan_approval_is_applicable",
    "plan_review_standing",
    "recognition_contract_active",
    "recognition_policy_digest",
    "resolve_contract_base",
    "resolve_contract_base_ref",
    "validate_approval",
    "validate_code_subject",
    "validate_evidence",
    "validate_evidence_reuse",
    "validate_evidence_supersession",
    "validate_implementation_assessment",
]
