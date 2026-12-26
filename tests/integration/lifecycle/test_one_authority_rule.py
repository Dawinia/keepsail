"""The merge gate judges a delivery by the rules the writer applies to each step."""

from __future__ import annotations

import json
from collections.abc import Callable
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

from keepsail.core.attestation_format import expand_snapshot
from keepsail.core.attestation_v4 import parse_v4_line
from keepsail.core.change_log import ChangeLog
from keepsail.core.emit_validation import EmitPreconditionError, validate_preconditions
from keepsail.core.events import parse_event_line
from keepsail.core.review_evidence import evidence_digest
from tests.integration.lifecycle.policy_repo import (
    OLD_PROCESS,
    OWNER_PROCESS,
    PolicyRepo,
    v1_policy,
    v2_policy,
)
from tests.integration.lifecycle.test_attestation_v4_gate import (
    messages,
    retain_tampered,
    rows,
    situation_a,
    situation_b,
    verdict,
)

Record = dict[str, Any]


def _assessment(**changes: Any) -> Callable[[Record], None]:
    def alter(record: Record) -> None:
        for row in rows(record, "implementation_recorded"):
            row["payload"]["assessment"].update(changes)
    return alter


def _evidence_index(record: Record, kind: str) -> int:
    lifecycle = record["lifecycle"]["lifecycle"]
    return next(i for i, row in enumerate(lifecycle) if row["type"] == "review_evidence_imported"
                and row["payload"]["evidence"]["kind"] == kind)


def _plan_rejected_later(record: Record) -> None:
    lifecycle, index = record["lifecycle"]["lifecycle"], _evidence_index(record, "plan")
    later = deepcopy(lifecycle[index])
    evidence = later["payload"]["evidence"]
    evidence.update(supersedes=evidence["evidence_id"], evidence_id="later", decision="reject")
    later["payload"]["evidence_digest"] = evidence_digest(evidence)
    lifecycle.insert(index + 1, later)


def _code_reviewed_early(record: Record) -> None:
    lifecycle = record["lifecycle"]["lifecycle"]
    early = lifecycle.pop(_evidence_index(record, "code"))
    lifecycle.insert(next(i for i, row in enumerate(lifecycle)
                          if row["type"] == "implementation_complete"), early)


def _approval_names_no_conclusion(record: Record) -> None:
    for row in rows(record, "plan_approved"):
        for key in ("review_reference_version", "evidence_id", "evidence_digest"):
            del row["payload"][key]


def _without(step: str, key: str) -> Callable[[Record], None]:
    def alter(record: Record) -> None:
        for row in rows(record, step):
            del row["payload"][key]
    return alter


def _added_after(step: str, added: str, payload: Record) -> Callable[[Record], None]:
    def alter(record: Record) -> None:
        lifecycle, row = record["lifecycle"]["lifecycle"], rows(record, step)[0]
        lifecycle.insert(lifecycle.index(row) + 1, {**row, "type": added, "payload": payload})
    return alter


def _assessed_before_approval(record: Record) -> None:
    lifecycle, row = record["lifecycle"]["lifecycle"], rows(record, "implementation_recorded")[0]
    lifecycle.remove(row)
    lifecycle.insert(lifecycle.index(rows(record, "plan_approved")[0]), row)


def _assessed_after_completion(record: Record) -> None:
    lifecycle, row = record["lifecycle"]["lifecycle"], rows(record, "implementation_recorded")[0]
    lifecycle.remove(row)
    lifecycle.insert(lifecycle.index(rows(record, "implementation_complete")[0]) + 1, row)


def _approved_twice(record: Record) -> None:
    lifecycle, row = record["lifecycle"]["lifecycle"], rows(record, "plan_approved")[0]
    lifecycle.insert(lifecycle.index(row) + 1, deepcopy(row))


def _another_conclusion(
    kind: str, step: str, added: str = "review_evidence_imported", **changes: Any,
) -> Callable[[Record], None]:
    """A copy of the imported conclusion, altered by `changes`, right after `step`."""
    def alter(record: Record) -> None:
        imported = record["lifecycle"]["lifecycle"][_evidence_index(record, kind)]["payload"]
        evidence = {**imported["evidence"], **changes}
        _added_after(step, added, {"evidence": evidence, "subject_id": evidence["subject_id"],
                                   "evidence_digest": evidence_digest(evidence)})(record)
    return alter


