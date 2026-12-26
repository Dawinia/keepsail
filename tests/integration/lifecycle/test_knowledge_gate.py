"""Knowledge at the merge gate: records at base and head, and this Change's own trace."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from keepsail.core.attestation_format import expand_snapshot
from keepsail.core.attestation_replay import _knowledge_attestation
from keepsail.core.attestation_v4 import parse_v4_line
from keepsail.core.canonical_record import ApprovalError
from keepsail.core.completion_transaction import wrap_derived_completion
from keepsail.core.reducer import derive_state
from keepsail.core.subject_builder import make_code_subject
from keepsail.engineering.attestation import parse_name_status, verify_attestations
from keepsail.store import changes
from tests.change_logs import as_log
from tests.unit.core.test_knowledge import Workspace, git, version, write_record

CONFIG = {
    "layers": {"baseline": {"enabled": False}, "framework_adapter": {"enabled": False},
               "user_checks": {"enabled": True}},
    "defaults": {"timeout_seconds": 30, "must_pass": True, "capture": "none",
                 "workdir": ".", "env": {}},
    "execution": {"mode": "sequential", "max_parallelism": 1, "fail_fast": False},
    "checks": [{"id": "ok", "command": [sys.executable, "-c", "pass"]}],
    "adapter_provided": [],
}


def review(w: Workspace, slug: str, kind: str, subject: str, eid: str) -> None:
    evidence = {
        "version": "review-evidence/v1",
        "evidence_id": eid,
        "kind": kind,
        "subject_id": subject,
        "decision": "approve",
        "issuer": "owner",
        "process": {"id": "owner-review", "version": "1"},
        "original_evidence": {"decision": "approve", "source": "isolated test fixture"},
        "provenance": {"policy_digest": w.review["process"]["policy_digest"]},
    }
    w.cli("review", "import", slug, "--evidence", str(w.write(evidence)))


def on_main(w: Workspace, message: str, action) -> None:
    """Advance the trusted base (owner-controlled, inside this fixture only)."""
    branch = git(w.root, "branch", "--show-current")
    git(w.root, "switch", "-q", "main")
    action()
    git(w.root, "add", "-A", "docs/knowledge")
    git(w.root, "commit", "-qm", message)
    git(w.root, "switch", "-q", branch)
    git(w.root, "merge", "-q", "--no-edit", "main")


def implement(w: Workspace, text: str = "postgresql") -> None:
    (w.root / "src/db").mkdir(parents=True, exist_ok=True)
    (w.root / "src/db/choice.txt").write_text(text, encoding="utf-8")
    git(w.root, "add", "src/db/choice.txt")
    git(w.root, "commit", "-qm", "implement")
    record_coverage(w)


def record_coverage(w: Workspace) -> None:
    log = changes.read(w.root, "change-a")
    approval = derive_state(log)["change-a"].effective_approval["approval_id"]
    subject = make_code_subject(w.root, change_id="change-a", approval_id=approval, base="main",
                                knowledge_inputs=changes.knowledge_inputs(w.root, "change-a"))
    assessment = {
        "assessment": {"approval_id": approval, "affected_commitments": ["db"],
                       "conclusion": "within_approval", "reasons": ["Implement the choice"],
                       "references": ["src/db/choice.txt"]},
        "coverage": [{"path": row["path"]} for row in subject["manifest"]],
    }
    w.cli("implementation", "record", "change-a", "--assessment", str(w.write(assessment)))


def close_out_and_commit(w: Workspace) -> dict:
    """The knowledge close-out as an agent runs it: list the candidates (or none), then
    commit the signal files it wrote and record the coverage again."""
    from keepsail.cli import main

    result = w.runner.invoke(main, ["--workspace", str(w.root), "--json", "knowledge",
                                    "close-out", "change-a"])
    if result.exit_code != 0:
        result = w.runner.invoke(main, ["--workspace", str(w.root), "--json", "knowledge",
                                        "close-out", "change-a", "--none",
                                        "no product knowledge to keep"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)["data"]
    if data["signals_written"]:
        git(w.root, "add", "docs/knowledge/signals")
        git(w.root, "commit", "-qm", "knowledge signals")
        record_coverage(w)
    return data


def complete(w: Workspace) -> Path:
    """done, code review and attestation; returns the committed attestation path."""
    close_out_and_commit(w)
    w.cli("done", "change-a")
    log = changes.read(w.root, "change-a")
    code = derive_state(log)["change-a"].current_code_subject["subject_id"]
    review(w, "change-a", "code", code, "code-a")
    w.cli("verify", "change-a")
    w.cli("attest", "write", "change-a")
    att = w.root / ".harness/attestations/v4/change-a.jsonl"
    git(w.root, "add", str(att.relative_to(w.root)))
    git(w.root, "commit", "-qm", "attest")
    return att


def replay(att: Path) -> Path:
    """The lifecycle the gate replays from a committed attestation/v4 record."""
    import tempfile

    record = parse_v4_line(att.read_bytes())
    lines = expand_snapshot(record["lifecycle"])
    path = Path(tempfile.mkdtemp(prefix="replay-")) / "lifecycle.jsonl"
    path.write_text("\n".join(wrap_derived_completion(lines)) + "\n", encoding="utf-8")
    return path


def verdict(w: Workspace):
    diff = parse_name_status(git(w.root, "diff", "--name-status", "main...HEAD"))
    return verify_attestations(w.root, diff, base="main", head="HEAD")


def build_gate_workspace(root: Path) -> Workspace:
    w = Workspace(root, verification_config=CONFIG)
    on_main(w, "recognize database-choice", lambda: write_record(w.root, version(), change=None))
    return w


@pytest.fixture
def gate_workspace(from_template) -> Workspace:
    """change-a approved; the trusted base carries database-choice (built once per process)."""
    return from_template("knowledge-gate", build_gate_workspace)


ATTESTATION = ".harness/attestations/v4/change-a.jsonl"


@pytest.fixture
def delivered_workspace(from_template) -> Workspace:
    """change-a implemented, reviewed and attested (built once per process)."""
    def build(root: Path) -> Workspace:
        w = build_gate_workspace(root)
        implement(w)
        w.deliver()
        complete(w)
        return w

    return from_template("knowledge-gate-delivered", build)


def test_full_delivery_passes_and_the_gate_reads_only_base_and_head(delivered_workspace,
                                                                    monkeypatch):
    from keepsail.core import knowledge_records

    w = delivered_workspace
    record = parse_v4_line((w.root / ATTESTATION).read_bytes())["lifecycle"]
    assert record["knowledge_checkpoint"]["schema_version"] == "knowledge-trace/v1"
    assert any(row["type"] == "knowledge_supplied" for row in record["lifecycle"])
    seen: list[str] = []
    original = knowledge_records.records_at_commit

    def spy(root, commit):
        seen.append(commit)
        return original(root, commit)

    monkeypatch.setattr(knowledge_records, "records_at_commit", spy)
    result = verdict(w)
    assert result.ok, result.blockers
    assert sorted(set(seen)) == sorted({git(w.root, "rev-parse", "main"),
                                        git(w.root, "rev-parse", "HEAD")})


def test_done_requires_the_current_delivery(gate_workspace):
    w = gate_workspace
    implement(w)
    w.cli("done", "change-a", code=2)  # the record in main was never delivered
    w.deliver()
    w.cli("knowledge", "close-out", "change-a", "--none", "no product knowledge to keep")
    w.cli("done", "change-a")


def test_in_flight_change_follows_the_version_effective_in_main(gate_workspace):
    """Scenario 4/6: v2 lands in main while change-a was built against v1."""
    w = gate_workspace
    implement(w)
    w.deliver()
    on_main(w, "replace database-choice", lambda: write_record(
        w.root, version(body="Do not use PostgreSQL"), change=None))
    w.cli("done", "change-a", code=2)
    delivered = w.deliver()
    assert delivered["constraints"][0]["body"] == "Do not use PostgreSQL"
    assert verdict_after_completion(w).ok


def verdict_after_completion(w: Workspace):
    complete(w)
    return verdict(w)


def test_exemption_needs_owner_authorization_and_reaches_the_gate(gate_workspace):
    w = gate_workspace
    implement(w)
    from keepsail.core.knowledge import report

    inputs = changes.knowledge_inputs(w.root, "change-a")
    digest = report(w.root, "change-a", inputs=inputs)["constraints"][0]["version_digest"]
    subject = f"database-choice@{digest}"
    exemption = w.evidence(
        "applicability",
        subject,
        "not_applicable",
        target_change_id="change-a",
        authorization_effect="requires-human-authorization",
        human_authorization={"by": "owner", "statement": "exempt change-a"},
    )
    w.submit("import", w.operation(evidence=exemption))
    delivered = w.deliver()
    assert delivered["constraints"] == [] and delivered["exemptions"][0]["subject"] == subject
    result = verdict_after_completion(w)
    assert result.ok, result.blockers


def test_gate_rejects_a_direct_edit_of_a_recognized_record(delivered_workspace):
    w = delivered_workspace
    att = w.root / ATTESTATION
    path = w.root / "docs/knowledge/database-choice.md"
    path.write_text(
        path.read_text(encoding="utf-8").replace("authority: constraint", "authority: guidance"),
        encoding="utf-8",
    )
    git(w.root, "commit", "-qam", "quietly weaken the constraint")
    lifecycle = replay(att)
    state = derive_state(as_log(lifecycle, "change-a"))["change-a"]
    with pytest.raises(ApprovalError, match="recognition"):
        _knowledge_attestation(
            w.root, as_log(lifecycle, "change-a"), state, base="main", head="HEAD"
        )


def test_gate_rejects_deleting_a_record(delivered_workspace):
    w = delivered_workspace
    att = w.root / ATTESTATION
    git(w.root, "rm", "-q", "docs/knowledge/database-choice.md")
    git(w.root, "commit", "-qm", "delete the constraint")
    lifecycle = replay(att)
    state = derive_state(as_log(lifecycle, "change-a"))["change-a"]
    with pytest.raises(ApprovalError, match="deleted"):
        _knowledge_attestation(
            w.root, as_log(lifecycle, "change-a"), state, base="main", head="HEAD"
        )


def test_gate_refuses_a_retired_knowledge_checkpoint_in_a_new_attestation(delivered_workspace):
    w = delivered_workspace
    att = w.root / ATTESTATION
    from keepsail.core.canonical_record import digest_record

    snapshot = parse_v4_line(att.read_bytes())["lifecycle"]
    snapshot["knowledge_checkpoint"] = {
        "schema_version": "knowledge-checkpoint/v2",
        "digest": "0" * 64,
    }
    snapshot["digest"] = digest_record({k: v for k, v in snapshot.items() if k != "digest"})
    with pytest.raises(ApprovalError, match="knowledge"):
        expand_snapshot(snapshot)
    lifecycle = replay(att)
    state = derive_state(as_log(lifecycle, "change-a"))["change-a"]
    event = json.loads(lifecycle.read_text(encoding="utf-8").splitlines()[-1])
    event.update(type="knowledge_checkpointed", payload={})
    with lifecycle.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(event) + "\n")
    with pytest.raises(ApprovalError, match="retired knowledge checkpoint"):
        _knowledge_attestation(
            w.root, as_log(lifecycle, "change-a"), state, base="main", head="HEAD"
        )


def test_two_processes_cannot_overwrite_the_same_revision(gate_workspace):
    w = gate_workspace
    revision = w.revision()
    w.cli(
        "knowledge",
        "deliver",
        "change-a",
        "--operation-id",
        "first",
        "--expected-revision",
        revision,
    )
    w.cli(
        "knowledge",
        "deliver",
        "change-a",
        "--operation-id",
        "second",
        "--expected-revision",
        revision,
        code=5,
    )


def test_gate_rejects_a_record_recognized_in_another_unmerged_change(gate_workspace):
    """A record recognized in Change B cannot ride along in Change A before B merges."""
    w = gate_workspace
    write_record(
        w.root, version(knowledge_id="db-pool", body="Pool connections"), change="change-b"
    )
    git(w.root, "add", "docs/knowledge")
    git(w.root, "commit", "-qm", "carry another Change's record")
    implement(w)
    assert [v["knowledge_id"] for v in w.deliver()["constraints"]] == ["database-choice"]
    att = complete(w)
    lifecycle = replay(att)
    state = derive_state(as_log(lifecycle, "change-a"))["change-a"]
    with pytest.raises(ApprovalError, match="recognized for another Change"):
        _knowledge_attestation(
            w.root, as_log(lifecycle, "change-a"), state, base="main", head="HEAD"
        )


def test_a_candidate_filed_after_the_attestation_needs_a_new_close_out(delivered_workspace):
    """Filing stays free of authority, but the Change's close-out must list it
    (docs/plans/2026-12-04-knowledge-capture-and-decay.md, CAPTURE)."""
    w = delivered_workspace
    att = w.root / ATTESTATION
    write_record(
        w.root,
        version(knowledge_id="later-idea", body="Maybe cache"),
        status="proposed",
        change=None,
    )
    git(w.root, "add", "docs/knowledge")
    git(w.root, "commit", "-qm", "file a candidate")
    lifecycle = replay(att)
    state = derive_state(as_log(lifecycle, "change-a"))["change-a"]
    with pytest.raises(ApprovalError, match="candidates changed since the close-out"):
        _knowledge_attestation(
            w.root, as_log(lifecycle, "change-a"), state, base="main", head="HEAD"
        )
