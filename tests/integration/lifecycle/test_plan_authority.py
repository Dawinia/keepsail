"""Lifecycle seam tests for external evidence and plan authority."""

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest
import yaml
from click.testing import CliRunner

import keepsail.sensors.verification_runner as verification_runner
from keepsail.cli import main
from keepsail.core.approval import (
    ApprovalError,
    evidence_digest,
    make_code_subject,
    recognition_policy_digest,
)
from keepsail.core.clock import utc_now_iso
from keepsail.core.events import Actor, Event
from keepsail.core.paths import change_events_path
from keepsail.core.post_emit import refresh_state_after_emit
from keepsail.core.reducer import derive_state
from keepsail.core.ulid import new_event_id
from keepsail.core.writer import EmitPreconditionError, EventWriter
from keepsail.sensors import Activity, WorkspaceContext
from tests.change_logs import derive_all

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib


def _git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


def _event(slug: str, event_type: str, payload: dict | None = None) -> Event:
    return Event(
        event_id=new_event_id(),
        type=event_type,
        change_id=slug,
        timestamp=utc_now_iso(),
        actor=Actor(type="human", identifier="test"),
        framework="plain",
        payload=payload or {},
    )


def _recognition(root: Path) -> None:
    policy = {
        "version": "review-recognition/v1",
        "enabled": True,
        "process": {
            "id": "owner-review",
            "version": "1",
            "kinds": ["plan", "code"],
            "issuers": ["owner"],
            "evidence_forms": ["json"],
        },
    }
    policy["process"]["policy_digest"] = recognition_policy_digest(policy)
    (root / ".harness" / "review-recognition.yaml").write_text(
        yaml.safe_dump(policy, sort_keys=False), encoding="utf-8"
    )


def _evidence(
    root: Path, *, kind: str, subject_id: str, evidence_id: str, decision: str = "approve"
) -> Path:
    path = root / f"{evidence_id}.json"
    recognition = yaml.safe_load(
        (root / ".harness" / "review-recognition.yaml").read_text(encoding="utf-8")
    )
    path.write_text(
        json.dumps(
            {
                "version": "review-evidence/v1",
                "evidence_id": evidence_id,
                "kind": kind,
                "subject_id": subject_id,
                "decision": decision,
                "process": {"id": "owner-review", "version": "1"},
                "issuer": "owner",
                "original_evidence": {"conclusion": decision, "notes": "checked"},
                "provenance": {
                    "change_id": "c",
                    "source": "owner-review",
                    "policy_digest": recognition_policy_digest(recognition),
                },
            }
        ),
        encoding="utf-8",
    )
    return path


