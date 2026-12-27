"""The bundled workflow's own scripts, run as CI would in a fresh checkout of a user's project.

The project has no ``pyproject.toml``, is not keepsail, and its checkout holds no Change
log. Two things CI has are replaced here: ``keepsail`` is this source tree instead of a
package from the index, and ``sudo unshare --net`` runs the command without cutting the
network (the wrapper needs root and Linux). The PR body comes from a file, not GitHub.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import sysconfig
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
import yaml

from keepsail.core.canonical_record import canonical_json, digest_record
from keepsail.version import __version__
from tests.integration.cli.test_pr_validate import _complete_metadata_body
from tests.integration.lifecycle.policy_repo import (
    OWNER_PROCESS,
    VERIFICATION,
    PolicyRepo,
    git,
    v2_policy,
)

SLUG = "2026-05-30-add-foo"  # the Change _complete_metadata_body names
POLICY = v2_policy(plan=OWNER_PROCESS)
SUDO = 'sudo() { while [ "$1" != "--" ]; do shift; done; shift; "$@"; }\n'
JOBS = ["pr-decorate", "pr-validate", "attest-verify", "decision-check", "doc-check"]


def _bash() -> str:
    """Actions runs `run:` with bash; on Windows that is the one of Git, not WSL's."""
    if os.name != "nt":
        return shutil.which("bash") or "bash"
    git_program = shutil.which("git")
    for directory in Path(git_program).resolve().parents if git_program else ():
        if (directory / "bin/bash.exe").is_file():
            return str(directory / "bin/bash.exe")
    pytest.skip("needs Git Bash")


def _workflow() -> dict[Any, Any]:
    text = files("keepsail.templates").joinpath("keepsail_workflow.yml").read_text(encoding="utf-8")
    return yaml.safe_load(text)


def _step(job: str) -> dict[str, Any]:
    return _workflow()["jobs"][job]["steps"][-1]


def _build(area: Path) -> tuple[PolicyRepo]:
    repo = PolicyRepo(area, POLICY)
    repo.approve(SLUG, OWNER_PROCESS, POLICY)
    (repo.root / "product.txt").write_text("delivered\n", encoding="utf-8")
    repo.commit("implement the change")
    repo.record(SLUG, ["product.txt"])
    repo.ok("done", SLUG)
    repo.attest(SLUG)
    return (repo,)


@pytest.fixture(autouse=True)
def _own_git_config(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)


@pytest.fixture
def pull_request(tmp_path: Path) -> PolicyRepo:
    (repo,) = PolicyRepo.prepared(tmp_path / "dev", "bundled-workflow", _build)
    assert not (repo.root / "pyproject.toml").exists()
    return repo


def _run_step(job: str, repo: PolicyRepo, stubs: str = "",
              **more: str) -> subprocess.CompletedProcess[str]:
    """Run the job's last step on the merge commit GitHub checks out for a PR."""
    head = git(repo.root, "rev-parse", "candidate")
    checkout = repo.root.parent / "checkout"
    subprocess.check_call(["git", "clone", "-q", "-c", "core.autocrlf=false",
                           "-b", "main", str(repo.root), str(checkout)])
    git(checkout, "config", "user.email", "ci@example.invalid")
    git(checkout, "config", "user.name", "ci")
    git(checkout, "merge", "-q", "--no-ff", "-m", "Merge head into base", head)
    git(checkout, "checkout", "-q", "--detach")
    assert not (checkout / ".harness/changes").exists()
    declared = {name: value for name, value in _step(job)["env"].items()}
    provided = {"BASE_SHA": repo.base, "HEAD_SHA": head, "PR_NUMBER": "7", "GH_TOKEN": "unused",
                "TARGET_REF": "refs/heads/main"}
    assert set(declared) <= set(provided)
    env = {key: value for key, value in os.environ.items() if key != "KEEPSAIL_CHANGE_ID"}
    env.update({name: provided[name] for name in declared})
    env.update({"GITHUB_REPOSITORY": "owner/project", **more,
                "PATH": sysconfig.get_path("scripts") + os.pathsep + env["PATH"]})
    return subprocess.run([_bash(), "-eo", "pipefail", "-c", stubs + _step(job)["run"]],
                          cwd=checkout, env=env, capture_output=True, text=True, encoding="utf-8")


