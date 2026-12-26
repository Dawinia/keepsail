"""Use of knowledge: plan-time delivery, the reviewer export, reconcile statements.

Plan docs/plans/2026-12-03-knowledge-use.md, scenarios 1, 2, 2a, 4, 5 and 7.
"""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path

import pytest

from keepsail.core.approval import approval_record
from keepsail.core.attestation_v4 import parse_v4_line
from keepsail.core.clock import utc_now_iso
from keepsail.core.emit_validation import EmitPreconditionError
from keepsail.core.events import Actor, Event
from keepsail.core.git_subject import resolve_contract_base
from keepsail.core.knowledge import KnowledgeError, prepare
from keepsail.core.reducer import derive_state
from keepsail.core.review_basis import resolve_local_review_basis
from keepsail.core.review_evidence import REVIEW_REFERENCE_VERSION, evidence_digest
from keepsail.core.subject_builder import make_code_subject
from keepsail.core.ulid import new_event_id
from keepsail.store import changes
from tests.change_logs import log as change_log
from tests.integration.lifecycle.test_knowledge_gate import (
    CONFIG,
    on_main,
    review,
    verdict,
)
from tests.unit.core.test_knowledge import Workspace, git, version, write_record

TIER2_BODY = ("Records live in one place.\n\n```review\n"
              "The store still writes one file per record.\n```")


def state(w: Workspace, change: str):
    return derive_state(changes.read(w.root, change))[change]


def deliver(w: Workspace, change: str, scope: str | None = None, *, code: int = 0) -> dict:
    w.counter += 1
    return w.cli("knowledge", "deliver", change, "--operation-id", f"d-{change}-{w.counter}",
                 "--expected-revision", w.revision(change),
                 *(["--scope", scope] if scope is not None else []), code=code).get("data", {})


def plan_ready(w: Workspace, change: str, scope: str | None, *, code: int = 0) -> dict:
    result = w.runner.invoke(
        __import__("keepsail.cli", fromlist=["main"]).main,
        ["--workspace", str(w.root), "plan", "ready", change, "--plan", "plan.md",
         *(["--scope", scope] if scope is not None else []), "--commitment", "db=Use PostgreSQL"])
    assert result.exit_code == code, result.output
    return {"output": result.output}


def export(w: Workspace, change: str, kind: str, *, code: int = 0) -> dict:
    result = w.runner.invoke(
        __import__("keepsail.cli", fromlist=["main"]).main,
        ["--workspace", str(w.root), "--json", "knowledge", "export", change, "--for", kind])
    assert result.exit_code == code, result.output
    return json.loads(result.stdout)


def reject_plan(w: Workspace, change: str, subject: str, eid: str) -> None:
    evidence = {
        "version": "review-evidence/v1", "evidence_id": eid, "kind": "plan",
        "subject_id": subject, "decision": "reject", "issuer": "owner",
        "process": {"id": "owner-review", "version": "1"},
        "original_evidence": {"decision": "reject", "source": "isolated test fixture"},
        "provenance": {"policy_digest": w.review["process"]["policy_digest"]},
    }
    w.cli("review", "import", change, "--evidence", str(w.write(evidence)))


def build_use_workspace(root: Path) -> Workspace:
    w = Workspace(root, verification_config=CONFIG)

    def records() -> None:
        write_record(w.root, version(), change=None)
        write_record(w.root, version(knowledge_id="db-layer", body="Only src/db talks to SQL",
                                     selector={"paths": ["src/db"]}), change=None)

    on_main(w, "recognize constraints", records)
    w.cli("change", "start", "change-b", "--framework", "plain")
    return w


@pytest.fixture
def use_workspace(from_template) -> Workspace:
    """change-a is in flight; the trusted base carries a global and a path constraint."""
    return from_template("knowledge-use", build_use_workspace)


def test_plan_ready_requires_a_current_delivery_under_its_own_scope(use_workspace):
    w = use_workspace
    out = plan_ready(w, "change-b", "[src/db/a.py]", code=2)["output"]
    assert "knowledge deliver change-b --scope" in out
    deliver(w, "change-b", "[docs/readme.md]")          # db-layer does not apply there
    plan_ready(w, "change-b", "[src/db/a.py]", code=2)  # ... but it applies to this scope
    delivery = deliver(w, "change-b", "[src/db/a.py]")
    assert {c["knowledge_id"] for c in delivery["constraints"]} == {"database-choice",
                                                                     "db-layer"}
    plan_ready(w, "change-b", "[src/db/a.py]")
    subject = state(w, "change-b").pending_revision["subject"]
    assert subject["knowledge_basis"]["digest"] == delivery["basis_digest"]


def test_the_refusal_names_a_deliver_command_that_works(use_workspace):
    w = use_workspace
    out = plan_ready(w, "change-b", "[src/db/a.py]", code=2)["output"]
    [command] = re.findall(r"`keepsail (knowledge deliver change-b [^`]+)`", out)
    for placeholder, value in (("<the plan's scope>", "'[src/db/a.py]'"),
                               ("<a new id>", "first-delivery")):
        assert placeholder in command
        command = command.replace(placeholder, value)
    w.cli(*shlex.split(command))
    plan_ready(w, "change-b", "[src/db/a.py]")


def test_without_a_scope_a_path_constraint_is_unknown_and_blocks(use_workspace):
    w = use_workspace
    deliver(w, "change-b")
    out = plan_ready(w, "change-b", None, code=2)["output"]
    assert "unknown applicability" in out