@pytest.mark.parametrize("resubmit_rejected", [False, True])
@pytest.mark.parametrize("historical_round", [False, True])
def test_added_fixture_completes_real_verification_under_same_approval(
    tmp_path: Path, resubmit_rejected: bool, historical_round: bool
) -> None:
    """A newly discovered fixture changes coverage, not approved commitments."""
    root = tmp_path / "repo"
    (root / ".harness").mkdir(parents=True)
    _recognition(root)
    marker = tmp_path / "executed.txt"
    (root / ".gitignore").write_text(
        "*.json\n.harness/events.jsonl\n.harness/changes/\n.harness/state.yaml\n"
    )
    (root / "plan.md").write_text("# Goal\nRead and verify the answer fixture.\n")
    (root / "check.py").write_text(
        "from pathlib import Path\nimport sys\n"
        "Path(sys.argv[1]).write_text('executed')\n"
        "assert not Path(sys.argv[1]).with_suffix('.fail').exists()\n"
        "assert Path('answer.txt').read_text() == '42'\n",
        encoding="utf-8",
    )
    (root / ".harness" / "verification.yaml").write_text(yaml.safe_dump({
        "layers": {"baseline": {"enabled": False}, "framework_adapter": {"enabled": False},
                   "user_checks": {"enabled": True}},
        "defaults": {"timeout_seconds": 30, "must_pass": True, "capture": "both",
                     "workdir": ".", "env": {}},
        "execution": {"mode": "sequential", "max_parallelism": 1, "fail_fast": False},
        "checks": [{"id": "fixture", "command": [sys.executable, "check.py", str(marker)]}],
        "adapter_provided": [],
    }), encoding="utf-8")
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "Test")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "base")
    _git(root, "checkout", "-qb", "candidate")
    runner = CliRunner()

    def cli(*args: str):
        return runner.invoke(main, ["--workspace", str(root), *args])

    EventWriter(change_events_path(root, "c")).emit(_event("c", "intent_declared"))
    ready = cli("plan", "ready", "c", "--plan", "plan.md", "--scope", "[plan.md]",
                "--commitment", "goal=Read and verify the answer fixture")
    assert ready.exit_code == 0, ready.output
    if historical_round:
        # Retained old protocol activity must not select the current contract.
        EventWriter(change_events_path(root, "c")).emit(_event("c", "review_round_started", {
            "reviewer": "plan-reviewer", "epoch_id": "old-epoch", "round_id": "old-round",
            "contract_digest": "old-contract", "target_head": "old-head",
            "profile_digest": "old-profiles", "runs": [],
        }))
    candidate = derive_all(root)["c"].pending_revision["subject"]
    evidence = _evidence(
        root, kind="plan", subject_id=candidate["subject_id"], evidence_id="plan-1"
    )
    assert cli("review", "import", "c", "--evidence", str(evidence)).exit_code == 0
    approval = derive_all(root)["c"].effective_approval["approval_id"]
    assert cli("implementation", "start", "c").exit_code == 0
    (root / "answer.txt").write_text("wrong")
    _git(root, "add", "answer.txt")
    _git(root, "commit", "-qm", "add discovered fixture")
    assessment = root / "assessment.json"
    assessment.write_text(json.dumps({
        "assessment": {"approval_id": approval, "affected_commitments": ["goal"],
                       "conclusion": "within_approval",
                       "reasons": ["The new fixture implements the approved answer scenario."],
                       "references": ["answer.txt"]},
        "coverage": [{"path": "answer.txt"}],
    }))
    recorded = cli("implementation", "record", "c", "--assessment", str(assessment))
    assert recorded.exit_code == 0, recorded.output
    failed = cli("verify", "c")
    assert failed.exit_code != 0, failed.output
    assert marker.read_text() == "executed"
    assert derive_all(root)["c"].current_state == "IMPLEMENTATION_IN_PROGRESS"
    marker.unlink()
    (root / "answer.txt").write_text("42")
    _git(root, "add", "answer.txt")
    _git(root, "commit", "-qm", "fix fixture")
    assert cli("implementation", "record", "c", "--assessment", str(assessment)).exit_code == 0
    completed = cli("done", "c")
    assert completed.exit_code == 0, completed.output
    assert not marker.exists()  # done freezes only; it never runs the project's checks
    state = derive_all(root)["c"]
    assert state.effective_approval["approval_id"] == approval
    assert state.current_state == "AWAITING_CODE_REVIEW"
    assert "not checked" in cli("status", "c").output
    verified = cli("verify", "c")
    assert verified.exit_code == 0, verified.output
    assert marker.read_text() == "executed"
    marker.unlink()
    again = cli("verify", "c")  # same product tree and definition: reused, not rerun
    assert again.exit_code == 0 and "reused" in again.output, again.output
    assert not marker.exists()
    if resubmit_rejected:
        old_subject = state.current_code_subject
        rejection = _evidence(root, kind="code", subject_id=old_subject["subject_id"],
                              evidence_id="code-rejected", decision="reject")
        result = cli("review", "import", "c", "--evidence", str(rejection))
        assert result.exit_code == 0, result.output
        prefix = change_events_path(root, "c").read_bytes()
        original_approval = state.effective_approval
        # The rejected candidate cannot be frozen again unchanged.
        unchanged = cli("done", "c")
        assert unchanged.exit_code != 0 and "was rejected" in unchanged.output, unchanged.output
        assert change_events_path(root, "c").read_bytes() == prefix
        # New committed implementation B; A stays frozen until done freezes B.
        check = root / "check.py"
        check.write_text(check.read_text() + "# corrected implementation B\n")
        _git(root, "add", "check.py")
        _git(root, "commit", "-qm", "fix rejected implementation")
        record = json.loads(assessment.read_text())
        record["coverage"].append({"path": "check.py"})
        assessment.write_text(json.dumps(record))
        assert cli("implementation", "record", "c", "--assessment", str(assessment)).exit_code == 0
        rejected = derive_all(root)["c"]
        assert rejected.current_state == "CODE_REVIEW_REJECTED"
        assert rejected.current_code_subject == old_subject
        # plan C3.2: done after a rejection freezes the corrected candidate directly.
        resubmitted = cli("done", "c")
        assert resubmitted.exit_code == 0, resubmitted.output
        state = derive_all(root)["c"]
        assert state.current_state == "AWAITING_CODE_REVIEW"
        assert state.effective_approval == original_approval
        new_id = state.current_code_subject["subject_id"]
        assert new_id != old_subject["subject_id"]
        assert any(e["evidence_id"] == "code-rejected" for e in state.evidence_references)
        # A prior pass cannot hide a new failure on the same content.
        assert cli("verify", "c").exit_code == 0
        marker.with_suffix(".fail").touch()
        assert cli("verify", "c", "--rerun").exit_code != 0
        marker.with_suffix(".fail").unlink()
        assert "failed" in cli("status", "c").output
        marker.unlink()
        assert cli("verify", "c").exit_code == 0
        assert marker.read_text() == "executed"  # the failure was not hidden by the pass
        stale = _evidence(root, kind="code", subject_id=old_subject["subject_id"],
                          evidence_id="stale-approval")
        before = change_events_path(root, "c").read_bytes()
        assert cli("review", "import", "c", "--evidence", str(stale)).exit_code != 0
        assert change_events_path(root, "c").read_bytes() == before
        assert before.startswith(prefix)
    code = _evidence(root, kind="code", subject_id=state.current_code_subject["subject_id"],
                     evidence_id="code-1")
    assert cli("review", "import", "c", "--evidence", str(code)).exit_code == 0
    assert derive_all(root)["c"].current_state == "READY_TO_MERGE"
    types = [json.loads(line)["type"]
             for line in change_events_path(root, "c").read_text().splitlines()]
    assert types.count("plan_approved") == types.count("plan_ready") == 1
    assert "plan_revision_submitted" not in types
    assert "verification_failed" in types and "verification_passed" in types

    # Final CI coverage must use the assessed fixture, not the initial plan path.
    invalid_v3 = cli("attest", "write", "c", "--format", "v3")
    assert invalid_v3.exit_code != 0, invalid_v3.output
    assert "v3 under a v1 policy requires" in invalid_v3.output
    assert cli("attest", "write", "c").exit_code == 0
    attestation = root / ".harness/attestations/c.jsonl"
    original_attestation = attestation.read_text(encoding="utf-8")
    _git(root, "add", ".harness/attestations/c.jsonl")
    _git(root, "commit", "-qm", "retain complete lifecycle attestation")
    verified = cli("attest", "verify", "--base", "main", "--head", "HEAD")
    assert verified.exit_code == 0, verified.output
    assert "external evidence" in verified.output
    assert "self-signed" not in verified.output
    assert derive_state(attestation)["c"].current_code_subject == state.current_code_subject

    for defect, expected in (
        ("omitted", "implementation coverage omits"),
        ("unrelated", "implementation coverage omits"),
        ("approval", "requires an effective plan approval"),
        ("conclusion-missing", "no check conclusions recorded"),
        ("conclusion-failed", "required check user/fixture did not pass"),
        ("conclusion-evidence", "retained evidence digest does not match"),
        ("code", "code subject does not match"),
        ("missing-evidence", "code review evidence is not retained"),
        ("malformed-evidence", "not backed by recognized code evidence"),
        ("unrecognized-evidence", "not backed by recognized code evidence"),
        ("wrong-subject-evidence", "not backed by recognized code evidence"),
        ("wrong-policy-evidence", "code evidence is bound to another recognition policy"),
    ):
        # Corrupt only the isolated retained fixture; the real writer stays strict.
        records = [json.loads(line) for line in original_attestation.splitlines()]
        for record in records:
            payload = record["payload"]
            if record["type"] == "review_evidence_imported":
                evidence = payload.get("evidence", {})
                if evidence.get("kind") == "code" and evidence.get("evidence_id") == "code-1":
                    if defect == "missing-evidence":
                        evidence["evidence_id"] = "unreferenced-code-evidence"
                    elif defect == "malformed-evidence":
                        evidence.pop("original_evidence")
                    elif defect == "unrecognized-evidence":
                        evidence["issuer"] = "unrecognized"
                    elif defect == "wrong-subject-evidence":
                        evidence["subject_id"] = "code:stale"
                    elif defect == "wrong-policy-evidence":
                        evidence["provenance"]["policy_digest"] = "another-policy"
            if defect in {"omitted", "unrelated"} and record["type"] == "implementation_recorded":
                payload["coverage"] = [] if defect == "omitted" else [{"path": "unrelated.txt"}]
            elif defect == "approval" and record["type"] == "plan_approved":
                payload.pop("approval", None)
            elif (defect.startswith("conclusion-") and record["type"].startswith("verification_")
                  and "check_conclusions" in payload):
                if defect == "conclusion-missing":
                    payload.pop("check_conclusions")
                else:
                    for row in payload["check_conclusions"]["records"]:
                        if defect == "conclusion-failed":
                            row["status"] = "fail"
                        else:
                            row["evidence"]["result"]["duration_ms"] += 1
            elif defect == "code" and record["type"] in {
                "implementation_complete", "code_review_passed"
            }:
                subject = payload.get("code_subject")
                if subject:
                    subject["manifest"] = []
                    subject["subject_id"] = "code:" + evidence_digest(
                        {k: v for k, v in subject.items() if k not in {"head", "subject_id"}}
                    )
        attestation.write_text("\n".join(json.dumps(row) for row in records) + "\n",
                               encoding="utf-8")
        rejected = cli("attest", "verify", "--base", "main", "--head", "HEAD")
        assert rejected.exit_code != 0 and expected in rejected.output, rejected.output
    attestation.write_text(original_attestation, encoding="utf-8")

    # Re-export a completed lifecycle whose verification predates check conclusions.
    # Keep the repository's native event history unchanged.
    from keepsail.engineering.attestation import write_attestation

    history = root / ".harness/legacy-resign-fixture.jsonl"
    old_rows = [json.loads(line) for line in change_events_path(root, "c").read_text(
        encoding="utf-8").splitlines()]
    for row in old_rows:
        if row["type"].startswith("verification_"):
            row["payload"].pop("check_conclusions", None)
    history.write_text("".join(json.dumps(row) + "\n" for row in old_rows), encoding="utf-8")
    assert derive_state(history)["c"].current_state == "READY_TO_MERGE"
    # The writer refuses it; the gate refusal of a retained one is the
    # "conclusion-missing" defect above.
    with pytest.raises(ApprovalError, match="no check conclusions recorded"):
        write_attestation(history, root / ".harness/resign-fixture", "c", format_version="v1")


