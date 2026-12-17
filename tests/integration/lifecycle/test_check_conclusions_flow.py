"""Required-check conclusions end to end (plan C2/C3): local verify, CI import, gate.

Real Git and the real CLI in-process; the GitHub API is the only fake (`gh.api_pages`).
"""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

from keepsail.core.review_verdict import read_change_events
from keepsail.engineering import gh
from tests.change_logs import value
from tests.integration.lifecycle.policy_repo import (
    OWNER_PROCESS,
    VERIFICATION,
    PolicyRepo,
    git,
    v2_policy,
)

WORKFLOW = ".github/workflows/test.yml"
CI_VERIFICATION = deepcopy(VERIFICATION)
CI_VERIFICATION["checks"].append(
    {"id": "tests", "source": {"ci": {"workflow": WORKFLOW, "jobs": ["pytest"]}}})


class Calls(list[str]):
    """The API paths requested, and the directory gh ran in for each."""

    def __init__(self) -> None:
        super().__init__()
        self.cwds: list[Any] = []


def fake_github(monkeypatch: pytest.MonkeyPatch, commit: str, conclusion: str | None, *,
                workflow: str = WORKFLOW, status: str = "completed") -> Calls:
    calls = Calls()
    cwds = calls.cwds

    def pages(path: str, *, cwd: Any = None) -> list[dict[str, Any]]:
        calls.append(path)
        cwds.append(cwd)
        if path == "repos/{owner}/{repo}":
            return [{"full_name": "owner/repo"}]
        assert path.startswith("repos/owner/repo/"), path
        if "/check-runs" in path:
            return [{"check_runs": [{"id": 11, "name": "pytest", "head_sha": commit,
                                     "status": status, "conclusion": conclusion,
                                     "html_url": "https://github.example/run/11",
                                     "check_suite": {"id": 5}}]}]
        return [{"workflow_runs": [{"id": 90, "path": f"{workflow}@refs/heads/candidate",
                                    "head_sha": commit, "check_suite_id": 5}]}]

    monkeypatch.setattr(gh, "api_pages", pages)
    return calls


def states(repo: PolicyRepo, change: str) -> dict[str, str]:
    data = json.loads(repo.ok("--json", "status", change).output)["data"]
    rows = data["changes"][0]["required_check_states"]["checks"]
    return {row["id"]: row["state"] for row in rows}


def last_conclusions(repo: PolicyRepo, change: str) -> dict[str, Any]:
    events = read_change_events(value(repo.root, change), change)
    return next(event.payload["check_conclusions"] for event in reversed(events)
                if "check_conclusions" in event.payload)


def delivered(tmp_path: Path) -> tuple[PolicyRepo, str]:
    """A Change frozen by done, without any check conclusion yet."""
    return PolicyRepo.prepared(tmp_path / "repo", "checks-delivered", _build_delivered)


def _build_delivered(root: Path) -> tuple[PolicyRepo, str]:
    policy = v2_policy(plan=OWNER_PROCESS, code_review="off", verification=CI_VERIFICATION)
    repo, _ = PolicyRepo.approved(root, policy, "feature", OWNER_PROCESS,
                                  verification=CI_VERIFICATION, extra={WORKFLOW: "on: push\n"})
    (repo.root / "feature.txt").write_text("feature\n", encoding="utf-8")
    head = repo.commit("implement the feature")
    repo.record("feature", ["feature.txt"])
    repo.ok("done", "feature")
    return repo, head


def test_local_and_ci_conclusions_reach_the_gate(tmp_path, monkeypatch):
    repo, head = delivered(tmp_path)
    assert states(repo, "feature") == {"fixture": "not checked", "tests": "not checked"}
    refused = repo.cli("attest", "write", "feature")
    assert refused.exit_code != 0 and "no check conclusions recorded" in refused.output

    verified = repo.cli("verify", "feature")
    assert verified.exit_code == 0, verified.output
    assert "comes from CI" in verified.output and "checks import" in verified.output
    assert states(repo, "feature") == {"fixture": "passed", "tests": "not checked"}
    refused = repo.cli("attest", "write", "feature")
    assert refused.exit_code != 0 and "user/tests has no conclusion" in refused.output

    calls = fake_github(monkeypatch, head, "success")
    imported = repo.cli("checks", "import", "feature")
    assert imported.exit_code == 0, imported.output
    assert any(f"commits/{head}/check-runs" in call for call in calls)
    assert any(f"actions/runs?head_sha={head}" in call for call in calls)
    conclusions = last_conclusions(repo, "feature")
    records = {row["id"]: row for row in conclusions["records"]}
    assert records["tests"]["origin"] == "ci" and records["tests"]["status"] == "pass"
    assert records["tests"]["ci"]["jobs"][0]["run_id"] == 11
    assert records["fixture"]["reused_from"] is not None  # carried, not rerun
    assert states(repo, "feature") == {"fixture": "passed", "tests": "passed"}

    record = repo.attest("feature")  # verify again: CI record carried forward, local reused
    assert {row["id"] for row in last_conclusions(repo, "feature")["records"]} == {
        "fixture", "tests"}
    assert record["schema_version"] == "attestation/v4"
    assert {row["id"] for row in record["check_conclusions"]["records"]} == {"fixture", "tests"}
    gate = repo.verify(repo.base)
    assert gate.exit_code == 0, gate.output


