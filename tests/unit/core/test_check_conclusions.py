"""Check conclusions (plan C2): records, CI fact mapping and offline gate verification."""
from __future__ import annotations

import copy
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from keepsail.core.canonical_record import ApprovalError, digest_record
from keepsail.core.check_conclusions import (
    check_states,
    ci_job_facts,
    ci_record,
    combined_status,
    job_status,
    latest_conclusions,
    local_record,
    make_conclusions,
    product_tree,
    require_clean_worktree,
    retained_ci_runs,
    reusable_records,
    verify_check_conclusions,
)
from keepsail.core.events import Actor, Event
from keepsail.core.git_objects import optional_blob_id
from keepsail.core.verification_config import (
    VerificationConfigError,
    parse_verification_config,
    required_check_contract,
)

WORKFLOW = ".github/workflows/test.yml"
CONFIG = f"""\
layers:
  baseline: {{ enabled: false }}
  framework_adapter: {{ enabled: false }}
  user_checks: {{ enabled: true }}
checks:
  - id: lint
    command: [python, -c, pass]
  - id: tests
    source: {{ci: {{workflow: {WORKFLOW}, jobs: [pytest, mypy]}}}}
"""


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True,
                          text=True, encoding="utf-8").stdout.strip()


def commit_all(root: Path, message: str) -> str:
    git(root, "add", "-A")
    git(root, "commit", "-qm", message)
    return git(root, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> dict[str, Any]:
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "t@example.com")
    git(tmp_path, "config", "user.name", "t")
    (tmp_path / ".github/workflows").mkdir(parents=True)
    (tmp_path / WORKFLOW).write_text("on: push\n", encoding="utf-8")
    (tmp_path / ".harness").mkdir()
    (tmp_path / ".harness/verification.yaml").write_text(CONFIG, encoding="utf-8")
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    base = commit_all(tmp_path, "base")
    (tmp_path / "app.py").write_text("x = 2\n", encoding="utf-8")
    head = commit_all(tmp_path, "candidate")
    contract = required_check_contract(parse_verification_config(CONFIG))
    rows = {row["id"]: row for row in contract["checks"]}
    return {"root": tmp_path, "base": base, "head": head, "contract": contract, "rows": rows}


def runs_for(commit: str, *, conclusions: dict[str, str | None], workflow: str = WORKFLOW,
             suite: int = 7, status: str = "completed") -> tuple[list[dict], list[dict]]:
    check_runs = [{"id": 100 + index, "name": name, "head_sha": commit, "status": status,
                   "conclusion": value, "html_url": f"https://ci/{name}",
                   "check_suite": {"id": suite}}
                  for index, (name, value) in enumerate(conclusions.items())]
    workflow_runs = [{"id": 900 + suite, "path": f"{workflow}@refs/heads/x", "head_sha": commit,
                      "check_suite_id": suite}]
    return check_runs, workflow_runs


def lint_record(repo: dict[str, Any], *, status: str = "pass", exit_code: int = 0,
                commit: str | None = None) -> dict:
    return local_record(source=repo["rows"]["lint"]["source"], check_id="lint",
                        checked_commit=commit or repo["head"],
                        definition_digest=repo["rows"]["lint"]["definition_digest"],
                        result={"id": "lint", "status": status, "exit_code": exit_code,
                                "duration_ms": 3, "must_pass": True, "output_digest": None})


def ci_tests_record(repo: dict[str, Any], commit: str, *, conclusions: dict | None = None,
                 runs: tuple[list[dict], list[dict]] | None = None) -> dict:
    check_runs, workflow_runs = runs or runs_for(
        commit, conclusions=conclusions or {"pytest": "success", "mypy": "success"})
    return ci_record(source=repo["rows"]["tests"]["source"], check_id="tests",
                     definition=repo["rows"]["tests"], checked_commit=commit,
                     workflow_blob=optional_blob_id(repo["root"], commit, WORKFLOW),
                     check_runs=check_runs, workflow_runs=workflow_runs,
                     repository="owner/repo")


def conclusions(repo: dict[str, Any], records: list[dict], commit: str | None = None) -> dict:
    commit = commit or repo["head"]
    return make_conclusions(checked_commit=commit, tree=product_tree(repo["root"], commit),
                            trusted_base=repo["base"], contract=repo["contract"],
                            builtin_version="keepsail-baseline/v1", records=records)