def _validate(repo: PolicyRepo, body: str) -> subprocess.CompletedProcess[str]:
    area = repo.root.parent
    (area / "body.md").write_text(body, encoding="utf-8")
    (area / "driver.py").write_text(
        "import os, pathlib\n"
        "from keepsail.engineering import gh\n"
        "body = pathlib.Path(os.environ['PR_BODY']).read_text(encoding='utf-8')\n"
        "gh.view_pr = lambda number, fields: {'body': body}\n"
        "from keepsail.cli import main\n"
        "main()\n", encoding="utf-8")
    return _run_step("pr-validate", repo, 'keepsail() { "$PYTHON" "$DRIVER" "$@"; }\n',
                     PYTHON=Path(sys.executable).as_posix(),
                     DRIVER=(area / "driver.py").as_posix(), PR_BODY=str(area / "body.md"))


def test_a_compliant_delivery_passes_attest_verify(pull_request: PolicyRepo) -> None:
    result = _run_step("attest-verify", pull_request, SUDO)
    assert result.returncode == 0, result.stdout + result.stderr


OTHER_PROCESS = {"id": "anyone", "version": "v1", "issuer": "anyone"}
OTHER_CHECKS = {**VERIFICATION, "checks": [
    {"id": "nothing", "command": [sys.executable, "-c", "pass"]}]}


def _tamper(repo: PolicyRepo) -> None:
    (repo.root / "product.txt").write_text("changed after the record\n", encoding="utf-8")


def _relax_policy(repo: PolicyRepo) -> None:
    repo.write_policy(v2_policy(plan=OTHER_PROCESS))


def _relax_checks(repo: PolicyRepo) -> None:
    repo.write_verification(OTHER_CHECKS)


@pytest.mark.parametrize("change", [_tamper, _relax_policy, _relax_checks])
def test_what_the_record_does_not_cover_is_refused(pull_request: PolicyRepo, change: Any) -> None:
    change(pull_request)
    pull_request.commit("not part of the delivery")
    result = _run_step("attest-verify", pull_request, SUDO)
    assert result.returncode == 2, result.stdout + result.stderr


@pytest.mark.parametrize("what", ["policy", "checks"])
def test_a_delivered_policy_change_needs_the_owners_acceptance(tmp_path: Path, what: str) -> None:
    """A complete delivery that changes what guards it passes with the owner's recorded
    decision; the same delivery without that decision is refused for exactly that reason."""
    repo = PolicyRepo(tmp_path / "dev", POLICY)
    repo.approve(SLUG, OWNER_PROCESS, POLICY, risk_boundary="Change what guards deliveries")
    if what == "policy":
        repo.write_policy(v2_policy(plan=OTHER_PROCESS))
    else:
        repo.write_verification(OTHER_CHECKS)
        repo.write_policy(v2_policy(plan=OWNER_PROCESS, verification=OTHER_CHECKS))
    repo.commit("change what guards deliveries")
    repo.record(SLUG, [".harness/review-recognition.yaml"])
    refused = repo.cli("done", SLUG)  # keepsail itself does not let it complete either
    assert refused.exit_code == 2 and "policy accept" in refused.output
    repo.ok("policy", "accept", SLUG)
    repo.ok("done", SLUG)
    record = repo.attest(SLUG)
    accepted = _run_step("attest-verify", repo, SUDO)
    assert accepted.returncode == 0, accepted.stdout + accepted.stderr

    shutil.rmtree(repo.root.parent / "checkout", onerror=_make_writable)
    record["authorization"] = None
    record["digest"] = digest_record({k: v for k, v in record.items() if k != "digest"})
    path = repo.harness / f"attestations/v4/{SLUG}.jsonl"
    path.write_bytes((canonical_json(record) + "\n").encode("utf-8"))
    repo.commit("deliver it without the owner's decision")
    result = _run_step("attest-verify", repo, SUDO)
    assert result.returncode == 2, result.stdout + result.stderr
    assert "accept" in result.stdout + result.stderr, result.stdout + result.stderr