@pytest.mark.parametrize(("conclusion", "status", "workflow", "state"), [
    ("failure", "completed", WORKFLOW, "failed"),
    ("cancelled", "completed", WORKFLOW, "failed"),
    ("skipped", "completed", WORKFLOW, "failed"),
    (None, "in_progress", WORKFLOW, "no conclusion"),
    ("success", "completed", ".github/workflows/other.yml", "no conclusion"),
])
def test_a_ci_check_that_did_not_pass_is_recorded_and_blocks(
        tmp_path, monkeypatch, conclusion, status, workflow, state):
    repo, head = delivered(tmp_path)
    fake_github(monkeypatch, head, conclusion, status=status, workflow=workflow)
    imported = repo.cli("checks", "import", "feature")
    assert imported.exit_code == 2, imported.output
    events = read_change_events(value(repo.root, "feature"), "feature")
    assert events[-1].type == "verification_failed"
    assert states(repo, "feature")["tests"] == state
    repo.ok("verify", "feature")
    refused = repo.cli("attest", "write", "feature")
    assert refused.exit_code != 0 and "user/tests did not pass" in refused.output


def test_import_reads_the_workspace_repository_and_records_it(tmp_path, monkeypatch):
    repo, head = delivered(tmp_path)
    elsewhere = tmp_path / "another-checkout"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)  # gh must not resolve the repository from here
    calls = fake_github(monkeypatch, head, "success")
    imported = repo.cli("checks", "import", "feature")
    assert imported.exit_code == 0, imported.output
    assert calls[0] == "repos/{owner}/{repo}"
    assert calls.cwds and all(cwd == repo.root for cwd in calls.cwds)
    records = {row["id"]: row for row in last_conclusions(repo, "feature")["records"]}
    assert records["tests"]["evidence"]["repository"] == "owner/repo"


def test_import_refuses_a_commit_with_other_product_content(tmp_path, monkeypatch):
    repo, _ = delivered(tmp_path)
    calls = fake_github(monkeypatch, repo.base, "success")
    refused = repo.cli("checks", "import", "feature", "--commit", repo.base)
    assert refused.exit_code == 2 and "different product content" in refused.output
    assert calls == []


def test_verify_refuses_a_dirty_worktree(tmp_path):
    repo, _ = delivered(tmp_path)
    (repo.root / "feature.txt").write_text("edited\n", encoding="utf-8")
    refused = repo.cli("verify", "feature")
    assert refused.exit_code != 0 and "uncommitted product changes" in refused.output
    assert states(repo, "feature")["fixture"] == "not checked"


@pytest.mark.parametrize("accepted", [False, True])
def test_a_changed_workflow_needs_the_owners_explicit_acceptance(tmp_path, monkeypatch, accepted):
    policy = v2_policy(plan=OWNER_PROCESS, code_review="off", verification=CI_VERIFICATION)
    repo, _ = PolicyRepo.approved(tmp_path / "repo", policy, "workflow", OWNER_PROCESS,
                                  risk_boundary="Run tests on pull requests",
                                  verification=CI_VERIFICATION, extra={WORKFLOW: "on: push\n"})
    (repo.root / WORKFLOW).write_text("on: [push, pull_request]\n", encoding="utf-8")
    head = repo.commit("change the CI workflow")
    repo.record("workflow", [WORKFLOW])
    blocked = repo.cli("done", "workflow")
    assert blocked.exit_code == 2 and "policy accept" in blocked.output, blocked.output
    args = ["--json", "policy", "accept", "workflow"]
    if accepted:
        args.append("--accept-candidate-workflows")
    payload = json.loads(repo.ok(*args).output)["data"]
    assert any(row["object"] == "workflows" for row in payload["acceptance"]["obligation_changes"])
    assert payload["acceptance"]["candidate_workflows_accepted"] is accepted
    repo.ok("done", "workflow")
    fake_github(monkeypatch, head, "success")
    repo.ok("checks", "import", "workflow")
    if not accepted:
        repo.ok("verify", "workflow")
        refused = repo.cli("attest", "write", "workflow")
        assert refused.exit_code != 0 and "accept-candidate-workflows" in refused.output
        return
    repo.attest("workflow")
    gate = repo.verify(repo.base)
    assert gate.exit_code == 0, gate.output