def verify(repo: dict[str, Any], value: object, *, head: str | None = None,
           acceptance: object = None) -> dict:
    return verify_check_conclusions(
        repo["root"], value, trusted_base=repo["base"], head=head or repo["head"],
        required_contract=repo["contract"], builtin_version="keepsail-baseline/v1",
        risk_acceptance=acceptance)


# --------------------------------------------------------------------------- #
# Source parsing
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("source", [
    "remote", "{ci: {workflow: /abs/test.yml, jobs: [a]}}", "{ci: {workflow: a.yml, jobs: []}}",
    "{ci: {workflow: a.yml, jobs: [a, a]}}", "{ci: {workflow: a.yml, jobs: ['']}}",
    "{ci: {workflow: ../a.yml, jobs: [a]}}", "{ci: {workflow: a.yml, jobs: [a], extra: 1}}",
    "{ci: {workflow: a.yml}}", "{local: true}",
])
def test_ci_source_parsing_is_strict(source: str) -> None:
    text = CONFIG.replace(f"{{ci: {{workflow: {WORKFLOW}, jobs: [pytest, mypy]}}}}", source)
    with pytest.raises(VerificationConfigError):
        parse_verification_config(text)


@pytest.mark.parametrize("field", ["command: [x]", "timeout_seconds: 5", "shell: sh",
                                   "env: {A: b}", "workdir: sub", "capture: both"])
def test_ci_check_has_no_local_execution_fields(field: str) -> None:
    with pytest.raises(VerificationConfigError):
        parse_verification_config(CONFIG + f"    {field}\n")


def test_ci_row_in_the_required_contract(repo: dict[str, Any]) -> None:
    row = repo["rows"]["tests"]
    assert row["ci"] == {"workflow": WORKFLOW, "jobs": ["pytest", "mypy"]}
    assert "command" not in row and row["definition_digest"]


# --------------------------------------------------------------------------- #
# Product tree and worktree
# --------------------------------------------------------------------------- #
def test_product_tree_ignores_attestation_paths(repo: dict[str, Any]) -> None:
    root = repo["root"]
    before = product_tree(root, repo["head"])
    (root / ".harness/attestations").mkdir()
    (root / ".harness/attestations/c.jsonl").write_text("{}\n", encoding="utf-8")
    attested = commit_all(root, "attest")
    assert product_tree(root, attested) == before
    (root / "app.py").write_text("x = 3\n", encoding="utf-8")
    assert product_tree(root, commit_all(root, "edit")) != before


def test_clean_worktree_refuses_product_changes(repo: dict[str, Any]) -> None:
    root = repo["root"]
    require_clean_worktree(root)
    (root / ".harness/attestations").mkdir()
    (root / ".harness/attestations/c.jsonl").write_text("{}\n", encoding="utf-8")
    require_clean_worktree(root)  # evidence, not product
    (root / "new.py").write_text("y = 1\n", encoding="utf-8")
    with pytest.raises(ApprovalError, match=r"uncommitted product changes .new\.py"):
        require_clean_worktree(root)


@pytest.mark.parametrize("staged", ["rename", "copy"])
def test_clean_worktree_sees_a_product_file_moved_to_an_attestation_path(
        repo: dict[str, Any], staged: str) -> None:
    root = repo["root"]
    (root / ".harness/attestations/v4").mkdir(parents=True)
    target = ".harness/attestations/v4/x.jsonl"
    if staged == "rename":
        git(root, "mv", "app.py", target)
        with pytest.raises(ApprovalError, match=r"uncommitted product changes .app\.py"):
            require_clean_worktree(root)
    else:
        (root / target).write_text("x = 2\n", encoding="utf-8")
        git(root, "add", target)
        require_clean_worktree(root)  # app.py is unchanged; only evidence was added


def test_clean_worktree_ignores_only_untracked_runtime_paths(repo: dict[str, Any]) -> None:
    root = repo["root"]
    (root / ".harness/scratch/c").mkdir(parents=True)
    (root / ".harness/scratch/c/notes.md").write_text("n\n", encoding="utf-8")
    require_clean_worktree(root)  # untracked runtime file: not product content
    (root / ".codex").mkdir()
    (root / ".codex/hooks.json").write_text("{}\n", encoding="utf-8")
    git(root, "add", "-f", ".codex/hooks.json")
    git(root, "commit", "-qm", "track a runtime path")
    require_clean_worktree(root)
    (root / ".codex/hooks.json").write_text('{"changed": true}\n', encoding="utf-8")
    with pytest.raises(ApprovalError, match=r"uncommitted product changes .\.codex/hooks\.json"):
        require_clean_worktree(root)