def test_a_revised_scope_replaces_the_old_one(use_workspace):
    w = use_workspace
    deliver(w, "change-b", "[src/db/a.py]")
    plan_ready(w, "change-b", "[src/db/a.py]")
    first = state(w, "change-b").pending_revision["subject"]["subject_id"]
    assert export(w, "change-b", "plan")["data"]["subject_id"] == first
    reject_plan(w, "change-b", first, "plan-b-1")
    export(w, "change-b", "plan", code=2)                # rejected: nothing awaits review
    stale = deliver(w, "change-b", "[src/db/a.py]")
    delivery = deliver(w, "change-b", "[docs/readme.md]")
    assert {c["knowledge_id"] for c in delivery["constraints"]} == {"database-choice"}
    plan_ready(w, "change-b", "[docs/readme.md]")
    exported = export(w, "change-b", "plan")["data"]
    assert exported["subject_id"] != first
    assert [c["knowledge_id"] for c in exported["constraints"]] == ["database-choice"]
    # The writer recomputes a delivery under the scope its request carries.
    request = {"schema_version": "knowledge-trace-op/v1", "operation_id": "forged",
               "expected_revision": w.revision("change-b"), "change_id": "change-b",
               "scope": ["docs/readme.md"],
               "delivery": {k: stale[k] for k in ("change_id", "constraints", "guidance",
                                                  "basis_digest", "evaluated", "context",
                                                  "exemptions")}}
    with pytest.raises(KnowledgeError, match="does not equal the current applicable set"):
        prepare(w.root, "knowledge_supplied", request,
                log=changes.read(w.root, "change-b"))


def test_export_follows_the_real_transitions(use_workspace):
    w = use_workspace
    delivery = deliver(w, "change-b", "[src/db/a.py]")
    plan_ready(w, "change-b", "[src/db/a.py]")
    plan = export(w, "change-b", "plan")["data"]
    assert plan["subject_id"] == state(w, "change-b").pending_revision["subject"]["subject_id"]
    assert [(c["knowledge_id"], c["body"]) for c in plan["constraints"]] == [
        (c["knowledge_id"], c["body"]) for c in delivery["constraints"]]
    review(w, "change-b", "plan", plan["subject_id"], "plan-b")
    out = export(w, "change-b", "plan", code=2)
    assert "awaits review" in out["errors"][0]["message"]
    deliver(w, "change-b")                                # the basis now holds the approval
    w.cli("implementation", "start", "change-b")
    (w.root / "src/db").mkdir(parents=True, exist_ok=True)
    (w.root / "src/db/a.py").write_text("x = 1\n", encoding="utf-8")
    git(w.root, "add", "src/db/a.py")
    git(w.root, "commit", "-qm", "implement b")
    approval = state(w, "change-b").effective_approval["approval_id"]
    subject = make_code_subject(w.root, change_id="change-b", approval_id=approval, base="main",
                                knowledge_inputs=changes.knowledge_inputs(w.root, "change-b"))
    assessment = {"assessment": {"approval_id": approval, "affected_commitments": ["db"],
                                 "conclusion": "within_approval", "reasons": ["Implement"],
                                 "references": ["src/db/a.py"]},
                  "coverage": [{"path": row["path"]} for row in subject["manifest"]]}
    w.cli("implementation", "record", "change-b", "--assessment", str(w.write(assessment)))
    w.cli("knowledge", "close-out", "change-b", "--none", "no product knowledge to keep")
    w.cli("done", "change-b")
    code_subject = state(w, "change-b").current_code_subject["subject_id"]
    assert export(w, "change-b", "code")["data"]["subject_id"] == code_subject
    review(w, "change-b", "code", code_subject, "code-b")
    export(w, "change-b", "code", code=2)


def test_an_empty_replacement_scope_can_be_delivered(use_workspace):
    w = use_workspace
    deliver(w, "change-b", "[src/db/a.py]")
    plan_ready(w, "change-b", "[src/db/a.py]")
    subject = state(w, "change-b").pending_revision["subject"]["subject_id"]
    reject_plan(w, "change-b", subject, "reject-b")
    out = plan_ready(w, "change-b", "[]", code=2)["output"]
    assert "exact retained delivery" in out or "--scope" in out   # old scope does not hold
    delivered = deliver(w, "change-b", "[]")
    assert delivered["change_id"] == "change-b"
    # The delivery obligation is now met; what remains is the existing rule that a path
    # constraint with no scope to judge it against has unknown applicability.
    out = plan_ready(w, "change-b", "[]", code=2)["output"]
    assert "unknown applicability" in out and "exact retained delivery" not in out


def approve_first_plan(w: Workspace) -> str:
    """change-b with an approved first plan; returns that plan's subject id."""
    deliver(w, "change-b", "[src/db/a.py]")
    plan_ready(w, "change-b", "[src/db/a.py]")
    subject = state(w, "change-b").pending_revision["subject"]["subject_id"]
    review(w, "change-b", "plan", subject, "plan-b")
    deliver(w, "change-b")
    return subject


def advance(w: Workspace, target: str) -> None:
    """Take change-b from PLAN_APPROVED to TARGET through the public commands."""
    if target == "PLAN_APPROVED":
        return
    w.cli("implementation", "start", "change-b")
    if target != "IMPLEMENTATION_IN_PROGRESS":
        (w.root / "src/db").mkdir(parents=True, exist_ok=True)
        (w.root / "src/db/a.py").write_text("x = 1\n", encoding="utf-8")
        git(w.root, "add", "src/db/a.py")
        git(w.root, "commit", "-qm", "implement b")
        approval = state(w, "change-b").effective_approval["approval_id"]
        subject = make_code_subject(
            w.root, change_id="change-b", approval_id=approval, base="main",
            knowledge_inputs=changes.knowledge_inputs(w.root, "change-b"))
        assessment = {"assessment": {"approval_id": approval, "affected_commitments": ["db"],
                                     "conclusion": "within_approval", "reasons": ["Implement"],
                                     "references": ["src/db/a.py"]},
                      "coverage": [{"path": row["path"]} for row in subject["manifest"]]}
        w.cli("implementation", "record", "change-b", "--assessment", str(w.write(assessment)))
        w.cli("knowledge", "close-out", "change-b", "--none", "no product knowledge to keep")
        w.cli("done", "change-b")
        code = state(w, "change-b").current_code_subject["subject_id"]
        if target == "CODE_REVIEW_REJECTED":
            conclude(w, code, "code-b", "reject", kind="code")
        elif target == "READY_TO_MERGE":
            conclude(w, code, "code-b", "approve", kind="code")
    assert state(w, "change-b").current_state == target