def test_a_verification_yaml_change_outside_the_contract_needs_the_owners_acceptance(
        tmp_path, monkeypatch):
    """Plan C2.1: any byte change of .harness/verification.yaml is a risk-boundary
    change, also when the normalized required-check contract is unchanged."""
    policy = v2_policy(plan=OWNER_PROCESS, code_review="off", verification=CI_VERIFICATION)
    repo, _ = PolicyRepo.approved(tmp_path / "repo", policy, "config", OWNER_PROCESS,
                                  risk_boundary="Annotate the verification config",
                                  verification=CI_VERIFICATION, extra={WORKFLOW: "on: push\n"})
    config = repo.root / ".harness/verification.yaml"
    config.write_text(config.read_text(encoding="utf-8") + "# owner notes\n", encoding="utf-8")
    head = repo.commit("annotate verification.yaml")
    repo.record("config", [".harness/verification.yaml"])
    blocked = repo.cli("done", "config")
    assert blocked.exit_code == 2 and "policy accept" in blocked.output, blocked.output
    payload = json.loads(repo.ok("--json", "policy", "accept", "config").output)["data"]
    rows = payload["acceptance"]["obligation_changes"]
    assert [(row["object"], row["direction"]) for row in rows] == [("files", "changed")]
    assert payload["acceptance"]["predecessor_checks_digest"] == (
        payload["acceptance"]["target_checks_digest"])
    assert "candidate_workflows_accepted" not in payload["acceptance"]
    repo.ok("done", "config")
    repo.ok("verify", "config")
    fake_github(monkeypatch, head, "success")
    repo.ok("checks", "import", "config")
    record = repo.attest("config")
    assert record["authorization"]["acceptance"]["obligation_changes"] == rows
    gate = repo.verify(repo.base)
    assert gate.exit_code == 0, gate.output


def test_accepting_candidate_workflows_without_a_workflow_change_is_refused(tmp_path):
    policy = v2_policy(plan=OWNER_PROCESS, code_review="off", verification=CI_VERIFICATION)
    repo, _ = PolicyRepo.approved(tmp_path / "repo", policy, "checks", OWNER_PROCESS,
                                  risk_boundary="Require code review",
                                  verification=CI_VERIFICATION, extra={WORKFLOW: "on: push\n"})
    repo.write_policy(v2_policy(plan=OWNER_PROCESS, code_review="full",
                                verification=CI_VERIFICATION))
    repo.commit("require code review")
    refused = repo.cli("policy", "accept", "checks", "--accept-candidate-workflows")
    assert refused.exit_code == 2 and "workflow" in refused.output, refused.output


def test_done_after_a_rejection_freezes_the_corrected_candidate(tmp_path):
    policy = v2_policy(plan=OWNER_PROCESS, code_review="full", verification=CI_VERIFICATION)
    repo, _ = PolicyRepo.approved(tmp_path / "repo", policy, "fix", OWNER_PROCESS,
                                  verification=CI_VERIFICATION, extra={WORKFLOW: "on: push\n"})
    (repo.root / "feature.txt").write_text("first\n", encoding="utf-8")
    repo.commit("first attempt")
    repo.record("fix", ["feature.txt"])
    repo.ok("done", "fix")
    first = repo.state("fix").current_code_subject["subject_id"]
    repo.ok("review", "import", "fix", "--evidence", "-", data=repo.evidence(
        "fix", "code", first, OWNER_PROCESS, policy, evidence_id="reject", decision="reject"))
    assert repo.state("fix").current_state == "CODE_REVIEW_REJECTED"
    unchanged = repo.cli("done", "fix")
    assert unchanged.exit_code == 2 and "rejected" in unchanged.output
    (repo.root / "feature.txt").write_text("second\n", encoding="utf-8")
    repo.commit("corrected attempt")
    repo.record("fix", ["feature.txt"])
    repo.ok("done", "fix")
    state = repo.state("fix")
    assert state.current_state == "AWAITING_CODE_REVIEW"
    assert state.current_code_subject["subject_id"] != first
    assert git(repo.root, "rev-parse", "HEAD") == state.current_code_subject["head"]
