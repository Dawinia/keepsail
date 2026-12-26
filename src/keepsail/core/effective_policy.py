"""Resolve the effective delivery policy from the local trusted Git base."""

from __future__ import annotations

from pathlib import Path

import yaml

from keepsail.core.canonical_record import ApprovalError
from keepsail.core.delivery_policy import reject_signed_plan_policy
from keepsail.core.git_subject import _contract_base_candidates
from keepsail.core.paths import review_recognition_path
from keepsail.core.policy_snapshot import PolicySnapshot, read_policy_snapshot
from keepsail.core.recognition import _recognition_from_mapping, load_recognition
from keepsail.core.scope_match import GitScopeError, file_text_at_commit, resolve_commit


def load_effective_v2(root: Path, base: str) -> PolicySnapshot:
    """Read the committed v2 policy at the trusted base; its cost is constant per call."""
    snapshot = read_policy_snapshot(root, resolve_commit(root, base))
    reject_signed_plan_policy(snapshot.policy)
    return snapshot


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
