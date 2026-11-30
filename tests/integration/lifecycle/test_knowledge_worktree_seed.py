"""A fresh worktree's event ledger is seeded from the trusted base (#162).

The ledger is gitignored and per checkout. A worktree starts without the
knowledge facts that the trusted base's committed checkpoints retain; these
tests use real Git worktrees and the public CLI.
"""

from __future__ import annotations

import json
import sys
from copy import deepcopy
from pathlib import Path

import pytest

from keepsail.core.approval import make_code_subject
from keepsail.core.emit_validation import EmitPreconditionError
from keepsail.core.events import Actor, Event
from keepsail.core.knowledge import KnowledgeError, load_policy, read_inputs
from keepsail.core.knowledge_checkpoint import seed_payload
from keepsail.core.reducer import derive_state
from keepsail.core.writer import EventWriter
from keepsail.engineering.attestation import (
    parse_name_status,
    verify_attestations,
    write_attestation,
)
from tests.integration.lifecycle.test_knowledge_delivery import review
from tests.unit.core.test_knowledge import Workspace, git, version

CHECKS = {
    "layers": {"baseline": {"enabled": False}, "framework_adapter": {"enabled": False},
               "user_checks": {"enabled": True}},
    "defaults": {"timeout_seconds": 30, "must_pass": True, "capture": "none",
                 "workdir": ".", "env": {}},
    "execution": {"mode": "sequential", "max_parallelism": 1, "fail_fast": False},
    "checks": [{"id": "ok", "command": [sys.executable, "-c", "pass"]}],
    "adapter_provided": [],
}


def attest_on_main(w: Workspace, slug: str, body: str) -> None:
    """Recognize and deliver one constraint, then commit the change's v2 attestation to main."""
    proposed = version(body=body, selector={"change_ids": [slug]})
    proposed["knowledge_id"] = "fixture-" + slug
    operation = w.operation(change_id=slug, version=proposed)
    digest = w.submit("propose", operation)["version_digest"]
    w.submit("import", w.operation(change_id=slug, evidence=w.evidence(
        "recognition", digest, "recognize")))
    w.cli("knowledge", "deliver", slug, "--operation-id", "delivery-" + slug,
          "--expected-revision", w.revision())
    out = write_attestation(w.root / ".harness/events.jsonl", w.root / ".harness/attestations",
                            slug)
    git(w.root, "add", str(out.relative_to(w.root)))
    git(w.root, "commit", "-qm", "attest " + slug)
    git(w.root, "branch", "-f", "main", "HEAD")


@pytest.fixture
def trusted(tmp_path: Path) -> Workspace:
    (tmp_path / "main").mkdir()
    w = Workspace(tmp_path / "main", verification_config=CHECKS)
    attest_on_main(w, "change-a", "Fixture constraint for change-a")
    return w


def worktree(w: Workspace, name: str) -> Workspace:
    root = w.root.parent / name
    git(w.root, "worktree", "add", "-q", "-b", name, str(root), "main")
    fresh = deepcopy(w)
    fresh.root = root
    assert not (root / ".harness/events.jsonl").exists()
    return fresh


def seed(w: Workspace, slug: str, operation: str) -> dict:
    return w.cli("knowledge", "seed", slug, "--operation-id", operation,
                 "--expected-revision", w.revision())["data"]


def deliver(w: Workspace, slug: str, operation: str) -> dict:
    return w.cli("knowledge", "deliver", slug, "--operation-id", operation,
                 "--expected-revision", w.revision())["data"]


def start(w: Workspace, slug: str) -> None:
    w.cli("change", "start", slug, "--framework", "plain")


def plan(w: Workspace, slug: str) -> None:
    w.cli("plan", "ready", slug, "--plan", "plan.md", "--scope", "[plan.md, work.txt]",
          "--commitment", "db=Use PostgreSQL")
    pending = derive_state(w.root / ".harness/events.jsonl")[slug].pending_revision
    review(w, slug, "plan", pending["subject"]["subject_id"], "plan-" + slug)