def revise(w: Workspace, text: str = "Use PostgreSQL 16") -> str:
    """Submit a plan revision for change-b; returns the candidate's subject id."""
    w.cli("plan", "redeclare", "change-b", "--reason", "revise", "--plan", "plan.md",
          "--commitment", f"db={text}")
    pending = state(w, "change-b").pending_revision
    assert pending["status"] == "pending"
    return pending["subject"]["subject_id"]


def withdraw(w: Workspace, candidate: str) -> None:
    w.cli("plan", "withdraw", "change-b", "--candidate", candidate, "--reason", "not adopted")


def conclude(w: Workspace, subject: str, eid: str, decision: str, *, kind: str = "plan",
             supersedes: str | None = None, code: int = 0) -> list[str]:
    """Import one conclusion about change-b; returns the event types it wrote."""
    before = len(changes.read(w.root, "change-b").lines)
    evidence = {
        "version": "review-evidence/v1", "evidence_id": eid, "kind": kind,
        "subject_id": subject, "decision": decision, "issuer": "owner",
        "process": {"id": "owner-review", "version": "1"},
        "original_evidence": {"decision": decision, "source": "isolated test fixture"},
        "provenance": {"policy_digest": w.review["process"]["policy_digest"]},
        **({"supersedes": supersedes} if supersedes else {}),
    }
    w.cli("review", "import", "change-b", "--evidence", str(w.write(evidence)), code=code)
    return [json.loads(line)["type"]
            for line in changes.read(w.root, "change-b").lines[before:]]


def export_refusal(w: Workspace) -> str:
    return export(w, "change-b", "plan", code=2)["errors"][0]["message"]


REVISION_STATES = [
    "PLAN_APPROVED", "IMPLEMENTATION_IN_PROGRESS", "AWAITING_CODE_REVIEW",
    "CODE_REVIEW_REJECTED", "READY_TO_MERGE",
]


@pytest.mark.parametrize("lifecycle", REVISION_STATES)
def test_a_revision_awaiting_review_is_exported_in_every_state(use_workspace, lifecycle):
    """#180: whether a plan awaits review does not depend on the lifecycle state."""
    w = use_workspace
    first = approve_first_plan(w)
    advance(w, lifecycle)
    assert "already has a review conclusion" in export_refusal(w)     # the approved plan
    candidate = revise(w)
    assert state(w, "change-b").current_state == lifecycle
    exported = export(w, "change-b", "plan")["data"]
    assert exported["subject_id"] == candidate != first
    assert exported["basis_digest"] == (
        state(w, "change-b").pending_revision["subject"]["knowledge_basis"]["digest"])
    assert {c["knowledge_id"] for c in exported["constraints"]} == {"database-choice", "db-layer"}
    assert conclude(w, candidate, "plan-b-2", "approve") == [
        "review_evidence_imported", "plan_approved"]
    after = state(w, "change-b")
    assert after.effective_approval["subject_id"] == candidate
    assert after.pending_revision is None
    if lifecycle == "PLAN_APPROVED":
        assert after.current_state == "PLAN_APPROVED"
    message = export_refusal(w)
    assert candidate in message and "already has a review conclusion" in message


@pytest.mark.parametrize("lifecycle", ["PLAN_APPROVED", "IMPLEMENTATION_IN_PROGRESS"])
def test_a_rejected_revision_leaves_the_approval_in_effect(use_workspace, lifecycle):
    w = use_workspace
    approve_first_plan(w)
    advance(w, lifecycle)
    approval = state(w, "change-b").effective_approval
    candidate = revise(w)
    assert conclude(w, candidate, "plan-b-2", "reject") == [
        "review_evidence_imported", "plan_rejected"]
    rejected = state(w, "change-b")
    assert rejected.effective_approval == approval
    assert rejected.pending_revision["candidate_id"] == candidate
    assert rejected.pending_revision["status"] == "rejected"
    assert rejected.current_state == lifecycle
    withdraw(w, candidate)
    following = revise(w, "Use PostgreSQL 17")
    assert conclude(w, following, "plan-b-3", "approve") == [
        "review_evidence_imported", "plan_approved"]
    approved = state(w, "change-b")
    assert approved.effective_approval["subject_id"] == following != candidate
    assert approved.pending_revision is None
    assert approved.current_state == lifecycle


def test_a_revision_approved_before_implementation_is_delivered(use_workspace):
    w = use_workspace
    first = approve_first_plan(w)
    candidate = revise(w)
    conclude(w, candidate, "plan-b-2", "approve")
    assert state(w, "change-b").current_state == "PLAN_APPROVED"
    deliver(w, "change-b")                                # the basis now holds the revision
    advance(w, "READY_TO_MERGE")
    w.cli("verify", "change-b")
    w.cli("attest", "write", "change-b")
    git(w.root, "add", ".harness/attestations")
    git(w.root, "commit", "-qm", "attest b")
    w.cli("attest", "verify", "--base", "main", "--head", "HEAD")
    path = w.root / ".harness/attestations/v4/change-b.jsonl"
    approval = parse_v4_line(path.read_bytes())["lifecycle"]["approval"]
    assert approval["subject_id"] == candidate != first
    assert approval["evidence_id"] == "plan-b-2"