# --------------------------------------------------------------------------- #
# CI fact mapping
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(("status", "conclusion", "expected"), [
    ("completed", "success", "pass"), ("completed", "failure", "fail"),
    ("completed", "startup_failure", "fail"), ("completed", "timed_out", "timeout"),
    ("completed", "cancelled", "cancelled"), ("completed", "skipped", "skipped"),
    ("completed", "neutral", "skipped"), ("completed", "action_required", "no_conclusion"),
    ("completed", "stale", "no_conclusion"), ("in_progress", None, "no_conclusion"),
    ("queued", None, "no_conclusion"),
])
def test_job_status_mapping(status: str, conclusion: str | None, expected: str) -> None:
    check_runs, workflow_runs = runs_for("c" * 40, conclusions={"pytest": conclusion},
                                         status=status)
    job = ci_job_facts(check_runs, workflow_runs, workflow=WORKFLOW, job="pytest",
                       commit="c" * 40)
    assert job_status(job) == expected


def test_absent_job_and_same_named_job_of_another_workflow_have_no_conclusion() -> None:
    commit = "c" * 40
    other = runs_for(commit, conclusions={"pytest": "success"},
                     workflow=".github/workflows/other.yml")
    job = ci_job_facts(*other, workflow=WORKFLOW, job="pytest", commit=commit)
    assert job["run_id"] is None and job_status(job) == "no_conclusion"
    wrong_sha = runs_for("d" * 40, conclusions={"pytest": "success"})
    assert job_status(ci_job_facts(*wrong_sha, workflow=WORKFLOW, job="pytest",
                                   commit=commit)) == "no_conclusion"


def test_latest_run_of_a_job_wins() -> None:
    commit = "c" * 40
    check_runs, workflow_runs = runs_for(commit, conclusions={"pytest": "failure"})
    check_runs.append({**check_runs[0], "id": 999, "conclusion": "success"})
    job = ci_job_facts(check_runs, workflow_runs, workflow=WORKFLOW, job="pytest", commit=commit)
    assert job["run_id"] == 999 and job_status(job) == "pass"


# --------------------------------------------------------------------------- #
# What a CI record retains (#186)
# --------------------------------------------------------------------------- #
PERSON = {"name": "Octo Author", "email": "octo.author@example.com",
          "date": "2026-12-20T00:00:00Z"}
ACCOUNT = {"login": "octo-login", "id": 4242, "avatar_url": "https://avatars.example/u/4242",
           "url": "https://api.example/users/octo-login"}
PERSONAL = ("octo.author@example.com", "Octo Author", "octo-login", "avatars.example",
            "api.example", "C:/Users/octo", "octo-branch")


def host_runs(commit: str, *, html_url: bool = True) -> tuple[list[dict], list[dict]]:
    """Runs shaped like the host's: personal data in fields verification does not read,
    in the producer-supplied details_url, in the ref and in runs it cannot use."""
    check_runs, workflow_runs = runs_for(commit, conclusions={"pytest": "success",
                                                             "mypy": "success"})
    for run in check_runs:
        run.update({"details_url": "https://ci.example/octo.author@example.com",
                    "external_id": "C:/Users/octo/run", "node_id": "CR_x",
                    "output": {"title": "Octo Author", "summary": "octo-login"},
                    "app": {"owner": ACCOUNT}, "check_suite": {"id": 7, "head_branch": "x",
                                                               "url": "https://api.example/s"}})
        if not html_url:
            del run["html_url"]
    check_runs.append({**check_runs[0], "id": 555, "name": "octo.author@example.com"})
    check_runs.append({**check_runs[0], "id": 556, "head_sha": "d" * 40})
    check_runs.append({**check_runs[0], "id": 50, "conclusion": "failure"})  # an older run
    workflow_runs[0].update({"path": f"{WORKFLOW}@refs/heads/octo-branch",
                             "head_branch": "octo-branch", "display_title": "Octo Author",
                             "actor": ACCOUNT, "triggering_actor": ACCOUNT,
                             "head_commit": {"id": commit, "message": "m",
                                             "author": PERSON, "committer": PERSON},
                             "repository": {"owner": ACCOUNT}, "head_repository": {}})
    workflow_runs.append({**workflow_runs[0], "id": 950, "check_suite_id": 8,
                          "path": ".github/workflows/octo-branch.yml"})
    # Same workflow and commit, but a suite with no listed job: it decides nothing.
    workflow_runs.append({**workflow_runs[0], "id": 960, "check_suite_id": 9})
    return check_runs, workflow_runs


