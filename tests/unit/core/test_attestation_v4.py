import json
import subprocess
from copy import deepcopy
from types import SimpleNamespace

import pytest
import yaml

from keepsail.core.attestation_format import _validate_evidence_chain
from keepsail.core.attestation_v4 import make_v4, parse_v4_line, serialize_v4, validate_v4
from keepsail.core.canonical_record import ApprovalError, digest_record
from keepsail.core.check_conclusions import make_conclusions
from keepsail.core.recognition import recognition_policy_digest
from keepsail.core.review_evidence import evidence_digest
from keepsail.core.risk_boundary import compare_risk_boundary

POLICY = {"version": "review-recognition/v1", "policy_digest": "b" * 64}
CURRENT = {"mode": "current", "policy_digest": "b" * 64}


def conclusions():
    return make_conclusions(checked_commit="c" * 40, tree="sha256:" + "d" * 64,
                            trusted_base="a" * 40, contract={"digest": "e" * 64},
                            builtin_version="keepsail-baseline/v1", records=[])


def v4(*, policy=None, bases=None):
    snapshot = {"schema_version": "lifecycle-snapshot/v4", "change_id": "delivery"}
    snapshot["digest"] = digest_record(snapshot)
    return make_v4(change_id="delivery", trusted_base="a" * 40,
                   policy=POLICY if policy is None else policy,
                   recognition_basis={"plan": CURRENT, "code": CURRENT} if bases is None
                   else bases,
                   authorization=None, check_conclusions=conclusions(), lifecycle=snapshot)


@pytest.mark.parametrize("failed_subject,blocked", [("code:current", True), ("code:other", False)])
def test_no_review_replay_checks_retained_failure_for_same_subject(
    tmp_path, monkeypatch, failed_subject, blocked,
):
    from keepsail.core import attestation_replay, no_review
    from keepsail.core.change_log import ChangeLog
    from keepsail.core.events import Actor, Event

    base = "a" * 40
    code = {"subject_id": "code:current", "base": base, "head": "b" * 40, "manifest": []}
    approval = {"approval_id": "approval:one", "evidence_id": "missing"}
    state = SimpleNamespace(
        effective_approval=approval, evidence_references=[], current_code_subject=code,
        coverage_manifest=[], implementation_assessments=[],
    )
    actor = Actor(type="agent", identifier="test")
    events = [
        Event(event_id="failed", type="code_review_failed", change_id="delivery", timestamp="",
              actor=actor, framework="plain",
              payload={"code_subject": {"subject_id": failed_subject}}),
        Event(event_id="no-review", type="code_review_not_required", change_id="delivery",
              timestamp="", actor=actor, framework="plain",
              payload={"trusted_base": base, "subject_id": "code:current"}),
    ]
    monkeypatch.setattr(attestation_replay, "validate_approval", lambda value, **kwargs: value)
    monkeypatch.setattr(attestation_replay, "has_unresolved_candidate", lambda value: False)
    monkeypatch.setattr(attestation_replay, "validate_code_subject", lambda value, **kwargs: value)
    monkeypatch.setattr(attestation_replay, "make_code_subject", lambda *args, **kwargs: code)
    monkeypatch.setattr(attestation_replay, "events_from_replay",
                        lambda *args, **kwargs: events)
    monkeypatch.setattr(attestation_replay, "missing_coverage", lambda *args: [])
    monkeypatch.setattr(attestation_replay, "_review_reference_blockers", lambda *args: [])
    monkeypatch.setattr(no_review, "verify_no_review_binding", lambda *args: None)
    blockers = attestation_replay._new_contract_blockers(
        tmp_path, state, "delivery", [], recognition=SimpleNamespace(policy_digest=None),
        base=base, head="b" * 40, replay=ChangeLog(tmp_path, "delivery"),
        code_review_required=False,
    )
    assert any("retained evidence contains a code review failure" in message
               for message in blockers) is blocked


@pytest.mark.parametrize("case", ["other-subject", "same-subject", "missing", "tampered"])
def test_no_review_snapshot_checks_retained_historical_failures(case):
    from keepsail.core.attestation_format import _validate_historical_review_failures

    original = {
        "event_id": "failure", "type": "code_review_failed", "change_id": "delivery",
        "timestamp": "2026-01-01T00:00:00Z", "actor": {"type": "agent", "identifier": "reviewer"},
        "framework": "plain", "payload": {"code_subject": {"subject_id": (
            "code:current" if case == "same-subject" else "code:other")}},
    }
    row = {"source_event_id": "failure", "type": "code_review_failed",
           "source_event_digest": digest_record(original), "source_event": original}
    if case == "missing":
        del row["source_event"]
    elif case == "tampered":
        row["source_event_digest"] = "x" * 64
    if case == "other-subject":
        _validate_historical_review_failures([row], "delivery", "code:current")
    else:
        with pytest.raises(ApprovalError):
            _validate_historical_review_failures([row], "delivery", "code:current")