def test_plan_approved_without_a_revision_takes_no_new_conclusion(use_workspace):
    w = use_workspace

    def assert_refused(subject: str, concluded_by: str) -> None:
        before = state(w, "change-b")
        assert before.current_state == "PLAN_APPROVED" and before.pending_revision is None
        for decision in ("approve", "reject"):
            for supersedes in (None, concluded_by):
                assert conclude(w, subject, "new", decision, supersedes=supersedes, code=2) == []
        assert conclude(w, subject, concluded_by, "approve") == []    # an exact retry
        assert state(w, "change-b") == before

    first = approve_first_plan(w)
    assert_refused(first, "plan-b")
    candidate = revise(w)
    conclude(w, candidate, "plan-b-2", "approve")
    assert_refused(candidate, "plan-b-2")


def test_import_rules_for_a_revision_in_plan_approved(use_workspace):
    w = use_workspace
    first = approve_first_plan(w)

    def standing() -> tuple[str, str, str | None]:
        now = state(w, "change-b")
        return (now.current_state, now.effective_approval["subject_id"],
                (now.pending_revision or {}).get("status"))

    old = revise(w)
    withdraw(w, old)
    # A withdrawn candidate's conclusion is only filed.
    assert conclude(w, old, "late-1", "approve") == ["review_evidence_imported"]
    assert standing() == ("PLAN_APPROVED", first, "withdrawn")
    other = revise(w, "Use PostgreSQL 17")
    withdraw(w, other)
    current = revise(w, "Use PostgreSQL 18")
    # So is a late conclusion about another subject; the candidate still awaits review.
    assert conclude(w, other, "late-2", "reject") == ["review_evidence_imported"]
    assert standing() == ("PLAN_APPROVED", first, "pending")
    assert export(w, "change-b", "plan")["data"]["subject_id"] == current
    assert conclude(w, current, "first", "reject") == [
        "review_evidence_imported", "plan_rejected"]
    assert conclude(w, current, "second", "approve", code=2) == []
    assert standing() == ("PLAN_APPROVED", first, "rejected")
    assert conclude(w, current, "second", "approve", supersedes="first") == [
        "review_evidence_imported", "plan_approved"]
    assert standing() == ("PLAN_APPROVED", current, None)


def direct_event(w: Workspace, event_type: str, payload: dict) -> Event:
    return Event(
        event_id=new_event_id(), type=event_type, change_id="change-b", timestamp=utc_now_iso(),
        actor=Actor(type="human", identifier="owner"),
        framework=state(w, "change-b").framework, payload=payload)


def direct_milestone(w: Workspace, eid: str) -> Event:
    """The plan milestone `review import` would write for the filed evidence EID."""
    current = state(w, "change-b")
    evidence = next(e for e in current.evidence_references if e["evidence_id"] == eid)
    digest = evidence_digest(evidence)
    payload = {"review_reference_version": REVIEW_REFERENCE_VERSION,
               "evidence_id": eid, "evidence_digest": digest}
    if evidence["decision"] == "approve":
        payload["approval"] = approval_record(subject=current.pending_revision["subject"],
                                              evidence_id=eid, evidence_digest=digest)
        return direct_event(w, "plan_approved", payload)
    return direct_event(w, "plan_rejected", {**payload, "candidate_id": evidence["subject_id"]})


def file_evidence(w: Workspace, subject: str, eid: str, decision: str,
                  supersedes: str | None = None) -> None:
    """Write only the evidence event of a plan conclusion, without its milestone."""
    evidence = {
        "version": "review-evidence/v1", "evidence_id": eid, "kind": "plan",
        "subject_id": subject, "decision": decision, "issuer": "owner",
        "process": {"id": "owner-review", "version": "1"},
        "original_evidence": {"decision": decision, "source": "isolated test fixture"},
        "provenance": {"policy_digest": w.review["process"]["policy_digest"]},
        **({"supersedes": supersedes} if supersedes else {}),
    }
    base = resolve_contract_base(w.root)
    basis = resolve_local_review_basis(w.root, state(w, "change-b"), evidence, expected_base=base)
    changes.emit(w.root, direct_event(w, "review_evidence_imported", {
        "evidence": evidence, "evidence_digest": evidence_digest(evidence),
        "subject_id": subject, "trusted_base": base, "recognition_basis": basis,
        "historical_only": False}))


def assert_only_the_latest_takes_effect(w: Workspace, candidate: str, superseded: str,
                                        latest: str) -> None:
    """File two conclusions on CANDIDATE; the writer takes only the latest one's milestone."""
    file_evidence(w, candidate, "old", superseded)
    file_evidence(w, candidate, "new", latest, supersedes="old")
    before = state(w, "change-b")
    raw = change_log(w.root, "change-b").read_bytes()
    with pytest.raises(EmitPreconditionError, match="superseded"):
        changes.emit(w.root, direct_milestone(w, "old"))
    assert change_log(w.root, "change-b").read_bytes() == raw
    assert state(w, "change-b") == before
    changes.emit(w.root, direct_milestone(w, "new"))
    after = state(w, "change-b")
    if latest == "approve":
        assert after.effective_approval["subject_id"] == candidate
        assert after.effective_approval["evidence_id"] == "new"
        assert after.pending_revision is None
    else:
        assert after.effective_approval == before.effective_approval
        assert after.pending_revision["status"] == "rejected"