def test_a_ci_record_retains_only_repository_content_and_host_identifiers(
        repo: dict[str, Any]) -> None:
    raw = host_runs(repo["head"])
    record = ci_tests_record(repo, repo["head"], runs=copy.deepcopy(raw))
    text = json.dumps(record)
    assert not [value for value in PERSONAL if value in text]
    evidence = record["evidence"]
    assert all(set(run) <= {"id", "name", "head_sha", "status", "conclusion", "html_url",
                            "check_suite"} and set(run["check_suite"]) == {"id"}
               for run in evidence["check_runs"])
    assert [run["id"] for run in evidence["check_runs"]] == [100, 101]  # one per listed job
    assert evidence["workflow_runs"] == [{"id": 907, "path": WORKFLOW,
                                          "head_sha": repo["head"], "check_suite_id": 7}]
    # The facts are those the host's complete runs give.
    assert record["ci"]["jobs"] == [
        ci_job_facts(*raw, workflow=WORKFLOW, job=name, commit=repo["head"])
        for name in ("pytest", "mypy")]
    verify(repo, conclusions(repo, [lint_record(repo), record]))


def test_a_run_without_html_url_keeps_no_producer_url(repo: dict[str, Any]) -> None:
    record = ci_tests_record(repo, repo["head"], runs=host_runs(repo["head"], html_url=False))
    assert "ci.example" not in json.dumps(record)
    assert [job["url"] for job in record["ci"]["jobs"]] == [None, None]
    verify(repo, conclusions(repo, [lint_record(repo), record]))


def test_retaining_is_idempotent() -> None:
    commit = "c" * 40
    once = retained_ci_runs(*host_runs(commit), workflow=WORKFLOW, jobs=["pytest", "mypy"],
                            commit=commit)
    assert retained_ci_runs(*once, workflow=WORKFLOW, jobs=["pytest", "mypy"],
                            commit=commit) == once


def raw_form_record(repo: dict[str, Any]) -> dict:
    """A CI record as imports before #186 wrote it: the host's runs retained whole."""
    record = ci_tests_record(repo, repo["head"])
    check_runs, workflow_runs = host_runs(repo["head"])
    body = {"repository": "owner/repo", "check_runs": check_runs, "workflow_runs": workflow_runs}
    return {**record, "evidence": {"digest": digest_record(body), **body}}


def test_a_record_that_retained_the_hosts_runs_whole_still_verifies(
        repo: dict[str, Any]) -> None:
    record = raw_form_record(repo)
    assert "octo.author@example.com" in json.dumps(record)
    verify(repo, conclusions(repo, [lint_record(repo), record]))


@pytest.mark.parametrize("form", ["retained", "raw"])
@pytest.mark.parametrize(("where", "key", "changed"), [
    ("check_runs", "conclusion", "failure"), ("check_runs", "html_url", "https://ci/other"),
    ("check_runs", "head_sha", "e" * 40), ("workflow_runs", "path", "other.yml"),
])
def test_a_retained_value_changed_afterwards_is_refused(
        repo: dict[str, Any], form: str, where: str, key: str, changed: str) -> None:
    record = (ci_tests_record(repo, repo["head"], runs=host_runs(repo["head"]))
              if form == "retained" else raw_form_record(repo))
    record["evidence"][where][0][key] = changed
    with pytest.raises(ApprovalError, match="retained evidence digest does not match"):
        verify(repo, conclusions(repo, [lint_record(repo), record]))


@pytest.mark.parametrize(("statuses", "expected"), [
    (["pass", "pass"], "pass"), (["pass", "skipped"], "skipped"),
    (["skipped", "fail", "cancelled"], "fail"), (["no_conclusion", "cancelled"], "cancelled"),
    (["timeout", "no_conclusion"], "timeout"), ([], "no_conclusion"),
])
def test_a_multi_job_check_takes_its_worst_job(statuses: list[str], expected: str) -> None:
    assert combined_status(statuses) == expected


# --------------------------------------------------------------------------- #
# Reading and reusing
# --------------------------------------------------------------------------- #
def _event(event_id: str, value: dict, kind: str = "verification_passed") -> Event:
    return Event(event_id=event_id, type=kind, change_id="c", timestamp="",
                 actor=Actor("agent", "t"), framework="plain",
                 payload={"check_conclusions": value})


