"""policy-acceptance/v1: risk-boundary detection, complete difference, record shape.

Also run against the installed wheel in CI (``windows-init``) to show
the new mechanism needs no ``cryptography``.
"""

import importlib.metadata
import subprocess
import sys
from copy import deepcopy

import pytest
import yaml

from keepsail.core.canonical_record import ApprovalError
from keepsail.core.recognition import recognition_policy_digest
from keepsail.core.risk_boundary import (
    compare_risk_boundary,
    require_matching_acceptance,
    validate_acceptance_payload,
    validate_authorization_record,
)


def git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root, text=True, encoding="utf-8").strip()


def v1(process_id="old", *, enabled=True):
    raw = {"version": "review-recognition/v1", "enabled": enabled, "process": {
        "id": process_id, "version": "v1", "kinds": ["plan", "code"], "issuers": ["owner"],
        "evidence_forms": ["json"]}}
    if enabled:
        raw["process"]["policy_digest"] = recognition_policy_digest(raw)
    return raw


@pytest.fixture
def repo(tmp_path):
    harness = tmp_path / ".harness"
    harness.mkdir()
    (harness / "review-recognition.yaml").write_text(yaml.safe_dump(v1()), encoding="utf-8")
    (harness / "verification.yaml").write_text(
        "checks:\n- id: fixture\n  command: [python, -c, pass]\n", encoding="utf-8")
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.email", "fixture@example.invalid")
    git(tmp_path, "config", "user.name", "fixture")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "base")
    return tmp_path


def commit_policy(root, raw):
    path = root / ".harness/review-recognition.yaml"
    if raw is None:
        path.unlink()
    else:
        path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "candidate")
    return git(root, "rev-parse", "HEAD")


def test_unchanged_policy_is_not_a_risk_boundary(repo):
    head = git(repo, "rev-parse", "HEAD")
    boundary = compare_risk_boundary(repo, base=head, head=head)
    assert boundary is not None and not boundary.changed and boundary.differences == []


def test_no_enabled_base_means_adoption_not_a_risk_boundary(repo):
    disabled = commit_policy(repo, v1(enabled=False))
    head = commit_policy(repo, v1("new"))
    assert compare_risk_boundary(repo, base=disabled, head=head) is None


@pytest.mark.parametrize(("target", "state"), [
    (v1("new"), "enabled"), (v1(enabled=False), "disabled"), (None, "removed")])
def test_acceptance_payload_is_recomputed_and_compared_exactly(repo, target, state):
    base = git(repo, "rev-parse", "HEAD")
    head = commit_policy(repo, target)
    boundary = compare_risk_boundary(repo, base=base, head=head)
    assert boundary is not None and boundary.changed
    payload = boundary.acceptance(change_id="delivery", plan_subject_id="plan:one")
    assert validate_acceptance_payload(deepcopy(payload)) == payload
    assert payload["target_policy_state"] == state
    assert (payload["target_policy_digest"] is None) == (state != "enabled")
    require_matching_acceptance(boundary, payload, change_id="delivery",
                                plan_subject_id="plan:one")
    for key, value in (("plan_subject_id", "plan:other"), ("obligation_changes", []),
                       ("target_checks_digest", "0" * 64)):
        with pytest.raises(ApprovalError, match="does not match the recomputed change"):
            require_matching_acceptance(boundary, {**payload, key: value},
                                        change_id="delivery", plan_subject_id="plan:one")


@pytest.mark.parametrize("mutate", [
    lambda p: p.pop("obligation_changes"),
    lambda p: p.update(version="policy-acceptance/v0"),
    lambda p: p.update(extra=True),
    lambda p: p.update(target_policy_state="paused"),
    lambda p: p.update(target_policy_state="enabled", target_policy_digest=None),
    lambda p: p.update(target_policy_state="disabled", target_policy_digest="a" * 64),
    lambda p: p.update(change_id=""),
    lambda p: p.update(obligation_changes=[{"object": "policy", "path": "/x",
                                            "direction": "added"}]),
    lambda p: p.update(obligation_changes=[{"object": "other", "path": "/x",
                                            "direction": "changed", "before": 1, "after": 2}]),
])
def test_acceptance_payload_shape_is_strict(mutate):
    payload = {"version": "policy-acceptance/v1", "change_id": "delivery",
               "plan_subject_id": "plan:one", "predecessor_policy_digest": "a" * 64,
               "target_policy_digest": "b" * 64, "target_policy_state": "enabled",
               "predecessor_checks_digest": "c" * 64, "target_checks_digest": "c" * 64,
               "obligation_changes": [{"object": "policy", "path": "/version",
                                       "direction": "changed", "before": 1, "after": 2}]}
    assert validate_acceptance_payload(deepcopy(payload)) == payload
    mutate(payload)
    with pytest.raises(ApprovalError):
        validate_acceptance_payload(payload)