CASES = {
    "unknown-commitment": (_assessment(affected_commitments=["no-such"]),
                           "references an unknown commitment"),
    "other-approval": (_assessment(approval_id="approval:other"),
                       "uses a different plan approval"),
    "empty-assessment": (_assessment(reasons=[]), "needs non-empty reasons"),
    "other-change": (_assessment(change_id="other"), "belongs to another Change"),
    "rejected-later": (_plan_rejected_later, "superseded by a later conclusion"),
    "reviewed-early": (_code_reviewed_early, "requires a current subject"),
    "no-conclusion-named": (_approval_names_no_conclusion, "evidence_id does not match approval"),
    "no-plan-subject": (_without("plan_ready", "plan_subject_ref"),
                        "requires a complete plan subject"),
    "no-code-subject": (_without("implementation_complete", "code_subject_ref"),
                        "unrecognized code subject version"),
    "no-check-conclusions": (_added_after("implementation_started", "verification_passed", {}),
                             "verification needs check conclusions"),
    "assessed-before-approval": (_assessed_before_approval, "requires an applicable plan approval"),
    "assessed-after-completion": (_assessed_after_completion,
                                  "missing implementation assessment for the current plan"),
    "approved-twice": (_approved_twice, "there is no submitted revision to conclude on"),
    "imported-twice": (_another_conclusion("plan", "plan_approved"), "was already imported"),
    "other-plan": (_another_conclusion("plan", "plan_approved", evidence_id="other",
                                       subject_id="plan:other"),
                   "does not match the current subject"),
    "other-code": (_another_conclusion("code", "implementation_complete", evidence_id="other",
                                       subject_id="code:other"),
                   "does not match the current subject"),
    "other-candidate-rejected": (_another_conclusion("plan", "plan_approved", "plan_rejected",
                                                     evidence_id="other", decision="reject",
                                                     subject_id="plan:other"),
                                 "plan rejection requires its imported evidence"),
    "other-candidate-withdrawn": (_added_after("plan_ready", "plan_withdrawn",
                                               {"candidate_id": "plan:other"}),
                                  "plan withdrawal does not match the current candidate"),
}


def _reference_on_another_step(record: Record) -> None:
    for row in rows(record, "implementation_started"):
        row["payload"]["review_reference_version"] = "review-reference/v2"


def _rests_on_history(kind: str) -> Callable[[Record], None]:
    def alter(record: Record) -> None:
        index = _evidence_index(record, kind)
        record["lifecycle"]["lifecycle"][index]["payload"]["historical_only"] = True
    return alter


ALREADY_REFUSED = {
    "reference-on-another-step": (_reference_on_another_step, "on an unsupported lifecycle event"),
    "plan-rests-on-history": (_rests_on_history("plan"), "kept only as history"),
    "code-rests-on-history": (_rests_on_history("code"), "kept only as history"),
}


@pytest.mark.parametrize("policy", ["v1", "none"])
@pytest.mark.parametrize("case", [*CASES, *ALREADY_REFUSED])
def test_the_gate_refuses_the_altered_record(tmp_path: Path, case: str, policy: str) -> None:
    alter, reason = (CASES | ALREADY_REFUSED)[case]
    if policy == "v1":
        repo, _ = situation_b(tmp_path)
        base = repo.base
    else:
        repo, _, base = situation_a(tmp_path)
    assert verdict(repo, base)[0] == 0
    retain_tampered(repo, alter)
    code, envelope = verdict(repo, base)
    assert code == 2 and reason in messages(envelope), envelope


@pytest.mark.parametrize("case", [*CASES, "reference-on-another-step"])
def test_the_writer_refuses_the_same_step_for_the_same_reason(tmp_path: Path, case: str) -> None:
    alter, reason = (CASES | ALREADY_REFUSED)[case]
    repo, _ = situation_b(tmp_path)
    retain_tampered(repo, alter)
    record = parse_v4_line((repo.harness / "attestations/v4/delivery.jsonl").read_bytes())
    lines = expand_snapshot(record["lifecycle"])
    refused = []
    for i, line in enumerate(lines):
        before = ChangeLog(repo.root, "delivery", "".join(f"{x}\n" for x in lines[:i]).encode())
        try:
            validate_preconditions(before, parse_event_line(line))
        except EmitPreconditionError as exc:
            refused.append(str(exc))
    assert any(reason in message for message in refused), refused