@pytest.mark.parametrize("lifecycle", REVISION_STATES)
@pytest.mark.parametrize("superseded,latest", [("approve", "reject"), ("reject", "approve")])
def test_a_superseded_conclusion_on_a_revision_takes_no_effect(use_workspace, lifecycle,
                                                               superseded, latest):
    w = use_workspace
    first = approve_first_plan(w)
    advance(w, lifecycle)
    assert_only_the_latest_takes_effect(w, revise(w), superseded, latest)
    after = state(w, "change-b")
    if latest == "approve":
        assert after.current_state == ("PLAN_APPROVED" if lifecycle == "PLAN_APPROVED"
                                       else "IMPLEMENTATION_IN_PROGRESS")
    else:
        assert after.current_state == lifecycle
        assert after.effective_approval["subject_id"] == first


@pytest.mark.parametrize("superseded,latest,expected", [
    ("approve", "reject", "PLAN_REJECTED"), ("reject", "approve", "PLAN_APPROVED")])
def test_a_superseded_conclusion_on_a_first_plan_takes_no_effect(use_workspace, superseded,
                                                                 latest, expected):
    w = use_workspace
    deliver(w, "change-b", "[src/db/a.py]")
    plan_ready(w, "change-b", "[src/db/a.py]")
    submitted = state(w, "change-b")
    assert submitted.current_state == "AWAITING_PLAN_REVIEW"
    assert_only_the_latest_takes_effect(
        w, submitted.pending_revision["subject"]["subject_id"], superseded, latest)
    assert state(w, "change-b").current_state == expected


@pytest.mark.parametrize("lifecycle", REVISION_STATES)
@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_a_withdrawn_revision_takes_no_direct_conclusion(use_workspace, lifecycle, decision):
    """The writer itself refuses the milestone, not only `review import`."""
    w = use_workspace
    first = approve_first_plan(w)
    advance(w, lifecycle)
    candidate = revise(w)
    withdraw(w, candidate)
    assert conclude(w, candidate, "late", decision) == ["review_evidence_imported"]
    before = state(w, "change-b")
    evidence = before.evidence_references[-1]
    assert (evidence["evidence_id"], evidence["subject_id"]) == ("late", candidate)
    event = direct_milestone(w, "late")
    raw = change_log(w.root, "change-b").read_bytes()
    with pytest.raises(EmitPreconditionError, match="withdrawn"):
        changes.emit(w.root, event)
    assert change_log(w.root, "change-b").read_bytes() == raw
    after = state(w, "change-b")
    assert after == before
    assert after.current_state == lifecycle
    assert after.pending_revision["status"] == "withdrawn"
    assert after.effective_approval == before.effective_approval
    assert after.effective_approval["subject_id"] == first


def test_export_refusal_names_why_no_plan_awaits_review(use_workspace):
    w = use_workspace
    assert "no plan subject is submitted" in export_refusal(w)
    deliver(w, "change-b", "[src/db/a.py]")
    plan_ready(w, "change-b", "[src/db/a.py]")
    first = state(w, "change-b").pending_revision["subject"]["subject_id"]
    reject_plan(w, "change-b", first, "plan-b-1")
    assert "already has a review conclusion" in export_refusal(w)
    plan_ready(w, "change-b", "[src/db/a.py]")                        # the same content again
    assert state(w, "change-b").pending_revision["subject"]["subject_id"] == first
    assert "already has a review conclusion" in export_refusal(w)
    w.cli("plan", "redeclare", "change-b")
    assert "no plan subject is submitted" in export_refusal(w)
    w.cli("change", "abandon", "change-b", "--reason", "dropped")
    assert "finished (ABANDONED)" in export_refusal(w)


def test_a_withdrawn_or_abandoned_revision_is_not_exported(use_workspace):
    w = use_workspace
    approve_first_plan(w)
    advance(w, "IMPLEMENTATION_IN_PROGRESS")
    candidate = revise(w)
    withdraw(w, candidate)
    message = export_refusal(w)
    assert candidate in message and "was withdrawn" in message
    revise(w, "Use PostgreSQL 17")
    export(w, "change-b", "plan")
    w.cli("change", "abandon", "change-b", "--reason", "dropped")
    assert "finished (ABANDONED)" in export_refusal(w)


def test_import_paths_for_plan_conclusions(use_workspace):
    """What `review import` accepts and writes for a plan, next to what the export says."""
    w = use_workspace
    approve_first_plan(w)
    advance(w, "IMPLEMENTATION_IN_PROGRESS")
    old = revise(w)
    withdraw(w, old)
    # A withdrawn candidate's conclusion is kept for audit and takes no effect.
    assert conclude(w, old, "late-1", "approve") == ["review_evidence_imported"]
    other = revise(w, "Use PostgreSQL 17")
    withdraw(w, other)
    current = revise(w, "Use PostgreSQL 18")
    # So is a late conclusion about another subject; the candidate still awaits review.
    assert conclude(w, other, "late-2", "reject") == ["review_evidence_imported"]
    assert export(w, "change-b", "plan")["data"]["subject_id"] == current
    assert conclude(w, current, "first", "reject") == [
        "review_evidence_imported", "plan_rejected"]
    assert "already has a review conclusion" in export_refusal(w)
    assert conclude(w, current, "second", "approve", code=2) == []
    assert conclude(w, current, "first", "reject") == []              # an exact retry
    assert conclude(w, current, "second", "approve", supersedes="first") == [
        "review_evidence_imported", "plan_approved"]
    assert "already has a review conclusion" in export_refusal(w)
    w.cli("change", "abandon", "change-b", "--reason", "dropped")
    assert conclude(w, current, "second", "approve", supersedes="first") == []
    assert conclude(w, current, "third", "reject", supersedes="second", code=2) == []