def _make_writable(function: Any, path: str, _error: Any) -> None:
    os.chmod(path, 0o700)
    function(path)


def test_validate_accepts_metadata_naming_a_delivered_change(pull_request: PolicyRepo) -> None:
    result = _validate(pull_request, _complete_metadata_body())
    assert result.returncode == 0, result.stdout + result.stderr


def test_validate_refuses_missing_metadata(pull_request: PolicyRepo) -> None:
    result = _validate(pull_request, "no metadata here")
    assert result.returncode == 2 and "no keepsail metadata block" in result.stderr


def test_validate_refuses_metadata_that_names_no_change(pull_request: PolicyRepo) -> None:
    result = _validate(pull_request, _complete_metadata_body(""))
    assert result.returncode == 2, result.stdout + result.stderr
    assert "missing required keys ['Change']" in result.stderr


@pytest.mark.parametrize("name", ["another-change", "../escape"])
def test_validate_refuses_a_change_this_pr_does_not_deliver(
    pull_request: PolicyRepo, name: str,
) -> None:
    result = _validate(pull_request, _complete_metadata_body().replace(SLUG, name))
    assert result.returncode == 2, result.stdout + result.stderr
    assert ("no delivery record" if name == "another-change" else "invalid Change") in result.stderr


def test_validate_refuses_a_record_that_was_already_on_the_base(pull_request: PolicyRepo) -> None:
    pull_request.advance_main("candidate")
    pull_request.base = git(pull_request.root, "rev-parse", "main")
    (pull_request.root / "more.txt").write_text("more\n", encoding="utf-8")
    pull_request.commit("more work under an old name")
    result = _validate(pull_request, _complete_metadata_body())
    assert result.returncode == 2 and "this PR has no delivery record" in result.stderr


def test_only_the_useful_jobs_and_one_install_setting() -> None:
    workflow = _workflow()
    assert list(workflow["jobs"]) == JOBS
    assert list(workflow[True]) == ["pull_request"]  # YAML reads the key `on` as true
    assert workflow["env"] == {"KEEPSAIL_PACKAGE": f"keepsail=={__version__}"}
    for name, job in workflow["jobs"].items():
        installs = [step["run"] for step in job["steps"] if "install" in step.get("run", "")]
        assert installs == ['pipx install "$KEEPSAIL_PACKAGE"'], name
    guide = (Path(__file__).parents[3] / "docs/getting-started.md").read_text(encoding="utf-8")
    assert re.findall(r"^\d\. \*\*`([a-z-]+)`\*\*", guide, re.M) == JOBS


def test_the_guide_tells_how_to_update_an_installed_workflow() -> None:
    """Deleted jobs that stay required checks would leave every PR waiting."""
    guide = (Path(__file__).parents[3] / "docs/getting-started.md").read_text(encoding="utf-8")
    section = guide.split("### Updating a workflow installed earlier\n", 1)[1]
    section = section.split("\n---\n", 1)[0]
    steps = {number: " ".join(text.split())
             for number, text in re.findall(r"^(\d)\. (.*?)(?=^\d\. |\n\n)", section, re.M | re.S)}
    assert ("In your branch protection or ruleset, remove `verification`, "
            "`candidate-acceptance` and `on-merge` from the required checks") in steps["3"]
    assert "Add `attest-verify`" in steps["3"]
    assert "no review policy enabled" in steps["4"] and "in a CI job of your own" in steps["4"]


@pytest.mark.parametrize("package", [
    f"keepsail=={__version__}",
    "git+https://github.com/Dawinia/keepsail@" + "a" * 40,
])
def test_the_install_setting_reaches_pipx_as_one_argument(package: str) -> None:
    [install] = {step["run"] for job in _workflow()["jobs"].values() for step in job["steps"]
                 if "install" in step.get("run", "")}
    result = subprocess.run(
        [_bash(), "-c", 'pipx() { printf "%s|" "$@"; }\n' + install], capture_output=True,
        text=True, encoding="utf-8", env={**os.environ, "KEEPSAIL_PACKAGE": package}, check=True)
    assert result.stdout == f"install|{package}|"