@pytest.mark.parametrize("case", ["valid", "legacy-signed", "mismatch", "missing",
                                  "undeclared"])
def test_v1_risk_boundary_delivery_needs_the_matching_owner_acceptance(
    tmp_path, monkeypatch, case,
):
    """Exercise real Git objects; lifecycle replay is tested separately."""
    from keepsail.core import attestation_v4 as replay
    from keepsail.core import risk_boundary

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True,
                                       encoding="utf-8").strip()

    recognition = {"version": "review-recognition/v1", "enabled": True, "process": {
        "id": "old", "version": "v1", "kinds": ["plan", "code"],
        "issuers": ["owner"], "evidence_forms": ["json"]}}
    recognition["process"]["policy_digest"] = recognition_policy_digest(recognition)
    harness = tmp_path / ".harness"
    harness.mkdir()
    (harness / "review-recognition.yaml").write_text(yaml.safe_dump(recognition), encoding="utf-8")
    checks = "checks:\n- id: fixture\n  command: [python, -c, pass]\n  must_pass: true\n"
    (harness / "verification.yaml").write_text(checks, encoding="utf-8")
    (tmp_path / "plan.md").write_text("# Replace the review process\n", encoding="utf-8")
    git("init", "-q", "-b", "main")
    git("config", "user.email", "fixture@example.invalid")
    git("config", "user.name", "fixture")
    git("add", ".")
    git("commit", "-qm", "trusted base")
    base = git("rev-parse", "HEAD")
    git("switch", "-qc", "candidate")
    changed = deepcopy(recognition)
    changed["process"]["id"] = "new"
    changed["process"]["policy_digest"] = recognition_policy_digest(changed)
    (harness / "review-recognition.yaml").write_text(yaml.safe_dump(changed), encoding="utf-8")
    evidence = harness / "attestations/v4/delivery.jsonl"
    evidence.parent.mkdir(parents=True)
    evidence.write_text("{}\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-qm", "candidate replaces the process")
    head = git("rev-parse", "HEAD")
    policy_digest = recognition["process"]["policy_digest"]
    boundary = compare_risk_boundary(tmp_path, base=base, head=head)
    assert boundary is not None and boundary.changed
    assert {row["path"] for row in boundary.differences} >= {
        "/processes_by_kind/plan/id", "/processes_by_kind/code/id"}
    acceptance = boundary.acceptance(change_id="delivery", plan_subject_id="plan:test")
    authorization = {"acceptance": acceptance, "event_id": "01ACCEPT",
                     "actor": {"type": "human", "identifier": "owner"},
                     "ts": "2026-11-28T00:00:00Z"}
    bases = {"plan": {"mode": "current", "policy_digest": policy_digest},
             "code": {"mode": "current", "policy_digest": policy_digest}}
    if case == "legacy-signed":
        authorization = {"version": "policy-authorization/v1", "kind": "transition"}
    elif case == "mismatch":
        authorization["acceptance"] = {**acceptance, "target_checks_digest": "0" * 64}
    elif case == "missing":
        authorization = None
    record = {"trusted_base": base, "change_id": "delivery",
              "policy": {"version": "review-recognition/v1", "policy_digest": policy_digest},
              "lifecycle": {}, "authorization": authorization, "recognition_basis": bases,
              "check_conclusions": {"required_checks_digest": boundary.base_checks["digest"],
                                    "builtin_checks_version": "keepsail-baseline/v1"}}
    commitments = ([] if case == "undeclared"
                   else [{"id": "RISK-BOUNDARY", "text": "Replace the review process"}])
    approval = {"subject_id": "plan:test", "subject": {"commitments": commitments}}
    code = {"subject_id": "code:test", "manifest": [{"path": ".harness/review-recognition.yaml"}]}
    state = SimpleNamespace(coverage_manifest=code["manifest"])
    monkeypatch.setattr(risk_boundary, "validate_plan_subject", lambda value, **kwargs: value)
    monkeypatch.setattr(replay, "validate_v4", lambda value: value)
    monkeypatch.setattr(replay, "validate_approval", lambda *args, **kwargs: approval)
    monkeypatch.setattr(replay, "validate_code_subject", lambda *args, **kwargs: code)
    monkeypatch.setattr(replay, "_require_committed_record", lambda *args: None)
    monkeypatch.setattr(replay, "expand_snapshot", lambda *args, **kwargs: [])
    monkeypatch.setattr(replay, "wrap_derived_completion", lambda lines: lines)
    monkeypatch.setattr(replay, "check_recognized_attestation", lambda *args, **kwargs: [])
    monkeypatch.setattr(replay, "derive_state", lambda path: {"delivery": state})
    monkeypatch.setattr(replay, "_new_contract_blockers", lambda *args, **kwargs: [])
    monkeypatch.setattr(replay, "_knowledge_attestation", lambda *args, **kwargs: None)
    monkeypatch.setattr(replay, "events_from_replay", lambda *args, **kwargs: [])
    monkeypatch.setattr(replay, "gate_bypass_disclosure", lambda events: {"undisclosed": False})
    monkeypatch.setattr(replay, "derive_independence", lambda events: {
        kind: {"skipped": False, "override": False} for kind in ("plan_review", "code_review")})
    monkeypatch.setattr(replay, "verify_check_conclusions", lambda *args, **kwargs: {})

    if case == "valid":
        result = replay.verify_v4_delivery(tmp_path, record, base=base, head=head, entries=[])
        assert result["target_policy_digest"] == changed["process"]["policy_digest"]
        assert result["code_review_required"] is True
        assert result["risk_boundary"]["actor"] == {"type": "human", "identifier": "owner"}
        assert result["risk_boundary"]["obligation_changes"] == boundary.differences
    else:
        expected = {"legacy-signed": "no longer accepted",
                    "mismatch": "does not match the recomputed change",
                    "missing": "needs the owner's recorded policy acceptance",
                    "undeclared": "RISK-BOUNDARY"}
        with pytest.raises(ApprovalError, match=expected[case]):
            replay.verify_v4_delivery(tmp_path, record, base=base, head=head, entries=[])