def implement(w: Workspace, slug: str, text: str) -> None:
    (w.root / "work.txt").write_text(text, encoding="utf-8")
    git(w.root, "add", "work.txt")
    git(w.root, "commit", "-qm", "implement " + slug)
    approval = derive_state(w.root / ".harness/events.jsonl")[slug].effective_approval[
        "approval_id"]
    subject = make_code_subject(w.root, change_id=slug, approval_id=approval, base="main")
    assessment = {
        "assessment": {"approval_id": approval, "affected_commitments": ["db"],
                       "conclusion": "within_approval", "reasons": ["Fixture work."],
                       "references": ["work.txt"]},
        "coverage": [{"path": row["path"]} for row in subject["manifest"]],
    }
    w.cli("implementation", "record", slug, "--assessment", str(w.write(assessment)))


def finish(w: Workspace, slug: str, round_id: str) -> None:
    """done -> recognized code review -> READY_TO_MERGE."""
    w.cli("done", slug)
    state = derive_state(w.root / ".harness/events.jsonl")[slug]
    assert state.current_state == "AWAITING_CODE_REVIEW"
    review(w, slug, "code", state.current_code_subject["subject_id"], round_id)
    assert derive_state(w.root / ".harness/events.jsonl")[slug].current_state == "READY_TO_MERGE"


def attest_and_verify(w: Workspace, slug: str) -> dict:
    exported = w.cli("attest", "write", slug)["data"]["attestation_path"]
    git(w.root, "add", exported)
    git(w.root, "commit", "-qm", "attest " + slug)
    # The merge-gate verifier reads committed Git evidence only.
    (w.root / ".harness/events.jsonl").unlink()
    (w.root / ".harness/state.yaml").unlink(missing_ok=True)
    diff = parse_name_status(git(w.root, "diff", "--name-status", "main...HEAD"))
    verdict = verify_attestations(w.root, diff, base="main", head="HEAD")
    assert verdict.ok, verdict.blockers
    return json.loads((w.root / exported).read_text(encoding="utf-8"))


def change_b_ids(w: Workspace) -> set[str]:
    return {json.loads(line)["event_id"]
            for line in (w.root / ".harness/events.jsonl").read_text(encoding="utf-8").splitlines()
            if json.loads(line)["change_id"] == "change-b"}


def test_seeded_fresh_worktree_change_attests_and_verifies(trusted):
    wt = worktree(trusted, "wt")
    start(wt, "change-b")
    result = seed(wt, "change-b", "seed-1")
    assert result["seeded"] == 4 and result["baseline"]["commit"] == git(
        trusted.root, "rev-parse", "main").strip()
    plan(wt, "change-b")
    delivery = deliver(wt, "change-b", "delivery-b")
    assert [e["match"] for e in delivery["evaluated"]] == ["non_matching"]
    wt.cli("implementation", "start", "change-b")
    implement(wt, "change-b", "change-b work\n")
    deliver(wt, "change-b", "delivery-b-2")
    finish(wt, "change-b", "code-b")
    native = change_b_ids(wt)
    retained = attest_and_verify(wt, "change-b")
    delta = retained["knowledge_checkpoint"]["delta"]
    assert delta and {f["source_event_id"] for f in delta} <= native
    assert all(f["change_id"] == "change-b" for f in delta)