def test_latest_and_reusable_records_follow_the_product_tree(repo: dict[str, Any]) -> None:
    passing = conclusions(repo, [lint_record(repo), ci_tests_record(repo, repo["head"])])
    failing = conclusions(repo, [lint_record(repo, status="fail", exit_code=1)])
    events = [_event("E1", passing), _event("E2", failing, "verification_failed")]
    tree = product_tree(repo["root"], repo["head"])
    assert latest_conclusions(events, tree)[0].event_id == "E2"
    assert latest_conclusions(events, "sha256:other") is None
    # A later failure on the same tree and definition cancels the earlier pass.
    assert reusable_records(events, tree, origin="local") == {}
    local = reusable_records(events[::-1], tree, origin="local")
    assert [record["reused_from"] for record in local.values()] == ["E1"]
    ci = reusable_records(events, tree, origin="ci")
    assert [record["id"] for record in ci.values()] == ["tests"]
    assert reusable_records(events, "sha256:other", origin="local") == {}


def test_check_states_lists_each_required_check(repo: dict[str, Any]) -> None:
    value = conclusions(repo, [lint_record(repo, status="timeout", exit_code=124),
                               ci_tests_record(repo, repo["head"],
                                            conclusions={"pytest": "success", "mypy": None})])
    states = {row["id"]: row for row in check_states(value, repo["contract"],
                                                     "keepsail-baseline/v1")}
    assert states["lint"]["state"] == "failed" and states["lint"]["status"] == "timeout"
    assert states["tests"]["state"] == "no conclusion"
    assert {row["state"] for row in check_states(None, repo["contract"],
                                                 "keepsail-baseline/v1")} == {"not checked"}


# --------------------------------------------------------------------------- #
# Offline gate verification
# --------------------------------------------------------------------------- #
def test_passing_conclusions_verify(repo: dict[str, Any]) -> None:
    value = conclusions(repo, [lint_record(repo), ci_tests_record(repo, repo["head"])])
    result = verify(repo, value)
    assert result["required_total_checks"] == 2 and result["candidate_workflows"] == []


def test_an_attestation_only_commit_keeps_the_conclusions(repo: dict[str, Any]) -> None:
    value = conclusions(repo, [lint_record(repo), ci_tests_record(repo, repo["head"])])
    root = repo["root"]
    (root / ".harness/attestations").mkdir()
    (root / ".harness/attestations/c.jsonl").write_text("{}\n", encoding="utf-8")
    verify(repo, value, head=commit_all(root, "attest"))


def _mutate(repo: dict[str, Any], case: str) -> tuple[object, str | None]:
    lint, tests = lint_record(repo), ci_tests_record(repo, repo["head"])
    head = None
    if case == "none":
        return None, None
    if case == "missing":
        return conclusions(repo, [lint]), None
    if case == "failed-local":
        return conclusions(repo, [lint_record(repo, status="fail", exit_code=1), tests]), None
    if case == "failed-ci":
        return conclusions(repo, [lint, ci_tests_record(
            repo, repo["head"], conclusions={"pytest": "success", "mypy": "failure"})]), None
    if case == "wrong-definition":
        lint["definition_digest"] = "f" * 64
    if case == "wrong-origin":
        lint["origin"], lint["ci"], lint["exit_code"] = "ci", tests["ci"], None
        lint["evidence"] = tests["evidence"]
    if case == "wrong-workflow-blob":
        tests["ci"]["workflow_blob"] = "0" * 40
    if case == "evidence-digest":
        lint["evidence"]["result"]["duration_ms"] = 99
    if case == "evidence-disagrees-local":
        lint["exit_code"] = 0
        lint["evidence"] = local_record(
            source=lint["source"], check_id="lint", definition_digest=lint["definition_digest"],
            checked_commit=repo["head"],
            result={"id": "lint", "status": "fail", "exit_code": 1, "duration_ms": 3,
                    "must_pass": True, "output_digest": None})["evidence"]
    if case == "evidence-disagrees-ci":
        failed = ci_tests_record(repo, repo["head"],
                              conclusions={"pytest": "failure", "mypy": "success"})
        tests["evidence"] = failed["evidence"]
    if case == "tree-mismatch":
        (repo["root"] / "app.py").write_text("x = 9\n", encoding="utf-8")
        head = commit_all(repo["root"], "later edit")
    return conclusions(repo, [lint, tests]), head