def test_external_failure_and_empty_output_emit_no_core_review_events(tmp_path: Path) -> None:
    (tmp_path / ".harness").mkdir()
    _recognition(tmp_path)
    (tmp_path / "plan.md").write_text("# plan\n")
    runner = CliRunner()

    def cli(*args: str):
        return runner.invoke(main, ["--workspace", str(tmp_path), *args])

    EventWriter(change_events_path(tmp_path, "c")).emit(_event("c", "intent_declared"))
    assert cli("plan", "ready", "c", "--plan", "plan.md",
               "--commitment", "goal=ship").exit_code == 0
    before = change_events_path(tmp_path, "c").read_bytes()
    # Real failing external process, not a core run or synthetic core failure event.
    failure = subprocess.run([sys.executable, "-c", "raise SystemExit(23)"], check=False)
    assert failure.returncode == 23
    for contents in ("", "{}", '{"decision": "execution_failed"}'):
        evidence = tmp_path / "failed.json"
        evidence.write_text(contents)
        assert cli("review", "import", "c", "--evidence", str(evidence)).exit_code != 0
        assert change_events_path(tmp_path, "c").read_bytes() == before
    for command in ("prepare", "begin", "authorize", "skip", "approve"):
        result = cli("review", command, "c")
        assert result.exit_code != 0 and "removed" in result.output
        assert change_events_path(tmp_path, "c").read_bytes() == before
    state = derive_all(tmp_path)["c"]
    assert state.current_state == "AWAITING_PLAN_REVIEW"
    assert state.effective_approval is None