def test_change_delivered_before_seeding_redelivers_then_attests(trusted):
    """The PR #163 shape: delivered and reviewed on an empty worktree ledger."""
    wt = worktree(trusted, "wt")
    start(wt, "change-b")
    plan(wt, "change-b")
    empty = deliver(wt, "change-b", "delivery-b")
    assert empty["evaluated"] == []
    wt.cli("implementation", "start", "change-b")
    implement(wt, "change-b", "change-b work\n")
    deliver(wt, "change-b", "delivery-b-2")
    finish(wt, "change-b", "code-b")
    failed = wt.cli("attest", "write", "change-b", code=1)
    assert failed == {} or "knowledge seed" in json.dumps(failed)
    with pytest.raises(KnowledgeError, match="knowledge seed change-b"):
        write_attestation(wt.root / ".harness/events.jsonl", wt.root / ".harness/attestations",
                          "change-b")
    assert seed(wt, "change-b", "seed-1")["seeded"] == 4
    # The old delivery and code subject used the empty view; neither is current.
    wt.cli("knowledge", "check", "change-b", code=2)
    wt.cli("implementation", "reopen", "change-b", "--reason", "seeded trusted knowledge")
    deliver(wt, "change-b", "delivery-b-3")
    wt.cli("knowledge", "check", "change-b")
    finish(wt, "change-b", "code-b-2")
    attest_and_verify(wt, "change-b")


def test_unseeded_worktree_and_copied_events_still_fail(trusted):
    wt = worktree(trusted, "wt")
    start(wt, "change-b")
    plan(wt, "change-b")
    deliver(wt, "change-b", "delivery-b")
    with pytest.raises(KnowledgeError, match="omits or changes trusted baseline facts"):
        write_attestation(wt.root / ".harness/events.jsonl", wt.root / ".harness/attestations",
                          "change-b")
    copied = worktree(trusted, "copied")
    start(copied, "change-c")
    log = copied.root / ".harness/events.jsonl"
    knowledge = [line for line in (trusted.root / ".harness/events.jsonl").read_text(
        encoding="utf-8").splitlines(keepends=True)
        if json.loads(line)["type"].startswith("knowledge_")
        and json.loads(line)["type"] != "knowledge_checkpointed"]
    assert knowledge
    log.write_text(log.read_text(encoding="utf-8") + "".join(knowledge),
                   encoding="utf-8", newline="")
    with pytest.raises(KnowledgeError, match="not bound to its log prefix"):
        read_inputs(copied.root)


def test_complete_ledger_seeds_nothing(trusted):
    log = trusted.root / ".harness/events.jsonl"
    before = log.read_bytes()
    assert seed(trusted, "change-a", "seed-main")["seeded"] == 0
    assert log.read_bytes() == before


def test_reseed_after_the_base_advances_adds_only_new_facts(trusted):
    wt = worktree(trusted, "wt")
    start(wt, "change-b")
    assert seed(wt, "change-b", "seed-1")["seeded"] == 4
    trusted.cli("change", "start", "change-c", "--framework", "plain")
    trusted.cli("plan", "ready", "change-c", "--plan", "plan.md", "--scope", "[plan.md]",
                "--commitment", "db=Use PostgreSQL")
    pending = derive_state(trusted.root / ".harness/events.jsonl")["change-c"].pending_revision
    review(trusted, "change-c", "plan", pending["subject"]["subject_id"], "plan-change-c")
    trusted.cli("knowledge", "deliver", "change-c", "--operation-id", "initial-change-c",
                "--expected-revision", trusted.revision())
    trusted.cli("implementation", "start", "change-c")
    attest_on_main(trusted, "change-c", "Fixture constraint for change-c")
    revision = wt.revision()
    added = wt.cli("knowledge", "seed", "change-b", "--operation-id", "seed-2",
                   "--expected-revision", revision)["data"]
    assert added["seeded"] == 4  # change-c's initial delivery, proposal, recognition, delivery
    # The same operation ID and revision replay the recorded result without a new event.
    log = wt.root / ".harness/events.jsonl"
    before = log.read_bytes()
    replay = wt.cli("knowledge", "seed", "change-b", "--operation-id", "seed-2",
                    "--expected-revision", revision)["data"]
    assert replay["idempotent_replay"] is True and replay["seeded"] == 4
    assert replay["baseline"] == added["baseline"] and log.read_bytes() == before
    nothing = seed(wt, "change-b", "seed-3")
    assert nothing["seeded"] == 0 and set(nothing["baseline"]) == {"commit", "checkpoints"}
    # Reusing the ID for another revision is a conflict.
    wt.cli("knowledge", "seed", "change-b", "--operation-id", "seed-2",
           "--expected-revision", "unused", code=5)


