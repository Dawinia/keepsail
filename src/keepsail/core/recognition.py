"""The owner's v1 review recognition policy and the evidence it recognizes."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from keepsail.core.canonical_record import ApprovalError, digest_record
from keepsail.core.git_subject import resolve_contract_base
from keepsail.core.paths import review_recognition_path
from keepsail.core.scope_match import GitScopeError, file_text_at_commit, resolve_commit

RECOGNITION_VERSION = "review-recognition/v1"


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


def load_trusted_recognition(root: Path, *, expected_base: str | None = None) -> Recognition:
    """Use the same resolved target commit as the merge verifier, never a candidate.

    With ``expected_base`` this is the re-check before a write: the refs are read
    again, so a base that moved since the command resolved it is refused.
    """
    base = resolve_contract_base(root, fresh=expected_base is not None)
    if expected_base is not None and expected_base != base:
        raise ApprovalError("trusted recognition baseline changed during review import")
    return load_recognition(root, ref=base)


__all__ = [
    "RECOGNITION_VERSION",
    "Recognition",
    "evidence_is_recognized",
    "load_recognition",
    "recognition_policy_digest",
]