def test_export_and_import_share_one_judgement(use_workspace, monkeypatch):
    """Changing the judgement's answer changes what both commands do."""
    from dataclasses import replace

    from keepsail.core import approval

    w = use_workspace
    approve_first_plan(w)
    advance(w, "IMPLEMENTATION_IN_PROGRESS")
    candidate = revise(w)
    export(w, "change-b", "plan")
    real = approval.plan_review_standing
    for module in ("keepsail.core.knowledge", "keepsail.cli.review",
                   "keepsail.core.emit_validation"):
        monkeypatch.setattr(f"{module}.plan_review_standing",
                            lambda s: replace(real(s), withdrawn=True))
    assert "was withdrawn" in export_refusal(w)
    assert conclude(w, candidate, "plan-b-2", "approve") == ["review_evidence_imported"]


def follow(w: Workspace, message: str) -> list[str]:
    """Run the commands a refusal prints, filling in only its <...> placeholders."""
    w.counter += 1
    values = {"<new-id>": f"followed-{w.counter}", "<why>": "stale", "<plan-file>": "plan.md",
              "<ID=TEXT>": "'db=Use PostgreSQL 16'", "<scope>": "'[src/db/a.py]'"}
    commands = re.findall(r"`keepsail ([^`]+)`", message)
    assert commands, message
    for command in commands:
        for placeholder, value in values.items():
            command = command.replace(placeholder, value)
        assert "<" not in command, command
        w.cli(*shlex.split(command))
    return [" ".join(command.split()[:2]) for command in commands]


def assert_exports_the_current_plan(w: Workspace) -> str:
    """The export names the candidate and the basis the candidate was made under."""
    exported = export(w, "change-b", "plan")["data"]
    subject = state(w, "change-b").pending_revision["subject"]
    assert exported["subject_id"] == subject["subject_id"]
    assert exported["basis_digest"] == subject["knowledge_basis"]["digest"]
    return exported["subject_id"]


def test_a_stale_first_plan_names_steps_that_work(use_workspace):
    w = use_workspace
    deliver(w, "change-b", "[src/db/a.py]")
    plan_ready(w, "change-b", "[src/db/a.py]")
    stale = state(w, "change-b").pending_revision["subject"]["subject_id"]
    revise_db_layer(w)
    message = export_refusal(w)
    assert "db-layer" in message
    assert follow(w, message) == ["plan redeclare", "knowledge deliver", "plan ready"]
    assert assert_exports_the_current_plan(w) != stale


@pytest.mark.parametrize("delivered_meanwhile", [False, True])
def test_a_stale_revision_names_steps_that_work(use_workspace, delivered_meanwhile):
    """Also after a new delivery, which the revision was not made under."""
    w = use_workspace
    approve_first_plan(w)
    advance(w, "IMPLEMENTATION_IN_PROGRESS")
    stale = revise(w)
    revise_db_layer(w)
    if delivered_meanwhile:
        deliver(w, "change-b")
    message = export_refusal(w)
    assert ("was not made under the current delivery" in message) == delivered_meanwhile
    assert follow(w, message) == ["plan withdraw", "knowledge deliver", "plan redeclare"]
    assert assert_exports_the_current_plan(w) != stale


def test_a_revision_missing_only_its_delivery_asks_only_for_it(use_workspace):
    w = use_workspace
    deliver(w, "change-b", "[src/db/a.py]")
    plan_ready(w, "change-b", "[src/db/a.py]")
    review(w, "change-b", "plan",
           state(w, "change-b").pending_revision["subject"]["subject_id"], "plan-b")
    candidate = revise(w)                                # the approval changed the basis
    assert follow(w, export_refusal(w)) == ["knowledge deliver"]
    assert assert_exports_the_current_plan(w) == candidate


def revise_db_layer(w: Workspace) -> None:
    on_main(w, "revise db-layer", lambda: write_record(
        w.root, version(knowledge_id="db-layer", body="Only src/db/sql talks to SQL",
                        selector={"paths": ["src/db"]}), change=None))


def test_export_refuses_when_the_delivery_went_stale_during_review(use_workspace):
    w = use_workspace
    deliver(w, "change-b", "[src/db/a.py]")
    plan_ready(w, "change-b", "[src/db/a.py]")
    on_main(w, "revise db-layer", lambda: write_record(
        w.root, version(knowledge_id="db-layer", body="Only src/db/sql talks to SQL",
                        selector={"paths": ["src/db"]}), change=None))
    out = export(w, "change-b", "plan", code=2)
    assert "db-layer" in out["errors"][0]["message"]


# --- reconcile -------------------------------------------------------------------------

def build_anchored_workspace(root: Path) -> Workspace:
    w = Workspace(root, verification_config=CONFIG)

    def records() -> None:
        write_record(w.root, version(knowledge_id="d-store", body=TIER2_BODY), change=None)
        (w.root / "src").mkdir(exist_ok=True)
        (w.root / "src/store.py").write_text("# @knowledge:d-store\nx = 1\n", encoding="utf-8")
        git(w.root, "add", "src/store.py")

    on_main(w, "anchored tier-2 record", records)
    return w


@pytest.fixture
def anchored_workspace(from_template) -> Workspace:
    """A ratified tier-2 record in the trusted base, anchored in src/store.py."""
    return from_template("knowledge-anchored", build_anchored_workspace)


def implement_a(w: Workspace, path: str, text: str) -> None:
    (w.root / path).parent.mkdir(parents=True, exist_ok=True)
    (w.root / path).write_text(text, encoding="utf-8")
    git(w.root, "add", path)
    git(w.root, "commit", "-qm", f"edit {path}")
    approval = state(w, "change-a").effective_approval["approval_id"]
    subject = make_code_subject(w.root, change_id="change-a", approval_id=approval, base="main",
                                knowledge_inputs=changes.knowledge_inputs(w.root, "change-a"))
    assessment = {"assessment": {"approval_id": approval, "affected_commitments": ["db"],
                                 "conclusion": "within_approval", "reasons": ["Edit"],
                                 "references": [path]},
                  "coverage": [{"path": row["path"]} for row in subject["manifest"]]}
    w.cli("implementation", "record", "change-a", "--assessment", str(w.write(assessment)))


