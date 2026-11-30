"""Review evidence without a retained original delivers end to end (#144)."""

from keepsail.core.paths import events_path
from keepsail.core.review_verdict import read_change_events
from tests.integration.lifecycle.policy_repo import OWNER_PROCESS, PolicyRepo, v2_policy


def test_plan_and_code_evidence_without_original_deliver_and_verify(tmp_path):
    policy = v2_policy(plan=OWNER_PROCESS, code_review="full")
    repo = PolicyRepo(tmp_path / "repo", policy)
    repo.approve("plain", OWNER_PROCESS, policy, original=False)
    assert repo.state("plain").current_state == "IMPLEMENTATION_IN_PROGRESS"
    (repo.root / "feature.txt").write_text("feature\n", encoding="utf-8")
    repo.commit("feature")
    repo.record("plain", ["feature.txt"])
    repo.ok("done", "plain")
    repo.code_review("plain", OWNER_PROCESS, policy, original=False)
    assert repo.state("plain").current_state == "READY_TO_MERGE"
    imported = [e.payload["evidence"] for e in read_change_events(events_path(repo.root), "plain")
                if e.type == "review_evidence_imported"]
    assert {item["kind"] for item in imported} == {"plan", "code"}
    assert all("original_evidence" not in item for item in imported)
    repo.attest("plain")
    verified = repo.verify(repo.base)
    assert verified.exit_code == 0, verified.output
