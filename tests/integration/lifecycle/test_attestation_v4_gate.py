"""The attestation/v4 merge gate across the three policy situations (plan C4).

(a) no recognition policy at the trusted base, (b) review-recognition/v1, (c)
review-recognition/v2.  Each situation has a passing delivery; each obligation
family has at least one blocking case.  Families covered elsewhere on the v4 path:
knowledge (test_knowledge_gate.py, test_knowledge_capture.py), risk boundary and
the owner's acceptance including candidate workflows (test_delivery_policy_transition.py,
tests/unit/core/test_attestation_v4.py), plan/code evidence defects
(test_plan_authority.py).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from keepsail.core.attestation_v4 import parse_v4_line
from keepsail.core.canonical_record import canonical_json, digest_record
from keepsail.core.clock import utc_now_iso
from keepsail.core.events import Actor, Event
from keepsail.core.review_evidence import evidence_digest
from keepsail.core.ulid import new_event_id
from keepsail.engineering.attestation import OLD_FORMAT_MESSAGE
from keepsail.store import changes
from tests.integration.lifecycle.policy_repo import (
    OLD_PROCESS,
    OWNER_PROCESS,
    PolicyRepo,
    git,
    v1_policy,
    v2_policy,
)


def deliver(repo: PolicyRepo, change: str, process: dict[str, str], policy: dict[str, Any],
            *, code_review: bool, product: str = "product.txt",
            approved: bool = False) -> dict[str, Any]:
    if not approved:
        repo.approve(change, process, policy)
    (repo.root / product).write_text(f"{change}\n", encoding="utf-8")
    repo.commit(f"implement {change}")
    repo.record(change, [product])
    repo.ok("done", change)
    if code_review:
        repo.code_review(change, process, policy)
    assert repo.state(change).current_state == "READY_TO_MERGE"
    return repo.attest(change)


def verdict(repo: PolicyRepo, base: str) -> tuple[int, dict[str, Any]]:
    result = repo.verify(base)
    return result.exit_code, json.loads(result.output)


def messages(envelope: dict[str, Any]) -> str:
    return " | ".join(row["message"] for row in envelope.get("errors", []))


def situation_b(tmp_path: Path) -> tuple[PolicyRepo, dict[str, Any]]:
    def build(root: Path) -> tuple[PolicyRepo, dict[str, Any]]:
        policy = v1_policy()
        repo, _ = PolicyRepo.approved(root, policy, "delivery", OLD_PROCESS)
        return repo, deliver(repo, "delivery", OLD_PROCESS, policy, code_review=True,
                             approved=True)

    return PolicyRepo.prepared(tmp_path / "repo", "situation-b", build)


def situation_c(tmp_path: Path, mode: str = "full") -> tuple[PolicyRepo, dict[str, Any]]:
    def build(root: Path) -> tuple[PolicyRepo, dict[str, Any]]:
        policy = v2_policy(plan=OWNER_PROCESS, code_review=mode)
        repo, _ = PolicyRepo.approved(root, policy, "delivery", OWNER_PROCESS)
        return repo, deliver(repo, "delivery", OWNER_PROCESS, policy,
                             code_review=mode != "off", approved=True)

    return PolicyRepo.prepared(tmp_path / "repo", f"situation-c-{mode}", build)


def retain_tampered(repo: PolicyRepo, mutate: Callable[[dict[str, Any]], None]) -> None:
    """Replace the committed record with a self-consistent but altered one."""
    path = repo.harness / "attestations/v4/delivery.jsonl"
    record = parse_v4_line(path.read_bytes())
    mutate(record)
    snapshot = record["lifecycle"]
    snapshot["digest"] = digest_record({k: v for k, v in snapshot.items() if k != "digest"})
    record["digest"] = digest_record({k: v for k, v in record.items() if k != "digest"})
    path.write_bytes((canonical_json(record) + "\n").encode())
    repo.commit("retain an altered record")


def rows(record: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    return [row for row in record["lifecycle"]["lifecycle"] if row["type"] == kind]


# -- passing delivery per situation ------------------------------------------------
def situation_a(tmp_path: Path) -> tuple[PolicyRepo, dict[str, Any], str]:
    """Completed and checked under v1; the policy was removed on main before the merge.

    The CLI grants no plan approval without a policy, so (a) is reached only by a
    delivery whose trusted base lost its policy after the lifecycle completed.
    """
    return PolicyRepo.prepared(tmp_path / "repo", "situation-a", _build_situation_a)


def _build_situation_a(root: Path) -> tuple[PolicyRepo, dict[str, Any], str]:
    policy = v1_policy()
    repo, _ = PolicyRepo.approved(root, policy, "delivery", OLD_PROCESS)
    (repo.root / "product.txt").write_text("delivery\n", encoding="utf-8")
    repo.commit("implement delivery")
    repo.record("delivery", ["product.txt"])
    repo.ok("done", "delivery")
    repo.code_review("delivery", OLD_PROCESS, policy)
    repo.ok("verify", "delivery")
    git(repo.root, "switch", "-q", "main")
    repo.write_policy(None)
    removed = repo.commit("a separate Change removed the recognition policy and merged")
    git(repo.root, "switch", "-q", "candidate")
    written = repo.cli("attest", "write", "delivery")
    assert written.exit_code == 0, written.output
    path = repo.harness / "attestations/v4/delivery.jsonl"
    record = parse_v4_line(path.read_bytes())
    repo.commit("retain the delivery record")
    return repo, record, removed


def test_situation_a_no_policy_at_the_trusted_base(tmp_path):
    repo, record, removed = situation_a(tmp_path)
    assert record["policy"] == {"version": None, "policy_digest": None}
    assert record["recognition_basis"] == {"plan": None, "code": None}
    assert record["trusted_base"] == removed
    code, envelope = verdict(repo, removed)
    assert code == 0, envelope
    decision = envelope["data"]["delivery_decisions"]["delivery"]
    assert decision["policy_version"] is None
    # Check conclusions are required in every situation.
    retain_tampered(repo, lambda r: r["check_conclusions"].update(records=[]))
    code, envelope = verdict(repo, removed)
    assert code == 2 and "required check" in messages(envelope), envelope


def test_situation_a_recomputes_the_code_subject(tmp_path):
    # Plan C4.2: code subject recomputation and manifest == PR paths hold without a
    # recognition policy at the trusted base too.
    repo, _, removed = situation_a(tmp_path)

    def emptied(record):
        subject = record["lifecycle"]["code_subject"]
        subject["manifest"] = []
        subject["subject_id"] = "code:" + evidence_digest(
            {k: v for k, v in subject.items() if k not in {"head", "subject_id"}})
    retain_tampered(repo, emptied)
    code, envelope = verdict(repo, removed)
    assert code == 2 and "code subject does not match" in messages(envelope), envelope
    assert "code subject manifest does not cover the exact PR paths" in messages(envelope)


@pytest.mark.parametrize("dropped", ["assessment", "record"])
def test_situation_a_requires_the_implementation_record(tmp_path, dropped):
    # Plan C4.2: the implementation assessment and actual coverage are required
    # without a recognition policy at the trusted base too; the plan's declared
    # scope never stands in for them.
    repo, _, removed = situation_a(tmp_path)

    def unrecorded(record):
        lifecycle = record["lifecycle"]["lifecycle"]
        if dropped == "record":
            record["lifecycle"]["lifecycle"] = [
                row for row in lifecycle if row["type"] != "implementation_recorded"]
            return
        for row in rows(record, "implementation_recorded"):
            row["payload"].pop("assessment")
    retain_tampered(repo, unrecorded)
    code, envelope = verdict(repo, removed)
    assert code == 2, envelope
    assert "missing implementation assessment" in messages(envelope), envelope
    if dropped == "record":
        assert "no actual coverage recorded" in messages(envelope), envelope


def test_situation_b_v1_policy(tmp_path):
    repo, record = situation_b(tmp_path)
    assert record["policy"]["version"] == "review-recognition/v1"
    assert record["recognition_basis"]["code"]["mode"] == "current"
    code, envelope = verdict(repo, repo.base)
    assert code == 0, envelope
    decision = envelope["data"]["delivery_decisions"]["delivery"]
    assert decision["policy_version"] == "review-recognition/v1"
    assert decision["code_review_required"] is True


@pytest.mark.parametrize("mode", ["full", "off"])
def test_situation_c_v2_policy(tmp_path, mode):
    repo, record = situation_c(tmp_path, mode)
    assert record["policy"]["version"] == "review-recognition/v2"
    assert (record["recognition_basis"]["code"] is None) == (mode == "off")
    code, envelope = verdict(repo, repo.base)
    assert code == 0, envelope
    decision = envelope["data"]["delivery_decisions"]["delivery"]
    assert decision["policy_version"] == "review-recognition/v2"
    assert decision["code_review_required"] is (mode == "full")


# -- one blocking case per obligation family ---------------------------------------
def test_recognition_basis_bound_to_another_policy_blocks(tmp_path):
    repo, _ = situation_b(tmp_path)

    def other_policy(record):
        for side in ("plan", "code"):
            record["recognition_basis"][side]["policy_digest"] = "f" * 64
    retain_tampered(repo, other_policy)
    code, envelope = verdict(repo, repo.base)
    assert code == 2 and "attestation delivery" in messages(envelope), envelope


def test_unrecognized_code_evidence_blocks(tmp_path):
    repo, _ = situation_c(tmp_path)

    def unrecognized(record):
        for row in rows(record, "review_evidence_imported"):
            evidence = row["payload"]["evidence"]
            if evidence["kind"] == "code":
                evidence["issuer"] = "someone-else"
                row["payload"]["evidence_digest"] = evidence_digest(evidence)
                for review in rows(record, "code_review_passed"):
                    review["payload"]["evidence_digest"] = digest_record(evidence)
    retain_tampered(repo, unrecognized)
    code, envelope = verdict(repo, repo.base)
    assert code == 2 and "code recognition invalid" in messages(envelope), envelope


@pytest.mark.parametrize("char", ["\u2028", "\u2029", "\u0085"], ids=["U+2028", "U+2029", "U+0085"])
def test_a_file_name_with_a_unicode_line_separator_is_delivered(tmp_path, char):
    """The no-review completion is one line of the log and is read as one (#184)."""
    policy = v2_policy(plan=OWNER_PROCESS, code_review="off")
    repo, _ = PolicyRepo.approved(tmp_path / "repo", policy, "delivery", OWNER_PROCESS)
    product = f"{char}x{char}y{char}"
    record = deliver(repo, "delivery", OWNER_PROCESS, policy, code_review=False,
                     product=product, approved=True)
    assert product in [item["path"] for item in record["lifecycle"]["code_subject"]["manifest"]]
    code, envelope = verdict(repo, repo.base)
    assert code == 0, envelope


def test_no_review_bound_to_another_base_blocks(tmp_path):
    repo, record = situation_c(tmp_path, "off")
    assert rows(record, "code_review_not_required")

    def moved(record):
        for row in rows(record, "code_review_not_required"):
            row["payload"]["trusted_base"] = "0" * 40
    retain_tampered(repo, moved)
    code, envelope = verdict(repo, repo.base)
    assert code == 2, envelope


def test_failed_required_check_blocks(tmp_path):
    repo, _ = situation_b(tmp_path)

    def failed(record):
        for row in record["check_conclusions"]["records"]:
            row["status"] = "fail"
    retain_tampered(repo, failed)
    code, envelope = verdict(repo, repo.base)
    assert code == 2 and "did not pass" in messages(envelope), envelope


def test_other_builtin_baseline_blocks(tmp_path):
    repo, _ = situation_c(tmp_path)
    retain_tampered(repo, lambda r: r["check_conclusions"].update(
        builtin_checks_version="keepsail-baseline/v0"))
    code, envelope = verdict(repo, repo.base)
    assert code == 2 and "built-in baseline" in messages(envelope), envelope


def test_code_subject_manifest_mismatch_blocks(tmp_path):
    repo, _ = situation_c(tmp_path)

    def emptied(record):
        subject = record["lifecycle"]["code_subject"]
        subject["manifest"] = []
        subject["subject_id"] = "code:" + evidence_digest(
            {k: v for k, v in subject.items() if k not in {"head", "subject_id"}})
    retain_tampered(repo, emptied)
    code, envelope = verdict(repo, repo.base)
    assert code == 2 and "code subject does not match" in messages(envelope), envelope


def test_file_outside_the_coverage_blocks(tmp_path):
    repo, _ = situation_b(tmp_path)
    (repo.root / "uncovered.txt").write_text("uncovered\n", encoding="utf-8")
    repo.commit("an unreviewed file")
    code, envelope = verdict(repo, repo.base)
    assert code == 2 and "uncovered.txt" in messages(envelope), envelope


def test_undisclosed_gate_bypass_blocks_until_disclosed(tmp_path, monkeypatch):
    from keepsail.core.attestation_format import expand_snapshot
    from keepsail.core.attestation_replay import gate_bypass_disclosure
    from keepsail.core.events import parse_event_line
    from keepsail.daemon import hook_entry

    policy = v1_policy()
    repo, _ = PolicyRepo.approved(tmp_path / "repo", policy, "delivery", OLD_PROCESS)
    user, email = "fixture-user-187", "private187@example.invalid"
    tool, filename = "fixture-tool-187", "private-file-187.txt"
    paths = [str(repo.root / filename), str(tmp_path / user / email / filename),
             f"../{user}/{filename}", None, f"bad\0{filename}"]
    disabled = repo.harness / "gate-disabled"
    with monkeypatch.context() as local:
        local.chdir(repo.root)
        local.delenv("KEEPSAIL_CHANGE_ID", raising=False)
        disabled.touch()
        for path in paths:
            decision = hook_entry._decide(tool, path)
            assert decision.decision == "allow" and not decision.notice
        disabled.unlink()

    def check_public_record(*, disclosed: bool) -> None:
        raw = (repo.harness / "attestations/v4/delivery.jsonl").read_bytes()
        record = parse_v4_line(raw)
        assert record["schema_version"] == "attestation/v4"
        for marker in (user, email, tool, filename, str(tmp_path), tmp_path.as_posix()):
            assert json.dumps(marker, ensure_ascii=False)[1:-1] not in raw.decode("utf-8")
        assert [r["payload"] for r in rows(record, "gate_bypassed")] == [{}] * len(paths)
        events = [parse_event_line(line) for line in expand_snapshot(record["lifecycle"])]
        assert gate_bypass_disclosure(events) == {
            "bypassed": len(paths), "disclosed": int(disclosed),
            "undisclosed": 0 if disclosed else len(paths),
            "reasons": ["daemon was wedged"] if disclosed else [],
        }

    (repo.root / "product.txt").write_text("delivery\n", encoding="utf-8")
    repo.commit("implement delivery")
    repo.record("delivery", ["product.txt"])
    repo.ok("done", "delivery")
    repo.code_review("delivery", OLD_PROCESS, policy)
    repo.attest("delivery")
    check_public_record(disclosed=False)
    code, envelope = verdict(repo, repo.base)
    assert code == 2 and "without disclosure" in messages(envelope), envelope
    git(repo.root, "rm", "-q", ".harness/attestations/v4/delivery.jsonl")
    repo.commit("withdraw the record")
    disclosed = repo.cli("attest", "write", "delivery", "--disclose-gate-bypass",
                         "daemon was wedged")
    assert disclosed.exit_code == 0, (disclosed.output, repr(disclosed.exception))
    check_public_record(disclosed=True)
    repo.commit("retain the disclosed record")
    result = repo.cli("attest", "verify", "--base", repo.base, "--head", "HEAD")
    assert result.exit_code == 0, result.output
    assert "daemon was wedged" in result.output


def test_skipped_review_without_override_blocks(tmp_path):
    repo, _ = situation_b(tmp_path)

    def skipped(record):
        for row in rows(record, "code_review_passed"):
            row["payload"]["skipped"] = True
    retain_tampered(repo, skipped)
    code, envelope = verdict(repo, repo.base)
    assert code == 2, envelope


@pytest.mark.parametrize("path", [".harness/attestations/delivery.jsonl",
                                  ".harness/attestations/v2/delivery.jsonl",
                                  ".harness/attestations/v3/delivery.jsonl"])
def test_adding_an_old_format_file_blocks(tmp_path, path):
    repo, _ = situation_b(tmp_path)
    (repo.root / path).parent.mkdir(parents=True, exist_ok=True)
    (repo.root / path).write_text("{}\n", encoding="utf-8")
    repo.commit("an old-format record")
    code, envelope = verdict(repo, repo.base)
    assert code == 2 and f"old-format attestation {path} (A)" in messages(envelope), envelope
    assert OLD_FORMAT_MESSAGE in messages(envelope)


def test_untouched_old_format_files_are_ignored(tmp_path):
    policy = v1_policy()
    repo = PolicyRepo(tmp_path / "repo", policy, extra={
        ".harness/attestations/history.jsonl": "{}\n",
        ".harness/attestations/v3/history.jsonl": "{}\n"})
    deliver(repo, "delivery", OLD_PROCESS, policy, code_review=True)
    code, envelope = verdict(repo, repo.base)
    assert code == 0, envelope


def test_modifying_a_retained_v4_record_blocks(tmp_path):
    repo, _ = situation_b(tmp_path)
    repo.advance_main(git(repo.root, "rev-parse", "HEAD"))
    merged = git(repo.root, "rev-parse", "main")
    path = repo.harness / "attestations/v4/delivery.jsonl"
    path.write_bytes(path.read_bytes() + b"\n")
    repo.commit("rewrite a merged record")
    code, envelope = verdict(repo, merged)
    assert code == 2 and "only newly-ADDED" in messages(envelope), envelope


def test_a_moved_trusted_base_needs_a_new_record(tmp_path):
    repo, _ = situation_b(tmp_path)
    git(repo.root, "switch", "-q", "main")
    (repo.root / "elsewhere.txt").write_text("another merge\n", encoding="utf-8")
    moved = repo.commit("another Change merged")
    git(repo.root, "switch", "-q", "candidate")
    code, envelope = verdict(repo, moved)
    assert code == 2 and "trusted base" in messages(envelope), envelope


def test_situation_a_required_check_change_needs_the_owner_acceptance(tmp_path):
    """Plan C2.1: without an enabled policy at the trusted base, a Change to the
    required checks still needs its RISK-BOUNDARY declaration and the owner's
    acceptance, recomputed against that base, in attest write and the gate."""
    from copy import deepcopy

    from tests.integration.lifecycle.policy_repo import VERIFICATION

    policy = v1_policy()
    repo, _ = PolicyRepo.approved(tmp_path / "repo", policy, "delivery", OLD_PROCESS,
                                  risk_boundary="Add a required lint check")
    added = deepcopy(VERIFICATION)
    added["checks"].append({"id": "lint", "command": VERIFICATION["checks"][0]["command"]})
    repo.write_verification(added)
    (repo.root / "product.txt").write_text("delivery\n", encoding="utf-8")
    repo.commit("implement delivery and add a required check")
    repo.ok("policy", "accept", "delivery")  # recorded against the enabled v1 base
    repo.record("delivery", ["product.txt", ".harness/verification.yaml"])
    repo.ok("done", "delivery")
    repo.code_review("delivery", OLD_PROCESS, policy)
    repo.ok("verify", "delivery")
    git(repo.root, "switch", "-q", "main")
    repo.write_policy(None)
    removed = repo.commit("a separate Change removed the recognition policy and merged")
    git(repo.root, "switch", "-q", "candidate")
    # The acceptance recorded against the v1 base does not match the boundary
    # recomputed against the trusted base, which has no policy.
    stale = repo.cli("attest", "write", "delivery")
    assert stale.exit_code != 0 and "policy accept" in stale.output, stale.output
    accepted = json.loads(repo.ok("--json", "policy", "accept", "delivery").output)["data"]
    assert accepted["acceptance"]["predecessor_policy_digest"] is None
    assert "required check added: user/lint" in accepted["labels"]
    repo.ok("attest", "write", "delivery")
    path = repo.harness / "attestations/v4/delivery.jsonl"
    record = parse_v4_line(path.read_bytes())
    assert record["policy"] == {"version": None, "policy_digest": None}
    assert record["authorization"]["acceptance"] == accepted["acceptance"]
    repo.commit("retain the delivery record")
    code, envelope = verdict(repo, removed)
    assert code == 0, envelope
    assert envelope["data"]["delivery_decisions"]["delivery"]["risk_boundary"] is not None
    retain_tampered(repo, lambda r: r.update(authorization=None))
    code, envelope = verdict(repo, removed)
    assert code == 2 and "policy acceptance" in messages(envelope), envelope


def test_disclosing_attest_write_decides_on_the_value_it_appended(tmp_path):
    from tests.one_view import one_view

    policy = v1_policy()
    repo, _ = PolicyRepo.approved(tmp_path / "repo", policy, "delivery", OLD_PROCESS)
    changes.emit(repo.root, Event(
        event_id=new_event_id(), type="gate_bypassed", change_id="delivery",
        timestamp=utc_now_iso(), actor=Actor(type="sensor", identifier="gate"),
        framework="plain", payload={"tool": "Edit", "file": "product.txt"}))
    (repo.root / "product.txt").write_text("delivery\n", encoding="utf-8")
    repo.commit("implement delivery")
    repo.record("delivery", ["product.txt"])
    repo.ok("done", "delivery")
    repo.code_review("delivery", OLD_PROCESS, policy)
    repo.attest("delivery")  # records the check conclusions, as in the test above
    git(repo.root, "rm", "-q", ".harness/attestations/v4/delivery.jsonl")
    repo.commit("withdraw the record")
    with one_view("delivery") as seen:
        disclosed = repo.cli("attest", "write", "delivery", "--disclose-gate-bypass",
                             "daemon was wedged")
    assert disclosed.exit_code == 0, (disclosed.output, repr(disclosed.exception))
    # One read; the record is decided on it, and the disclosure is appended only to it.
    assert seen == ["read", "lock"], seen