def test_terminal_governing_change_cannot_seed(trusted):
    wt = worktree(trusted, "wt")
    start(wt, "change-z")
    wt.cli("change", "abandon", "change-z")
    log = wt.root / ".harness/events.jsonl"
    before = log.read_bytes()
    refused = wt.cli("knowledge", "seed", "change-z", "--operation-id", "seed-z",
                     "--expected-revision", wt.revision(), code=2)
    assert "active governing Change" in json.dumps(refused)
    assert log.read_bytes() == before


def test_main_checkout_seeds_facts_merged_from_a_worktree(trusted):
    wt = worktree(trusted, "wt")
    start(wt, "change-b")
    seed(wt, "change-b", "seed-1")
    plan(wt, "change-b")
    deliver(wt, "change-b", "delivery-b")
    wt.cli("implementation", "start", "change-b")
    implement(wt, "change-b", "change-b work\n")
    deliver(wt, "change-b", "delivery-b-2")
    finish(wt, "change-b", "code-b")
    retained = attest_and_verify(wt, "change-b")
    git(trusted.root, "branch", "-f", "main", "wt")  # the worktree's delivery merges
    with pytest.raises(KnowledgeError, match="knowledge seed change-a"):
        write_attestation(trusted.root / ".harness/events.jsonl",
                          trusted.root / ".harness/attestations", "change-a")
    added = seed(trusted, "change-a", "seed-main")
    assert added["seeded"] == len(retained["knowledge_checkpoint"]["delta"])
    write_attestation(trusted.root / ".harness/events.jsonl",
                      trusted.root / ".harness/attestations", "change-a")


def rewrap_as_v3(w: Workspace, slug: str) -> None:
    """Replace a committed v2 attestation by a v3 envelope around the same snapshot."""
    from keepsail.core.approval import digest_record
    from keepsail.core.attestation_v3 import make_v3

    v2 = w.root / ".harness/attestations/v2" / (slug + ".jsonl")
    snapshot = json.loads(v2.read_text(encoding="utf-8"))
    digest = digest_record({"fixture": slug})
    record = make_v3(change_id=slug, trusted_base=git(w.root, "rev-parse", "HEAD~1").strip(),
                     policy_digest=digest,
                     recognition_basis={"plan": {"mode": "current", "policy_digest": digest},
                                        "code": None},
                     authorization=None, snapshot=snapshot)
    v3 = w.root / ".harness/attestations/v3" / (slug + ".jsonl")
    v3.parent.mkdir(parents=True, exist_ok=True)
    v3.write_text(json.dumps(record) + "\n", encoding="utf-8", newline="")
    git(w.root, "rm", "-q", str(v2.relative_to(w.root)))
    git(w.root, "add", str(v3.relative_to(w.root)))
    git(w.root, "commit", "-qm", "retain " + slug + " as v3")
    git(w.root, "branch", "-f", "main", "HEAD")