def test_external_plan_and_code_evidence_drive_only_matching_subjects(tmp_path: Path) -> None:
    root = tmp_path
    (root / ".harness").mkdir()
    _recognition(root)
    (root / ".harness" / "verification.yaml").write_text(
        "layers:\n  baseline: {enabled: false}\nchecks: []\n", encoding="utf-8"
    )
    (root / "plan.md").write_text("# plan\n", encoding="utf-8")
    (root / "src").mkdir()
    (root / "src" / "a.py").write_text("value = 1\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "base"], cwd=root, check=True)
    base = _git(root, "rev-parse", "HEAD")
    subprocess.run(["git", "switch", "-qc", "candidate"], cwd=root, check=True)

    writer = EventWriter(change_events_path(root, "c"))
    writer.emit(_event("c", "intent_declared"))
    ready = CliRunner().invoke(
        main,
        [
            "--workspace",
            str(root),
            "plan",
            "ready",
            "c",
            "--scope",
            "[plan.md, src/a.py]",
            "--plan",
            "plan.md",
            "--commitment",
            "goal=ship the change",
        ],
    )
    assert ready.exit_code == 0, ready.output
    state = derive_all(root)["c"]
    subject = state.pending_revision["subject"]
    plan_evidence = _evidence(
        root, kind="plan", subject_id=subject["subject_id"], evidence_id="plan-1"
    )
    imported = CliRunner().invoke(
        main, ["--workspace", str(root), "review", "import", "c", "--evidence", str(plan_evidence)]
    )
    assert imported.exit_code == 0, imported.output
    assert derive_all(root)["c"].effective_approval is not None

    # The CLI performs this check before writing, but the writer must repeat it
    # under its append lock so two concurrent imports cannot install conflicting
    # conclusions for the same subject.
    second_evidence = {
        **json.loads(plan_evidence.read_text(encoding="utf-8")),
        "evidence_id": "plan-2",
        "decision": "reject",
    }
    with pytest.raises(EmitPreconditionError, match="supersede"):
        writer.emit(
            _event(
                "c",
                "review_evidence_imported",
                {
                    "evidence": second_evidence,
                    "evidence_digest": evidence_digest(second_evidence),
                    "subject_id": subject["subject_id"],
                },
            )
        )

    # A new-contract raw milestone cannot be smuggled through the writer.
    with pytest.raises(EmitPreconditionError):
        writer.emit(_event("c", "implementation_started"), skip_validation=True)
    started = CliRunner().invoke(main, ["--workspace", str(root), "implementation", "start", "c"])
    assert started.exit_code == 0, started.output

    (root / "src" / "a.py").write_text("value = 2\n", encoding="utf-8")
    subprocess.run(["git", "add", "src/a.py"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "implementation"], cwd=root, check=True)
    code_subject = make_code_subject(
        root,
        change_id="c",
        approval_id=derive_all(root)["c"].effective_approval["approval_id"],
        base=base,
    )
    # Subject-bound verification records are retired (plan C2): the live writer
    # refuses them; check conclusions are recorded by verify / checks import.
    with pytest.raises(EmitPreconditionError, match="retired"):
        writer.emit(_event("c", "verification_passed", {"verification": {
            "subject_id": code_subject["subject_id"], "code_subject": code_subject,
            "outcome": "passed", "snapshot_unchanged": True}}))
    with pytest.raises(EmitPreconditionError, match="implementation assessment"):
        writer.emit(_event("c", "implementation_complete", {"code_subject": code_subject}))
    writer.emit(
        _event(
            "c",
            "implementation_recorded",
            {
                "assessment": {
                    "approval_id": code_subject["approval_id"],
                    "change_id": "c",
                    "affected_commitments": ["goal"],
                    "conclusion": "implemented the approved goal",
                    "reasons": ["the committed source change matches the plan"],
                    "references": [{"path": "src/a.py"}],
                },
                "coverage": [{"path": "src/a.py", "reason": "implemented"}],
            },
        )
    )
    # The frozen subject cannot complete after the trusted target advances.
    git_head = _git(root, "rev-parse", "HEAD")
    subprocess.run(["git", "update-ref", "refs/heads/main", git_head], cwd=root, check=True)
    with pytest.raises(EmitPreconditionError, match="current complete Git diff"):
        writer.emit(_event("c", "implementation_complete", {"code_subject": code_subject}))
    subprocess.run(["git", "update-ref", "refs/heads/main", base], cwd=root, check=True)
    writer.emit(_event("c", "implementation_complete", {"code_subject": code_subject}))
    code_evidence = _evidence(
        root, kind="code", subject_id=code_subject["subject_id"], evidence_id="code-1"
    )
    imported_code = CliRunner().invoke(
        main,
        ["--workspace", str(root), "review", "import", "c", "--evidence", str(code_evidence)],
    )
    assert imported_code.exit_code == 0, imported_code.output
    assert derive_all(root)["c"].current_state == "READY_TO_MERGE"

    refresh_state_after_emit(root)
    assert derive_all(root)["c"].evidence_references


def test_plan_redeclare_withdraws_previous_authority(tmp_path: Path) -> None:
    root = tmp_path
    (root / ".harness").mkdir()
    _recognition(root)
    (root / "plan.md").write_text("# plan\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "base"], cwd=root, check=True)

    writer = EventWriter(change_events_path(root, "c"))
    writer.emit(_event("c", "intent_declared"))
    ready = CliRunner().invoke(
        main,
        [
            "--workspace",
            str(root),
            "plan",
            "ready",
            "c",
            "--scope",
            "[plan.md]",
            "--plan",
            "plan.md",
            "--commitment",
            "goal=ship the change",
        ],
    )
    assert ready.exit_code == 0, ready.output
    subject = derive_all(root)["c"].pending_revision["subject"]
    evidence = _evidence(root, kind="plan", subject_id=subject["subject_id"], evidence_id="plan-1")
    imported = CliRunner().invoke(
        main, ["--workspace", str(root), "review", "import", "c", "--evidence", str(evidence)]
    )
    assert imported.exit_code == 0, imported.output

    redeclared = CliRunner().invoke(
        main,
        ["--workspace", str(root), "plan", "redeclare", "c", "--reason", "changed commitment"],
    )
    assert redeclared.exit_code == 0, redeclared.output
    state = derive_all(root)["c"]
    assert state.current_state == "INTENT_DECLARED"
    assert state.effective_approval is None
    assert state.legacy_plan_approval is None
    assert state.pending_revision is None
    assert state.current_code_subject is None
    assert state.current_verification is None

    blocked = CliRunner().invoke(main, ["--workspace", str(root), "implementation", "start", "c"])
    assert blocked.exit_code != 0


def test_verification_rejects_a_scope_change_during_execution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path
    (root / ".harness").mkdir()
    _recognition(root)
    (root / "plan.md").write_text("# plan\n", encoding="utf-8")
    (root / "src").mkdir()
    source = root / "src" / "a.py"
    source.write_text("value = 1\n", encoding="utf-8")
    (root / ".gitignore").write_text("*.json\n", encoding="utf-8")  # review evidence files
    (root / ".harness" / "verification.yaml").write_text(
        """\
layers:
  baseline: { enabled: false }
  framework_adapter: { enabled: false }
  user_checks: { enabled: true }
defaults:
  timeout_seconds: 30
  must_pass: true
  capture: none
  workdir: .
  env: {}
execution:
  mode: sequential
  max_parallelism: 1
  fail_fast: false
checks:
  - id: ok
    command: "true"
    shell: sh
adapter_provided: []
""",
        encoding="utf-8",
    )
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "base"], cwd=root, check=True)
    subprocess.run(["git", "checkout", "-qb", "candidate"], cwd=root, check=True)
    source.write_text("value = 2\n", encoding="utf-8")
    subprocess.run(["git", "add", "src/a.py"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "implementation"], cwd=root, check=True)

    writer = EventWriter(change_events_path(root, "c"))
    writer.emit(_event("c", "intent_declared"))
    ready = CliRunner().invoke(
        main,
        [
            "--workspace",
            str(root),
            "plan",
            "ready",
            "c",
            "--scope",
            "[src/a.py]",
            "--plan",
            "plan.md",
            "--commitment",
            "goal=ship the change",
        ],
    )
    assert ready.exit_code == 0, ready.output
    subject = derive_all(root)["c"].pending_revision["subject"]
    evidence = _evidence(root, kind="plan", subject_id=subject["subject_id"], evidence_id="plan-1")
    assert CliRunner().invoke(
        main, ["--workspace", str(root), "review", "import", "c", "--evidence", str(evidence)]
    ).exit_code == 0
    assert CliRunner().invoke(
        main, ["--workspace", str(root), "implementation", "start", "c"]
    ).exit_code == 0

    original_run_checks = verification_runner.run_checks
    checks_invoked = False

    def change_scope_before_checks(*args: object, **kwargs: object) -> list[object]:
        nonlocal checks_invoked
        checks_invoked = True
        source.write_text("value = 3\n", encoding="utf-8")
        return original_run_checks(*args, **kwargs)  # type: ignore[arg-type,return-value]

    monkeypatch.setattr(verification_runner, "run_checks", change_scope_before_checks)
    result = verification_runner.VerificationRunner().check(
        Activity(type="cli_verify", change_id="c", payload={}),
        WorkspaceContext(workspace_root=root, active_change_id="c"),
    )
    assert result.status == "fail", result.summary
    assert checks_invoked, result.summary
    # The worktree changed during the run: no conclusion is recorded for any content.
    assert "no conclusion recorded" in result.summary, result.summary
    assert not result.emit_events