@pytest.mark.parametrize(("case", "message"), [
    ("none", "no check conclusions recorded"),
    ("missing", "required check user/tests has no conclusion"),
    ("failed-local", "required check user/lint did not pass .fail."),
    ("failed-ci", "required check user/tests did not pass .fail."),
    ("wrong-definition", "different source or definition"),
    ("wrong-origin", "different source or definition"),
    ("wrong-workflow-blob", "recorded workflow blob"),
    ("evidence-digest", "retained evidence digest does not match"),
    ("evidence-disagrees-local", "retained runner result disagrees"),
    ("evidence-disagrees-ci", "CI facts parsed from the retained evidence"),
    ("tree-mismatch", "different product content than the merged head"),
])
def test_gate_refuses_and_names_the_check(repo: dict[str, Any], case: str, message: str) -> None:
    value, head = _mutate(repo, case)
    if isinstance(value, dict):
        value = copy.deepcopy(value)
    with pytest.raises(ApprovalError, match=message):
        verify(repo, value, head=head)


def _attest(repo: dict[str, Any]) -> str:
    root = repo["root"]
    (root / ".harness/attestations").mkdir(exist_ok=True)
    (root / ".harness/attestations/c.jsonl").write_text("{}\n", encoding="utf-8")
    return commit_all(root, "attest")


def test_records_carried_to_an_equal_tree_keep_their_own_commit(repo: dict[str, Any]) -> None:
    # CI passed on A (and lint ran there); B only adds an attestation; verify on B
    # carries both records forward into a conclusion naming B.
    first = conclusions(repo, [lint_record(repo), ci_tests_record(repo, repo["head"])])
    later = _attest(repo)
    tree = product_tree(repo["root"], later)
    carried = [*reusable_records([_event("E1", first)], tree, origin="local").values(),
               *reusable_records([_event("E1", first)], tree, origin="ci").values()]
    assert {record["checked_commit"] for record in carried} == {repo["head"]}
    value = conclusions(repo, carried, commit=later)
    assert value["checked_commit"] == later
    assert verify(repo, value, head=later)["required_total_checks"] == 2


def test_a_record_whose_own_commit_has_other_content_is_refused(repo: dict[str, Any]) -> None:
    # Evidence about the base (different content) cannot stand for the head.
    stale = ci_tests_record(repo, repo["base"])
    value = conclusions(repo, [lint_record(repo), stale])
    with pytest.raises(ApprovalError, match="required check user/tests: its conclusion is for "
                                            "different product content"):
        verify(repo, value)
    relabelled = copy.deepcopy(stale)
    relabelled["checked_commit"] = repo["head"]  # evidence still names the base commit
    with pytest.raises(ApprovalError, match="CI facts parsed from the retained evidence"):
        verify(repo, conclusions(repo, [lint_record(repo), relabelled]))


def test_misstated_product_tree_is_refused(repo: dict[str, Any]) -> None:
    value = conclusions(repo, [lint_record(repo), ci_tests_record(repo, repo["head"])])
    value["product_tree"] = "sha256:" + "0" * 64
    with pytest.raises(ApprovalError, match="misstate the product tree"):
        verify(repo, value)


def _candidate_workflow(repo: dict[str, Any]) -> tuple[str, dict]:
    root = repo["root"]
    (root / WORKFLOW).write_text("on: [push, pull_request]\n", encoding="utf-8")
    head = commit_all(root, "change the workflow")
    value = conclusions(repo, [lint_record(repo, commit=head), ci_tests_record(repo, head)],
                        commit=head)
    return head, value


def test_a_changed_workflow_needs_the_owners_acceptance(repo: dict[str, Any]) -> None:
    head, value = _candidate_workflow(repo)
    with pytest.raises(ApprovalError, match=r"ran under a changed \.github/workflows/test\.yml"):
        verify(repo, value, head=head)
    row = {"object": "workflows", "path": "/.github~1workflows~1test.yml"}
    declined = {"obligation_changes": [row], "candidate_workflows_accepted": False}
    with pytest.raises(ApprovalError, match="accept-candidate-workflows"):
        verify(repo, value, head=head, acceptance=declined)
    accepted = {"obligation_changes": [row], "candidate_workflows_accepted": True}
    assert verify(repo, value, head=head, acceptance=accepted)["candidate_workflows"] == [WORKFLOW]


def test_baseline_checks_are_required_when_enabled(repo: dict[str, Any]) -> None:
    text = CONFIG.replace("baseline: { enabled: false }", "baseline: { enabled: true }")
    repo["contract"] = required_check_contract(parse_verification_config(text))
    value = conclusions(repo, [lint_record(repo), ci_tests_record(repo, repo["head"])])
    with pytest.raises(ApprovalError, match="required check baseline/"):
        verify(repo, value)