def test_envelope_round_trips_canonical_single_line():
    record = v4()
    data = serialize_v4(record)
    assert parse_v4_line(data) == record
    for partial in (data[:-1], data[:100], data + b"\n"):
        with pytest.raises(ApprovalError):
            parse_v4_line(partial)
    with pytest.raises(ApprovalError, match="duplicate"):
        parse_v4_line(b'{"schema_version":"attestation/v4","schema_version":"x"}\n')
    with pytest.raises(ApprovalError, match="not canonical"):
        parse_v4_line((json.dumps(record) + "\n").encode())


def test_bases_snapshot_and_conclusions_are_bound_to_the_envelope():
    record = v4()
    for mutate in (lambda x: x["lifecycle"].update(change_id="other"),
                   lambda x: x["lifecycle"].update(digest="0" * 64),
                   lambda x: x["lifecycle"].update(schema_version="attestation/v2"),
                   lambda x: x["recognition_basis"]["plan"].update(policy_digest="c" * 64),
                   lambda x: x["recognition_basis"]["code"].update(mode="continued_plan"),
                   lambda x: x["recognition_basis"].update(plan=None),
                   lambda x: x["check_conclusions"].update(version="check-conclusions/v0"),
                   lambda x: x.update(schema_version="attestation/v3"),
                   lambda x: x.update(trusted_base="main")):
        changed = deepcopy(record)
        mutate(changed)
        changed["digest"] = digest_record({k: v for k, v in changed.items() if k != "digest"})
        with pytest.raises(ApprovalError):
            validate_v4(changed)
    tampered = deepcopy(record)
    tampered["check_conclusions"]["trusted_base"] = "f" * 40
    with pytest.raises(ApprovalError, match="digest mismatch"):
        validate_v4(tampered)


def test_without_a_trusted_policy_there_are_no_bases():
    none = {"version": None, "policy_digest": None}
    assert validate_v4(v4(policy=none, bases={"plan": None, "code": None}))
    with pytest.raises(ApprovalError, match="need a trusted recognition policy"):
        v4(policy=none)
    with pytest.raises(ApprovalError):
        v4(policy={"version": None, "policy_digest": "b" * 64},
           bases={"plan": None, "code": None})
    # A required-check change carries the owner's acceptance also without a
    # trusted policy (plan C2.1); its content is verified against the recomputed
    # boundary by verify_v4_delivery (test_attestation_v4_gate.py).
    record = v4(policy=none, bases={"plan": None, "code": None})
    record["authorization"] = {"acceptance": {}}
    record["digest"] = digest_record({k: v for k, v in record.items() if k != "digest"})
    assert validate_v4(record)["authorization"] == {"acceptance": {}}
    record["authorization"] = "accepted"
    record["digest"] = digest_record({k: v for k, v in record.items() if k != "digest"})
    with pytest.raises(ApprovalError, match="authorization must be an object"):
        validate_v4(record)


def test_snapshot_replays_retained_evidence_supersession_and_id_consistency():
    first = {"version": "review-evidence/v1", "evidence_id": "first", "kind": "plan",
             "subject_id": "plan:one", "decision": "reject", "issuer": "owner",
             "process": {"id": "review", "version": "v1"}, "form": "json",
             "original_evidence": {"decision": "reject"}, "provenance": {}}
    second = {**first, "evidence_id": "second", "decision": "approve", "supersedes": "first"}

    def row(evidence):
        return {"type": "review_evidence_imported", "payload": {
            "evidence": evidence, "evidence_digest": evidence_digest(evidence),
            "subject_id": evidence["subject_id"]}}

    _validate_evidence_chain([row(first), row(second)], "delivery")
    with pytest.raises(ApprovalError, match="supersedes"):
        _validate_evidence_chain([row(second)], "delivery")
    with pytest.raises(ApprovalError, match="reused"):
        _validate_evidence_chain([row(first), row({**first, "decision": "approve"})], "delivery")