def attest(w: Workspace) -> None:
    w.cli("knowledge", "close-out", "change-a", "--none", "no product knowledge to keep")
    w.cli("done", "change-a")
    code = state(w, "change-a").current_code_subject["subject_id"]
    review(w, "change-a", "code", code, "code-a")
    w.cli("verify", "change-a")
    w.cli("attest", "write", "change-a")
    git(w.root, "add", ".harness/attestations")
    git(w.root, "commit", "-qm", "attest")


def test_untouched_anchors_need_no_reconcile(anchored_workspace):
    w = anchored_workspace
    implement_a(w, "src/db/choice.txt", "postgresql")
    w.deliver()
    attest(w)
    result = verdict(w)
    assert result.ok, result.blockers


def test_changed_anchored_code_needs_a_current_reconcile_statement(anchored_workspace):
    w = anchored_workspace
    implement_a(w, "src/store.py", "# @knowledge:d-store\nx = 2\n")
    w.deliver()
    out = w.cli("knowledge", "check", "--change", "change-a", code=2)
    assert "d-store has no reconcile statement" in out["data"]["obligation_error"]
    w.cli("done", "change-a", code=2)
    w.cli("knowledge", "reconcile", "change-a", "d-store", "--reason", "still one file each")
    w.cli("knowledge", "check", "--change", "change-a")
    # Editing the anchored code again makes the statement stale.
    implement_a(w, "src/store.py", "# @knowledge:d-store\nx = 3\n")
    out = w.cli("knowledge", "check", "--change", "change-a", code=2)
    assert "older than its current text or anchored code" in out["data"]["obligation_error"]
    w.cli("knowledge", "reconcile", "change-a", "d-store", "--reason", "x = 3 changes nothing")
    attest(w)
    result = verdict(w)
    assert result.ok, result.blockers


def test_the_gate_requires_the_statement_itself(anchored_workspace, monkeypatch):
    from keepsail.core import knowledge

    w = anchored_workspace
    implement_a(w, "src/store.py", "# @knowledge:d-store\nx = 2\n")
    w.deliver()
    # Bypass only the local sensor, so an attestation without the statement reaches the gate.
    monkeypatch.setattr(knowledge, "reconcile_blockers", lambda *a, **k: [])
    attest(w)
    result = verdict(w)
    assert not result.ok
    assert any("d-store has no reconcile statement" in b for b in result.blockers)


def test_commit_problems_read_only_commits(anchored_workspace):
    from keepsail.core.knowledge_records import records_at_commit
    from keepsail.core.reconcile import commit_problems

    w = anchored_workspace
    implement_a(w, "src/store.py", "# @knowledge:d-store\nx = 2\n")
    w.deliver()
    w.cli("knowledge", "reconcile", "change-a", "d-store", "--reason", "still one file each")
    notes = [r for r in json.loads(json.dumps(
        changes.knowledge_inputs(w.root, "change-a")
        .ledger["reconciles"]))]
    head = git(w.root, "rev-parse", "HEAD")
    records = records_at_commit(w.root, head).records.values()
    assert commit_problems(w.root, base="main", head=head, head_records=records,
                           notes=notes) == []
    # The working tree is not read: an uncommitted edit changes nothing here ...
    (w.root / "src/store.py").write_text("# @knowledge:d-store\nx = 9\n", encoding="utf-8")
    assert commit_problems(w.root, base="main", head=head, head_records=records,
                           notes=notes) == []
    # ... a committed one makes the statement stale.
    git(w.root, "commit", "-qam", "late edit")
    head = git(w.root, "rev-parse", "HEAD")
    problems = commit_problems(w.root, base="main", head=head, head_records=records,
                               notes=notes)
    assert [(p.record_id, p.reason) for p in problems] == [("d-store", "stale")]


def test_removing_an_anchor_needs_a_statement(anchored_workspace):
    w = anchored_workspace
    implement_a(w, "src/store.py", "x = 1\n")
    w.deliver()
    out = w.cli("knowledge", "check", "--change", "change-a", code=2)
    assert "d-store has no reconcile statement" in out["data"]["obligation_error"]
    # The statement for a removed last anchor is satisfiable, locally and at the gate.
    w.cli("knowledge", "reconcile", "change-a", "d-store", "--reason", "anchor moved out")
    w.cli("knowledge", "check", "--change", "change-a")
    attest(w)
    result = verdict(w)
    assert result.ok, result.blockers


def test_a_new_anchor_counts_locally_once_added_as_it_will_at_the_gate(anchored_workspace):
    from keepsail.core.knowledge_records import records_at_commit
    from keepsail.core.reconcile import commit_problems

    w = anchored_workspace
    implement_a(w, "src/db/choice.txt", "postgresql")
    (w.root / "src/extra.py").write_text("# @knowledge:d-store\ny = 1\n", encoding="utf-8")
    w.deliver()
    # Untracked: not part of the Change yet, neither changed nor an anchor.
    w.cli("knowledge", "check", "--change", "change-a")
    git(w.root, "add", "src/extra.py")
    out = w.cli("knowledge", "check", "--change", "change-a", code=2)
    assert "d-store has no reconcile statement" in out["data"]["obligation_error"]
    w.cli("knowledge", "reconcile", "change-a", "d-store", "--reason", "a second home")
    notes = list(changes.knowledge_inputs(w.root, "change-a").ledger["reconciles"])
    assert set(notes[-1]["anchors"]) == {"src/store.py", "src/extra.py"}
    git(w.root, "commit", "-qm", "add extra")
    head = git(w.root, "rev-parse", "HEAD")
    records = records_at_commit(w.root, head).records.values()
    assert commit_problems(w.root, base="main", head=head, head_records=records,
                           notes=notes) == []