def test_v3_authorization_holds_the_event_envelope_and_refuses_signed_records():
    acceptance = {"version": "policy-acceptance/v1", "change_id": "delivery",
                  "plan_subject_id": "plan:one", "predecessor_policy_digest": "a" * 64,
                  "target_policy_digest": None, "target_policy_state": "removed",
                  "predecessor_checks_digest": "c" * 64, "target_checks_digest": "c" * 64,
                  "obligation_changes": []}
    record = {"acceptance": acceptance, "event_id": "ev_1",
              "actor": {"type": "human", "identifier": "owner"}, "ts": "2026-11-28T00:00:00Z"}
    assert validate_authorization_record(record) == record
    for broken in ({**record, "actor": {"type": "human"}}, {**record, "ts": ""},
                   {k: v for k, v in record.items() if k != "event_id"}):
        with pytest.raises(ApprovalError):
            validate_authorization_record(broken)
    for legacy in ({"version": "policy-authorization/v1", "kind": "transition"},
                   {"kind": "recovery"}, {"kind": "rotate_key"}):
        with pytest.raises(ApprovalError, match="policy accept"):
            validate_authorization_record(legacy)


def test_keepsail_runs_without_cryptography():
    """The shipped product neither declares nor imports cryptography."""
    requirements = importlib.metadata.requires("keepsail") or []
    runtime = [item for item in requirements if "extra ==" not in item]
    assert not any(item.lower().startswith("cryptography") for item in runtime)
    program = (
        "import sys, importlib, pkgutil\n"
        "sys.modules['cryptography'] = None\n"
        "import keepsail\n"
        "skipped = {'keepsail.daemon.server', 'keepsail.daemon.supervisor'}\n"
        "for module in pkgutil.walk_packages(keepsail.__path__, 'keepsail.'):\n"
        "    if module.name not in skipped:\n"
        "        importlib.import_module(module.name)\n"
        "from keepsail.cli import main\n"
        "sys.argv = ['keepsail', 'policy', 'accept', '--help']\n"
        "main()\n"
    )
    result = subprocess.run([sys.executable, "-c", program], capture_output=True, text=True,
                            encoding="utf-8")
    assert result.returncode == 0, result.stderr
    assert "owner's acceptance" in result.stdout


def test_a_change_without_plan_approval_cannot_alter_an_enabled_policy(repo, monkeypatch):
    from keepsail.core import transition_guard

    base = git(repo, "rev-parse", "HEAD")
    monkeypatch.setattr(transition_guard, "resolve_contract_base", lambda root: base)
    commit_policy(repo, v1("new"))
    with pytest.raises(ApprovalError, match="policy accept"):
        transition_guard.validate_legacy_risk_boundary(repo)
    git(repo, "reset", "-q", "--hard", base)
    (repo / ".harness/verification.yaml").write_text("checks: []\n", encoding="utf-8")
    git(repo, "commit", "-qam", "drop the check")
    with pytest.raises(ApprovalError, match="policy accept"):
        transition_guard.validate_legacy_risk_boundary(repo)


def test_first_enablement_without_a_trusted_enabled_policy_is_adoption(repo, monkeypatch):
    from keepsail.core import transition_guard

    disabled = commit_policy(repo, v1(enabled=False))
    monkeypatch.setattr(transition_guard, "resolve_contract_base", lambda root: disabled)
    commit_policy(repo, v1("adopted"))
    transition_guard.validate_legacy_risk_boundary(repo)

    def no_base(root):
        raise ApprovalError("no trusted baseline")

    monkeypatch.setattr(transition_guard, "resolve_contract_base", no_base)
    transition_guard.validate_legacy_risk_boundary(repo)