def test_v3_snapshot_checkpoints_are_part_of_the_trusted_closure(trusted):
    rewrap_as_v3(trusted, "change-a")
    wt = worktree(trusted, "wt")
    start(wt, "change-b")
    assert seed(wt, "change-b", "seed-1")["seeded"] == 4
    plan(wt, "change-b")
    deliver(wt, "change-b", "delivery-b")
    wt.cli("implementation", "start", "change-b")
    implement(wt, "change-b", "change-b work\n")
    deliver(wt, "change-b", "delivery-b-2")
    finish(wt, "change-b", "code-b")
    native = change_b_ids(wt)
    retained = attest_and_verify(wt, "change-b")
    checkpoint = retained["knowledge_checkpoint"]
    assert [r["path"] for r in checkpoint["baseline"]["checkpoints"]] == [
        ".harness/attestations/v3/change-a.jsonl"]
    assert {f["source_event_id"] for f in checkpoint["delta"]} <= native
    # A changed v3 snapshot is refused by the closure reader.
    v3 = trusted.root / ".harness/attestations/v3/change-a.jsonl"
    record = json.loads(v3.read_text(encoding="utf-8"))
    record["snapshot"]["expected_state"] = "ARCHIVED"
    v3.write_text(json.dumps(record) + "\n", encoding="utf-8", newline="")
    git(trusted.root, "commit", "-qam", "change v3 snapshot")
    base = git(trusted.root, "rev-parse", "HEAD").strip()
    from keepsail.core.approval import ApprovalError
    fresh = worktree(trusted, "fresh")
    start(fresh, "change-c")
    with pytest.raises(ApprovalError, match="digest"):
        seed_payload(fresh.root, "change-c", read_inputs(fresh.root), base,
                     operation_id="seed-c", expected_revision=fresh.revision())


def test_seed_rejects_changed_history_tampering_and_a_forged_payload(trusted):
    # A live fact that differs from the trusted copy is refused.
    inputs = read_inputs(trusted.root)
    inputs.ledger["events"][0]["payload"]["request"]["operation_id"] += "-changed"
    base = git(trusted.root, "rev-parse", "main").strip()
    with pytest.raises(KnowledgeError, match="changes trusted baseline facts"):
        seed_payload(trusted.root, "change-a", inputs, base, operation_id="seed-x",
                     expected_revision=inputs.revision)

    wt = worktree(trusted, "wt")
    start(wt, "change-b")
    log = wt.root / ".harness/events.jsonl"
    prefix = log.read_bytes()
    revision = wt.revision()
    good, _ = seed_payload(wt.root, "change-b", read_inputs(wt.root), base,
                           operation_id="seed-1", expected_revision=revision)
    assert good is not None
    # The writer recomputes the seed from Git; a payload omitting a fact is refused.
    forged = deepcopy(good)
    forged["request"]["facts"] = forged["request"]["facts"][1:]
    forged["result"]["seeded"] -= 1
    event = Event(event_id="01SEEDFORGED0000000000000", type="knowledge_baseline_seeded",
                  change_id="change-b", timestamp="2026-11-30T00:00:00Z",
                  actor=Actor(type="agent", identifier="test"), framework="plain",
                  payload=forged)
    with pytest.raises(EmitPreconditionError, match="does not match the trusted base"):
        EventWriter(log).emit(event)
    assert log.read_bytes() == prefix

    seed(wt, "change-b", "seed-1")
    start(wt, "change-x")  # a later line, so the seed can be moved after it
    seeded = log.read_text(encoding="utf-8")
    lines = seeded.splitlines(keepends=True)
    index = next(i for i, line in enumerate(lines) if "knowledge_baseline_seeded" in line)
    raw = json.loads(lines[index])
    raw["payload"]["request"]["facts"][0]["result_digest"] = "0" * 64
    tampered = [*lines[:index], json.dumps(raw) + "\n", *lines[index + 1:]]
    log.write_text("".join(tampered), encoding="utf-8", newline="")
    with pytest.raises(KnowledgeError, match="knowledge_corrupt: baseline seed"):
        read_inputs(wt.root)
    # Moving the seed after another line breaks its prefix binding.
    moved = [*lines[:index], *lines[index + 1:], lines[index]]
    log.write_text("".join(moved), encoding="utf-8", newline="")
    assert len(lines) > index + 1
    with pytest.raises(KnowledgeError, match="not bound to its log prefix"):
        read_inputs(wt.root)
    log.write_text(seeded, encoding="utf-8", newline="")
    assert load_policy(wt.root) is not None
    assert len(read_inputs(wt.root).ledger["seeded_facts"]) == 4