def test_the_writer_takes_a_review_reference_only_on_a_conclusion(tmp_path: Path) -> None:
    """A passing record's other steps are accepted as they are and refused with a reference."""
    _, reason = ALREADY_REFUSED["reference-on-another-step"]
    repo, _ = situation_b(tmp_path)
    record = parse_v4_line((repo.harness / "attestations/v4/delivery.jsonl").read_bytes())
    lines = expand_snapshot(record["lifecycle"])
    others = []
    for i, line in enumerate(lines):
        before = ChangeLog(repo.root, "delivery", "".join(f"{x}\n" for x in lines[:i]).encode())
        validate_preconditions(before, parse_event_line(line))
        step = json.loads(line)
        if step["type"] in {"plan_approved", "code_review_passed"}:
            continue
        others.append(step["type"])
        step["payload"]["review_reference_version"] = "review-reference/v2"
        with pytest.raises(EmitPreconditionError, match=reason):
            validate_preconditions(before, parse_event_line(json.dumps(step)))
    assert others == ["intent_declared", "plan_ready", "review_evidence_imported",
                      "implementation_started", "implementation_recorded",
                      "implementation_complete", "review_evidence_imported"]


POLICIES = {
    "v1": (v1_policy(), OLD_PROCESS, True),
    "v2-full": (v2_policy(plan=OWNER_PROCESS, code_review="full"), OWNER_PROCESS, True),
    "v2-off": (v2_policy(plan=OWNER_PROCESS, code_review="off"), OWNER_PROCESS, False),
}


def _approved_again(root: Path, policy: dict[str, Any], process: dict[str, str]) -> PolicyRepo:
    """Implementation is recorded, then a commitment is added and approved."""
    repo, _ = PolicyRepo.approved(root, policy, "delivery", process)
    (repo.root / "product.txt").write_text("product\n", encoding="utf-8")
    repo.commit("implement")
    repo.record("delivery", ["product.txt"])
    repo.ok("plan", "redeclare", "delivery", "--reason", "one more commitment", "--plan",
            "plan.md", "--commitment", "goal=Deliver the approved change",
            "--commitment", "second=Another commitment")
    revision = repo.state("delivery").pending_revision["subject"]["subject_id"]
    repo.ok("review", "import", "delivery", "--evidence", "-", data=repo.evidence(
        "delivery", "plan", revision, process, policy, evidence_id="second"))
    return repo


def _log(repo: PolicyRepo) -> dict[str, bytes]:
    return {path.name: path.read_bytes()
            for path in (repo.harness / "changes/delivery").glob("events*")}


@pytest.mark.parametrize("name", POLICIES)
def test_done_needs_an_assessment_of_the_current_approval(tmp_path: Path, name: str) -> None:
    policy, process, reviewed = POLICIES[name]
    repo = _approved_again(tmp_path / "repo", policy, process)
    before = _log(repo)
    refused = repo.cli("done", "delivery")
    assert refused.exit_code == 2 and "implementation record delivery" in refused.output
    assert _log(repo) == before
    repo.record("delivery", ["product.txt"])
    repo.ok("done", "delivery")
    if reviewed:
        repo.code_review("delivery", process, policy)
    repo.attest("delivery")
    code, envelope = verdict(repo, repo.base)
    assert code == 0, envelope


def test_a_change_already_past_done_needs_only_the_record(tmp_path: Path, monkeypatch) -> None:
    from keepsail.cli import done
    from keepsail.core import emit_validation

    policy, process, _ = POLICIES["v1"]
    repo = _approved_again(tmp_path / "repo", policy, process)
    with monkeypatch.context() as patch:  # an earlier version accepted this completion
        for module in (done, emit_validation):
            patch.setattr(module, "implementation_record_problems", lambda *args: [])
        repo.ok("done", "delivery")
    repo.code_review("delivery", process, policy)
    repo.ok("verify", "delivery")
    refused = repo.cli("attest", "write", "delivery")
    assert refused.exit_code == 1 and "keepsail implementation record" in refused.output
    repo.record("delivery", ["product.txt"])
    repo.ok("attest", "write", "delivery")
    repo.commit("retain the delivery record")
    code, envelope = verdict(repo, repo.base)
    assert code == 0, envelope