def test_no_enabled_base_still_makes_a_required_check_change_a_risk_boundary(repo):
    """Plan C2.1: the required-check contract is a risk boundary also when the
    trusted base has no enabled policy; enabling a first policy stays adoption."""
    from keepsail.core.risk_boundary import delivery_risk_boundary
    from keepsail.core.transition_guard import risk_boundary_change_required

    disabled = commit_policy(repo, v1(enabled=False))
    adopted = commit_policy(repo, v1("adopted"))
    assert not delivery_risk_boundary(repo, base=disabled, head=adopted).changed
    (repo / ".harness/verification.yaml").write_text("checks: []\n", encoding="utf-8")
    git(repo, "commit", "-qam", "drop the check")
    head = git(repo, "rev-parse", "HEAD")
    boundary = delivery_risk_boundary(repo, base=disabled, head=head)
    assert boundary.changed and boundary.base.state == "disabled"
    assert "required check removed: user/fixture" in boundary.labels
    # The contract rows plus the file-level row of verification.yaml itself.
    assert {row["object"] for row in boundary.differences} == {"checks", "files"}
    assert risk_boundary_change_required(repo, base=disabled, head=head,
                                         changed_paths={".harness/verification.yaml"})
    payload = boundary.acceptance(change_id="delivery", plan_subject_id="plan:one")
    assert payload["predecessor_policy_digest"] is None
    assert payload["target_policy_state"] == "disabled"
    assert validate_acceptance_payload(deepcopy(payload)) == payload
    require_matching_acceptance(boundary, payload, change_id="delivery",
                                plan_subject_id="plan:one")
    with pytest.raises(ApprovalError, match="does not match the recomputed change"):
        require_matching_acceptance(boundary, {**payload, "obligation_changes": []},
                                    change_id="delivery", plan_subject_id="plan:one")


@pytest.mark.parametrize("base_policy", ["enabled", "disabled"])
def test_any_byte_change_of_verification_yaml_is_a_risk_boundary(repo, monkeypatch, base_policy):
    """Plan C2.1: a Change that modifies .harness/verification.yaml is a risk-boundary
    change even when the normalized required-check contract stays the same, in every
    policy situation, and the owner's acceptance must include the file-level change."""
    from keepsail.core import transition_guard
    from keepsail.core.risk_boundary import delivery_risk_boundary

    base = (git(repo, "rev-parse", "HEAD") if base_policy == "enabled"
            else commit_policy(repo, v1(enabled=False)))
    path = repo / ".harness/verification.yaml"
    path.write_text(path.read_text(encoding="utf-8") + "# execution notes\n", encoding="utf-8")
    git(repo, "commit", "-qam", "touch verification.yaml only")
    head = git(repo, "rev-parse", "HEAD")
    boundary = delivery_risk_boundary(repo, base=base, head=head)
    assert boundary.base_checks["digest"] == boundary.target_checks["digest"]
    assert boundary.changed
    assert [(row["object"], row["path"], row["direction"]) for row in boundary.differences] == [
        ("files", "/.harness~1verification.yaml", "changed")]
    assert boundary.labels == [
        "required-check configuration file changed: .harness/verification.yaml"]
    assert transition_guard.risk_boundary_change_required(
        repo, base=base, head=head, changed_paths={".harness/verification.yaml"})
    payload = boundary.acceptance(change_id="delivery", plan_subject_id="plan:one")
    assert payload["obligation_changes"] == boundary.differences
    assert validate_acceptance_payload(deepcopy(payload)) == payload
    require_matching_acceptance(boundary, payload, change_id="delivery",
                                plan_subject_id="plan:one")
    with pytest.raises(ApprovalError, match="does not match the recomputed change"):
        require_matching_acceptance(boundary, {**payload, "obligation_changes": []},
                                    change_id="delivery", plan_subject_id="plan:one")
    if base_policy == "enabled":
        monkeypatch.setattr(transition_guard, "resolve_contract_base", lambda root: base)
        with pytest.raises(ApprovalError, match="policy accept"):
            transition_guard.validate_legacy_risk_boundary(repo)