def test_a_non_ascii_path_counts_locally_as_at_the_gate(anchored_workspace):
    from keepsail.core.knowledge_records import records_at_commit
    from keepsail.core.reconcile import commit_problems

    w = anchored_workspace
    implement_a(w, "src/db/choice.txt", "postgresql")
    w.deliver()
    name = "src/数据.py"
    (w.root / name).write_text("# @knowledge:d-store\ny = 1\n", encoding="utf-8")
    git(w.root, "add", name)
    out = w.cli("knowledge", "check", "--change", "change-a", code=2)
    assert "d-store has no reconcile statement" in out["data"]["obligation_error"]
    w.cli("knowledge", "reconcile", "change-a", "d-store", "--reason", "a second home")
    notes = list(changes.knowledge_inputs(w.root, "change-a").ledger["reconciles"])
    assert set(notes[-1]["anchors"]) == {"src/store.py", name}
    git(w.root, "commit", "-qm", "add non-ascii")
    head = git(w.root, "rev-parse", "HEAD")
    records = records_at_commit(w.root, head).records.values()
    assert commit_problems(w.root, base="main", head=head, head_records=records,
                           notes=notes) == []


def test_a_non_utf8_file_carries_no_anchor_on_either_side(anchored_workspace):
    from keepsail.core.knowledge_records import records_at_commit
    from keepsail.core.reconcile import commit_problems

    w = anchored_workspace
    implement_a(w, "src/db/choice.txt", "postgresql")
    w.deliver()
    (w.root / "src/latin.py").write_bytes("# @knowledge:d-store caf\xe9\n".encode("latin-1"))
    git(w.root, "add", "src/latin.py")
    w.cli("knowledge", "check", "--change", "change-a")
    git(w.root, "commit", "-qm", "add latin-1")
    head = git(w.root, "rev-parse", "HEAD")
    records = records_at_commit(w.root, head).records.values()
    assert commit_problems(w.root, base="main", head=head, head_records=records,
                           notes=[]) == []


def test_an_anchor_in_a_file_with_a_nul_byte_counts_everywhere(anchored_workspace):
    """knowledge check recognizes it, so the reconcile obligation does too, locally and
    at the gate (git grep -a, not -I)."""
    from keepsail.core.knowledge_records import records_at_commit
    from keepsail.core.reconcile import commit_problems

    w = anchored_workspace
    implement_a(w, "src/db/choice.txt", "postgresql")
    w.deliver()
    (w.root / "src/zero_byte.py").write_bytes(b"# @knowledge:d-store\n\0\n")
    git(w.root, "add", "src/zero_byte.py")
    out = w.cli("knowledge", "check", "--change", "change-a", code=2)
    assert "d-store has no reconcile statement" in out["data"]["obligation_error"]
    git(w.root, "commit", "-qm", "add nul")
    head = git(w.root, "rev-parse", "HEAD")
    records = records_at_commit(w.root, head).records.values()
    missing = commit_problems(w.root, base="main", head=head, head_records=records, notes=[])
    assert [(p.record_id, p.reason) for p in missing] == [("d-store", "missing")]
    w.cli("knowledge", "reconcile", "change-a", "d-store", "--reason", "binary-ish home")
    notes = list(changes.knowledge_inputs(w.root, "change-a").ledger["reconciles"])
    assert "src/zero_byte.py" in notes[-1]["anchors"]
    assert commit_problems(w.root, base="main", head=head, head_records=records,
                           notes=notes) == []


def test_commit_scope_takes_the_records_dir_from_the_commit(anchored_workspace):
    from keepsail.core.reconcile import source_scope_at

    w = anchored_workspace
    (w.root / ".harness/knowledge.yaml").write_text(
        "version: knowledge-config/v1\nrecords_dir: elsewhere\n", encoding="utf-8")
    _, exclude = source_scope_at(w.root, "HEAD")
    assert "docs/knowledge/**" in exclude and "elsewhere/**" not in exclude



# --- session start ----------------------------------------------------------------------

def resume(w: Workspace, *args: str) -> str:
    from keepsail.cli import main

    result = w.runner.invoke(main, ["--workspace", str(w.root), "change", "resume", *args])
    assert result.exit_code == 0, result.output
    return result.output


def test_resume_renders_the_applicable_records_readably(use_workspace):
    w = use_workspace
    deliver(w, "change-b", "[src/db/a.py]")
    plan_ready(w, "change-b", "[src/db/a.py]")
    out = resume(w, "change-b")
    assert "## Knowledge that applies to change-b" in out
    assert "### database-choice (constraint)" in out and "持久化统一 PostgreSQL" in out
    assert "### db-layer (constraint)" in out
    assert '"basis_digest"' not in out          # no raw JSON dump


def test_session_start_without_an_active_change_lists_global_records(use_workspace,
                                                                       monkeypatch):
    from keepsail.cli import change

    w = use_workspace
    monkeypatch.setattr(change.changes, "governing_change", lambda root: None)
    out = resume(w)
    assert "## Global knowledge (no active Change)" in out
    assert "### database-choice (constraint)" in out
    assert "db-layer" not in out                  # path-scoped records need a Change


def test_session_start_without_a_policy_prints_nothing(use_workspace, monkeypatch):
    from keepsail.cli import change

    w = use_workspace
    (w.root / ".harness/knowledge-recognition.yaml").unlink()
    monkeypatch.setattr(change.changes, "governing_change", lambda root: None)
    assert resume(w).strip() == ""