def test_active_recognition_does_not_accept_legacy_authority(tmp_path: Path) -> None:
    root = tmp_path
    (root / ".harness").mkdir()
    _recognition(root)
    writer = EventWriter(change_events_path(root, "c"))
    for event_type in ("intent_declared", "plan_ready", "plan_approved"):
        writer.emit(_event("c", event_type), skip_validation=True, historical_replay=True)
    blocked = CliRunner().invoke(
        main, ["--workspace", str(root), "implementation", "start", "c"]
    )
    assert blocked.exit_code != 0
    assert "effective" in (blocked.output + (blocked.stderr or "")) or "applicable" in (
        blocked.output + (blocked.stderr or "")
    )


def test_a17_candidate_import_path_cannot_replace_trusted_verifier(tmp_path: Path) -> None:
    candidate_checkout = Path(__file__).resolve().parents[3]
    base = _git(candidate_checkout, "rev-parse", "origin/main")
    trusted_checkout = tmp_path / "trusted-checkout"
    trusted_site = tmp_path / "trusted-site-packages"
    trusted_checkout.mkdir()
    trusted_site.mkdir()

    archive = subprocess.run(
        ["git", "archive", base],
        cwd=candidate_checkout,
        capture_output=True,
        check=True,
    ).stdout
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as tar:
        members = tar.getmembers()
        root = trusted_checkout.resolve()
        for member in members:
            extracted = (trusted_checkout / member.name).resolve()
            assert extracted == root or root in extracted.parents
        tar.extractall(trusted_checkout)
    project = tomllib.loads((trusted_checkout / "pyproject.toml").read_text())["project"]
    namespace = project["scripts"][project["name"]].split(".", 1)[0]
    shutil.copytree(trusted_checkout / "src" / namespace, trusted_site / namespace)

    expected_events = hashlib.sha256(
        (trusted_checkout / "src" / namespace / "core" / "events.py").read_bytes()
    ).hexdigest()
    env = os.environ.copy()
    # Deliberately put the candidate checkout on PYTHONPATH.  The verifier
    # bootstrap must still put its isolated, trusted site-packages first.
    env["PYTHONPATH"] = str(candidate_checkout / "src")
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import hashlib, importlib, pathlib, sys; "
            "trusted = pathlib.Path(sys.argv[1]).resolve(); expected = sys.argv[2]; "
            "sys.path.insert(0, str(trusted)); "
            f"attest = importlib.import_module('{namespace}.cli.attest'); "
            f"events = importlib.import_module('{namespace}.core.events'); "
            "verifier = pathlib.Path(attest.__file__).resolve(); "
            "loaded = pathlib.Path(events.__file__).resolve(); "
            "assert str(verifier).startswith(str(trusted)); "
            "assert str(loaded).startswith(str(trusted)); "
            "assert hashlib.sha256(loaded.read_bytes()).hexdigest() == expected; "
            "print(verifier); print(loaded)",
            str(trusted_site),
            expected_events,
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert str(candidate_checkout / "src") not in result.stdout
    assert "trusted-site-packages" in result.stdout

    # The first cutover still uses the old verifier, so an incomplete legacy
    # attestation must fail against the candidate checkout.  Invoke the actual
    # baseline CLI imported from the trusted package rather than a stand-in
    # module, with the candidate checkout deliberately present on PYTHONPATH.
    cutover_checkout = tmp_path / "cutover-candidate"
    (cutover_checkout / ".harness" / "attestations").mkdir(parents=True)
    (cutover_checkout / "app.py").write_text("value = 1\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=cutover_checkout, check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"], cwd=cutover_checkout, check=True
    )
    subprocess.run(
        ["git", "config", "user.name", "Test"], cwd=cutover_checkout, check=True
    )
    subprocess.run(["git", "add", "-A"], cwd=cutover_checkout, check=True)
    subprocess.run(["git", "commit", "-qm", "base"], cwd=cutover_checkout, check=True)
    cutover_base = _git(cutover_checkout, "rev-parse", "HEAD")
    subprocess.run(["git", "checkout", "-qb", "candidate"], cwd=cutover_checkout, check=True)
    (cutover_checkout / "app.py").write_text("value = 2\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=cutover_checkout, check=True)
    subprocess.run(["git", "commit", "-qm", "candidate"], cwd=cutover_checkout, check=True)
    cutover_head = _git(cutover_checkout, "rev-parse", "HEAD")
    baseline_cli_script = (
        "import importlib, sys; sys.path.insert(0, sys.argv[1]); "
        f"main = importlib.import_module('{namespace}.cli').main; "
        f"sys.argv = ['{project['name']}', '--workspace', sys.argv[2], 'attest', 'verify', "
        "'--base', sys.argv[3], '--head', sys.argv[4]]; main()"
    )
    baseline_env = os.environ.copy()
    baseline_env["PYTHONPATH"] = str(candidate_checkout / "src")
    incomplete = subprocess.run(
        [
            sys.executable,
            "-c",
            baseline_cli_script,
            str(trusted_site),
            str(cutover_checkout),
            cutover_base,
            cutover_head,
        ],
        cwd=cutover_checkout,
        env=baseline_env,
        capture_output=True,
        text=True,
    )
    assert incomplete.returncode != 0
    assert "changed file not covered" in incomplete.stdout + incomplete.stderr
    assert str(candidate_checkout / "src") not in incomplete.stdout + incomplete.stderr

    # Once the new verifier is the trusted base for a later PR, a legacy
    # plan_approved event cannot downgrade an active recognition contract.
    new_trusted_site = tmp_path / "new-trusted-site-packages"
    shutil.copytree(
        candidate_checkout / "src" / "keepsail", new_trusted_site / "keepsail"
    )
    later_change = tmp_path / "later-change"
    (later_change / ".harness").mkdir(parents=True)
    _recognition(later_change)
    later_writer = EventWriter(change_events_path(later_change, "later-change"))
    for event_type in ("intent_declared", "plan_ready", "plan_approved"):
        later_writer.emit(
            _event("later-change", event_type), skip_validation=True, historical_replay=True
        )
    new_cli_script = (
        "import sys; sys.path.insert(0, sys.argv[1]); "
        "from keepsail.cli import main; "
        "sys.argv = ['keepsail', '--workspace', sys.argv[2], 'implementation', 'start', "
        "'later-change']; main()"
    )
    downgrade_env = os.environ.copy()
    downgrade_env["PYTHONPATH"] = str(trusted_site)
    downgrade = subprocess.run(
        [sys.executable, "-c", new_cli_script, str(new_trusted_site), str(later_change)],
        cwd=later_change,
        env=downgrade_env,
        capture_output=True,
        text=True,
    )
    assert downgrade.returncode != 0
    assert "applicable plan approval" in downgrade.stdout + downgrade.stderr

    # The merge verifier must apply the same trusted-base rule: once the base
    # contains the recognition contract, a legacy READY_TO_MERGE attestation
    # cannot pass merely because it has no new-contract receipt fields.
    subsequent_checkout = tmp_path / "subsequent-candidate"
    (subsequent_checkout / ".harness" / "attestations").mkdir(parents=True)
    _recognition(subsequent_checkout)
    (subsequent_checkout / "app.py").write_text("value = 1\n", encoding="utf-8")
    subprocess.run(
        ["git", "init", "-q", "-b", "main"], cwd=subsequent_checkout, check=True
    )
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=subsequent_checkout,
        check=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test"], cwd=subsequent_checkout, check=True
    )
    subprocess.run(["git", "add", "-A"], cwd=subsequent_checkout, check=True)
    subprocess.run(
        ["git", "commit", "-qm", "trusted base"], cwd=subsequent_checkout, check=True
    )
    subsequent_base = _git(subsequent_checkout, "rev-parse", "HEAD")
    subprocess.run(
        ["git", "checkout", "-qb", "candidate"], cwd=subsequent_checkout, check=True
    )
    (subsequent_checkout / "app.py").write_text("value = 2\n", encoding="utf-8")
    legacy_attestation = subsequent_checkout / ".harness" / "attestations" / "legacy.jsonl"
    legacy_writer = EventWriter(legacy_attestation)
    for event_type, payload in (
        ("intent_declared", {}),
        ("plan_ready", {"scope": {"files": ["app.py"]}}),
        ("plan_approved", {}),
        ("implementation_started", {}),
        ("verification_passed", {}),
        ("implementation_complete", {}),
        ("code_review_passed", {}),
    ):
        legacy_writer.emit(
            _event("legacy", event_type, payload),
            skip_validation=True,
            historical_replay=True,
        )
    subprocess.run(["git", "add", "-A"], cwd=subsequent_checkout, check=True)
    subprocess.run(
        ["git", "commit", "-qm", "legacy candidate"], cwd=subsequent_checkout, check=True
    )
    subsequent_head = _git(subsequent_checkout, "rev-parse", "HEAD")
    current_cli_script = (
        "import sys; sys.path.insert(0, sys.argv[1]); "
        "from keepsail.cli import main; "
        "sys.argv = ['keepsail', '--workspace', sys.argv[2], 'attest', 'verify', "
        "'--base', sys.argv[3], '--head', sys.argv[4]]; main()"
    )
    legacy_env = os.environ.copy()
    legacy_env["PYTHONPATH"] = str(candidate_checkout / "src")
    legacy_result = subprocess.run(
        [
            sys.executable,
            "-c",
            current_cli_script,
            str(candidate_checkout / "src"),
            str(subsequent_checkout),
            subsequent_base,
            subsequent_head,
        ],
        cwd=subsequent_checkout,
        env=legacy_env,
        capture_output=True,
        text=True,
    )
    assert legacy_result.returncode != 0
    assert "active review recognition requires an effective plan approval" in (
        legacy_result.stdout + legacy_result.stderr
    )
