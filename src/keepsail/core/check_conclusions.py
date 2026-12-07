"""Required-check conclusions: one record shape for local and CI sources (plan C2).

A conclusion binds one required check to the content it checked -- the
*product tree* of a commit (its tree with attestation paths removed) -- and to
the effective definition of the check (``definition_digest``).  It does not
bind the plan approval or the knowledge basis: neither changes what was
checked or how.  Local conclusions are produced by ``keepsail verify``;
CI conclusions are imported from the host's check runs (``keepsail checks
import``).  Both carry their retained original evidence and its digest.

``verify_check_conclusions`` is the offline, Git-only verification the merge
gate runs.  It does not prove that CI ran honestly or that a local run was not
forged (``p-owner-env-not-adversary``); it proves the recorded conclusions
cover every required check of the trusted base for exactly the merged content,
and that the facts parsed from the retained evidence agree with the records.
"""

from __future__ import annotations

import subprocess
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Any

from keepsail.core.approval import ApprovalError, digest_record, is_attestation_path
from keepsail.core.baseline_contract import builtin_check_contract
from keepsail.core.events import Event
from keepsail.core.git_facts import is_object_id, memoized, root_key
from keepsail.core.git_objects import optional_blob_id
from keepsail.core.paths import is_runtime_path
from keepsail.core.policy_obligations import check_definitions, required_rows
from keepsail.core.scope_match import GitScopeError, resolve_commit

CONCLUSIONS_VERSION = "check-conclusions/v1"
RECORD_VERSION = "check-conclusion/v1"
STATUSES = ("pass", "fail", "timeout", "spawn_error", "cancelled", "skipped", "no_conclusion")
# The status of a multi-job CI check is its worst job, in this order.
_SEVERITY = ("fail", "timeout", "spawn_error", "cancelled", "no_conclusion", "skipped")
VERIFICATION_EVENTS = frozenset({"verification_passed", "verification_failed"})
_CONCLUSIONS_KEYS = frozenset({"version", "checked_commit", "product_tree", "trusted_base",
                               "required_checks_digest", "builtin_checks_version",
                               "builtin_checks_digest", "records"})
_RECORD_KEYS = frozenset({"version", "source", "id", "origin", "definition_digest", "ci",
                          "status", "exit_code", "evidence", "reused_from", "checked_commit"})
_RESULT_KEYS = frozenset({"id", "status", "exit_code", "duration_ms", "must_pass",
                          "output_digest"})
_JOB_KEYS = frozenset({"name", "run_id", "url", "head_sha", "conclusion", "status",
                       "workflow_run_id"})


# --------------------------------------------------------------------------- #
# Product content
# --------------------------------------------------------------------------- #
def product_tree(root: Path, commit: str) -> str:
    """Digest of the sorted ``(path, mode, object)`` list of ``commit`` minus attestation paths.

    Attestation files are evidence about the delivery, not product content, so
    committing one does not change the product tree.  Cached by full commit id
    within one operation (``git_fact_scope``).
    """
    resolved = resolve_commit(root, commit)

    def compute() -> str:
        try:
            out = subprocess.run(["git", "ls-tree", "-r", "-z", "--full-tree", resolved],
                                 cwd=root, capture_output=True, check=True).stdout
        except (OSError, subprocess.CalledProcessError) as exc:
            raise GitScopeError(f"cannot list the tree of {resolved}: {exc}") from exc
        rows: list[tuple[bytes, bytes, bytes]] = []
        for entry in out.split(b"\0"):
            if not entry:
                continue
            header, path = entry.split(b"\t", 1)
            mode, _kind, oid = header.split()
            if is_attestation_path(path.decode("utf-8", errors="replace")):
                continue
            rows.append((path, mode, oid))
        rows.sort()
        body = b"".join(path + b"\0" + mode + b" " + oid + b"\n" for path, mode, oid in rows)
        return "sha256:" + sha256(body).hexdigest()

    return memoized(("product-tree", root_key(root), resolved), compute,
                    cacheable=is_object_id(resolved), root=root)


def require_clean_worktree(root: Path) -> None:
    """Refuse a worktree with modified, staged or untracked product files.

    Ignored files are not product content; attestation files are evidence, not
    product, and keepsail's own runtime files (``RUNTIME_PATHS``, normally
    gitignored) do not count either while untracked; a tracked runtime path is
    product content like any other.
    """
    try:
        out = subprocess.run(["git", "status", "--porcelain=v1", "-z", "--untracked-files=all"],
                             cwd=root, capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        raise GitScopeError(f"cannot read the worktree status: {exc}") from exc
    dirty: list[str] = []
    entries = out.split(b"\0")
    index = 0
    while index < len(entries):
        entry = entries[index]
        index += 1
        if not entry:
            continue
        status, path = entry[:2], entry[3:].decode("utf-8", errors="replace")
        paths = [path]
        if b"R" in status or b"C" in status:
            # The rename/copy source follows as its own entry. The change is
            # dirty if either side is a product path: renaming a tracked product
            # file to an attestation path removes it from the product tree.
            if index < len(entries) and entries[index]:
                paths.append(entries[index].decode("utf-8", errors="replace"))
            index += 1
        for changed in paths:
            if is_attestation_path(changed):
                continue
            # A runtime path is ignored only while untracked: a tracked one is part
            # of the product tree, so modifying it changes the checked content.
            if status == b"??" and is_runtime_path(changed):
                continue
            dirty.append(changed)
    if dirty:
        raise ApprovalError("the worktree has uncommitted product changes ("
                            + ", ".join(sorted(dirty)[:5])
                            + (", ..." if len(dirty) > 5 else "")
                            + "); commit them first: conclusions bind committed content")


# --------------------------------------------------------------------------- #
# Records
# --------------------------------------------------------------------------- #
def _evidence(body: dict[str, Any]) -> dict[str, Any]:
    return {"digest": digest_record(body), **body}


def local_record(*, source: str, check_id: str, definition_digest: str, checked_commit: str,
                 result: dict[str, Any], reused_from: str | None = None) -> dict[str, Any]:
    """A local conclusion; ``result`` is the runner's result row (the original evidence).

    ``checked_commit`` is the commit the check ran on: a record reused for an
    equal product tree keeps naming the commit its evidence is about.
    """
    if set(result) != _RESULT_KEYS:
        raise ApprovalError("local check result row has missing or unknown fields")
    return {"version": RECORD_VERSION, "source": source, "id": check_id, "origin": "local",
            "checked_commit": checked_commit, "definition_digest": definition_digest, "ci": None,
            "status": result["status"], "exit_code": result["exit_code"],
            "evidence": _evidence({"result": result}), "reused_from": reused_from}


def ci_record(*, source: str, check_id: str, definition: dict[str, Any], checked_commit: str,
              workflow_blob: str | None, check_runs: list[dict[str, Any]],
              workflow_runs: list[dict[str, Any]], repository: str,
              reused_from: str | None = None) -> dict[str, Any]:
    """A CI conclusion derived from the retained raw check runs and workflow runs.

    ``repository`` is the host repository (``owner/name``) the runs were read
    from, resolved in the workspace; it is retained with the original evidence.
    """
    workflow = definition["ci"]["workflow"]
    jobs = [ci_job_facts(check_runs, workflow_runs, workflow=workflow, job=name,
                         commit=checked_commit) for name in definition["ci"]["jobs"]]
    return {"version": RECORD_VERSION, "source": source, "id": check_id, "origin": "ci",
            "checked_commit": checked_commit, "definition_digest": definition["definition_digest"],
            "ci": {"workflow": workflow, "workflow_blob": workflow_blob, "jobs": jobs},
            "status": combined_status(job_status(job) for job in jobs), "exit_code": None,
            "evidence": _evidence({"repository": repository, "check_runs": check_runs,
                                   "workflow_runs": workflow_runs}),
            "reused_from": reused_from}


def make_conclusions(*, checked_commit: str, tree: str, trusted_base: str,
                     contract: dict[str, Any], builtin_version: str,
                     records: list[dict[str, Any]]) -> dict[str, Any]:
    builtin = builtin_check_contract(builtin_version)
    value = {"version": CONCLUSIONS_VERSION, "checked_commit": checked_commit,
             "product_tree": tree, "trusted_base": trusted_base,
             "required_checks_digest": contract["digest"],
             "builtin_checks_version": builtin_version, "builtin_checks_digest": builtin["digest"],
             "records": sorted(records, key=lambda row: (row["source"], row["id"]))}
    return validate_conclusions(value)


def validate_conclusions(value: object) -> dict[str, Any]:
    """Structural check of a ``check-conclusions/v1`` object (values are not trusted)."""
    if (not isinstance(value, dict) or set(value) != _CONCLUSIONS_KEYS
            or value["version"] != CONCLUSIONS_VERSION):
        raise ApprovalError("check conclusions have missing or unknown fields")
    for field_name in _CONCLUSIONS_KEYS - {"version", "records"}:
        if not isinstance(value[field_name], str) or not value[field_name]:
            raise ApprovalError(f"check conclusions need {field_name}")
    records = value["records"]
    if not isinstance(records, list):
        raise ApprovalError("check conclusion records must be a list")
    seen: set[tuple[str, str]] = set()
    for record in records:
        _validate_record(record)
        key = (record["source"], record["id"])
        if key in seen:
            raise ApprovalError(f"duplicate check conclusion: {key[0]}/{key[1]}")
        seen.add(key)
    return value


def _validate_record(record: object) -> None:
    if (not isinstance(record, dict) or set(record) != _RECORD_KEYS
            or record["version"] != RECORD_VERSION):
        raise ApprovalError("check conclusion record has missing or unknown fields")
    for key in ("source", "id", "definition_digest", "checked_commit"):
        if not isinstance(record[key], str) or not record[key]:
            raise ApprovalError(f"check conclusion record needs {key}")
    if record["status"] not in STATUSES:
        raise ApprovalError(f"unknown check conclusion status {record['status']!r}")
    if record["reused_from"] is not None and (not isinstance(record["reused_from"], str)
                                              or not record["reused_from"]):
        raise ApprovalError("check conclusion reused_from must be an event id")
    evidence = record["evidence"]
    if not isinstance(evidence, dict) or not isinstance(evidence.get("digest"), str):
        raise ApprovalError("check conclusion needs retained evidence and its digest")
    if record["origin"] == "local":
        if record["ci"] is not None or type(record["exit_code"]) is not int:
            raise ApprovalError("local check conclusion needs an exit code and no CI facts")
        if set(evidence) != {"digest", "result"}:
            raise ApprovalError("local check evidence must hold the runner result")
    elif record["origin"] == "ci":
        ci = record["ci"]
        if (record["exit_code"] is not None or not isinstance(ci, dict)
                or set(ci) != {"workflow", "workflow_blob", "jobs"}
                or not isinstance(ci["workflow"], str)
                or not (ci["workflow_blob"] is None or isinstance(ci["workflow_blob"], str))
                or not isinstance(ci["jobs"], list) or not ci["jobs"]
                or any(not isinstance(job, dict) or set(job) != _JOB_KEYS
                       or not isinstance(job["name"], str) for job in ci["jobs"])):
            raise ApprovalError("CI check conclusion has invalid CI facts")
        if set(evidence) != {"digest", "repository", "check_runs", "workflow_runs"}:
            raise ApprovalError("CI check evidence must hold its repository and the raw check "
                                "and workflow runs")
        repository = evidence["repository"]
        if (not isinstance(repository, str) or repository.count("/") != 1
                or not all(repository.split("/"))):
            raise ApprovalError("CI check evidence must name its repository as owner/name")
    else:
        raise ApprovalError("check conclusion origin must be local or ci")


# --------------------------------------------------------------------------- #
# CI facts (shared by import and offline verification)
# --------------------------------------------------------------------------- #
def _workflow_path(run: dict[str, Any]) -> str | None:
    path = run.get("path")
    return path.split("@", 1)[0] if isinstance(path, str) else None


def ci_job_facts(check_runs: Sequence[dict[str, Any]], workflow_runs: Sequence[dict[str, Any]],
                 *, workflow: str, job: str, commit: str) -> dict[str, Any]:
    """The facts of one listed job: the latest check run of that name in that workflow.

    A check run belongs to a workflow through its check suite: GitHub's
    workflow run carries the workflow file path and its check suite id.  A
    same-named job from another workflow therefore never matches.
    """
    suites = {run.get("check_suite_id"): run for run in workflow_runs
              if isinstance(run, dict) and _workflow_path(run) == workflow
              and run.get("head_sha") == commit and run.get("check_suite_id") is not None}
    candidates = [run for run in check_runs
                  if isinstance(run, dict) and run.get("name") == job
                  and run.get("head_sha") == commit
                  and isinstance(run.get("check_suite"), dict)
                  and run["check_suite"].get("id") in suites
                  and isinstance(run.get("id"), int)]
    if not candidates:
        return {"name": job, "run_id": None, "url": None, "head_sha": None, "conclusion": None,
                "status": None, "workflow_run_id": None}
    latest = max(candidates, key=lambda run: run["id"])
    return {"name": job, "run_id": latest["id"],
            "url": latest.get("html_url") or latest.get("details_url"),
            "head_sha": latest.get("head_sha"), "conclusion": latest.get("conclusion"),
            "status": latest.get("status"),
            "workflow_run_id": suites[latest["check_suite"]["id"]].get("id")}


_CONCLUSION_STATUS = {"success": "pass", "failure": "fail", "startup_failure": "fail",
                      "timed_out": "timeout", "cancelled": "cancelled", "skipped": "skipped",
                      "neutral": "skipped"}


def job_status(job: dict[str, Any]) -> str:
    """Absent, queued or in progress -> no_conclusion; completed -> its conclusion."""
    if job.get("run_id") is None or job.get("status") != "completed":
        return "no_conclusion"
    return _CONCLUSION_STATUS.get(str(job.get("conclusion")), "no_conclusion")


def combined_status(statuses: Iterable[str]) -> str:
    values = list(statuses)
    if values and all(status == "pass" for status in values):
        return "pass"
    for status in _SEVERITY:
        if status in values:
            return status
    return "no_conclusion"


# --------------------------------------------------------------------------- #
# Reading conclusions from a Change's events
# --------------------------------------------------------------------------- #
def event_conclusions(event: Event) -> dict[str, Any] | None:
    value = event.payload.get("check_conclusions") if event.type in VERIFICATION_EVENTS else None
    return value if isinstance(value, dict) else None


def latest_conclusions(events: Sequence[Event], tree: str) -> tuple[Event, dict[str, Any]] | None:
    """The latest verification event whose conclusions checked exactly ``tree``."""
    for event in reversed(events):
        value = event_conclusions(event)
        if value is not None and value.get("product_tree") == tree:
            return event, value
    return None


def conclusions_by_tree(events: Sequence[Event]) -> dict[str, dict[str, Any]]:
    """The latest conclusions per checked product tree, as kept in a Change's
    derived summary: {tree: {"event_id", "check_conclusions"}}."""
    out: dict[str, dict[str, Any]] = {}
    for event in events:
        value = event_conclusions(event)
        if value is not None and isinstance(value.get("product_tree"), str):
            out[value["product_tree"]] = {"event_id": event.event_id,
                                          "check_conclusions": value}
    return out


def reusable_records(events: Sequence[Event], tree: str, *, origin: str
                     ) -> dict[tuple[str, str, str], dict[str, Any]]:
    """Settled records of ``origin`` for ``tree``, by ``(source, id, definition_digest)``.

    Local records are reusable only when they passed (a failed or timed-out run
    is rerun) and no later run of the same definition on the same tree failed:
    a prior pass cannot hide a later failure.  CI records keep whatever the
    host concluded (the latest wins).
    Each copy names the event that first produced it in ``reused_from``.
    """
    found: dict[tuple[str, str, str], dict[str, Any]] = {}
    for event in events:
        value = event_conclusions(event)
        if value is None or value.get("product_tree") != tree:
            continue
        for record in value.get("records", []):
            if not isinstance(record, dict) or record.get("origin") != origin:
                continue
            key = (record["source"], record["id"], record["definition_digest"])
            if origin == "local" and record.get("status") != "pass":
                found.pop(key, None)
                continue
            # A carried record keeps the commit its evidence is about.
            found[key] = {**record, "reused_from": record.get("reused_from") or event.event_id,
                          "checked_commit": record.get("checked_commit")
                          or value.get("checked_commit")}
    return found


# --------------------------------------------------------------------------- #
# The trusted definitions and the current candidate
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class TrustedChecks:
    """The required checks of the trusted base, as one command reads them once."""

    base: str
    config: Any
    contract: dict[str, Any]
    builtin_version: str


def trusted_checks(root: Path, *, fresh: bool = False) -> TrustedChecks:
    """The trusted base's required checks; ``fresh`` re-reads the base refs (re-check)."""
    from keepsail.core.approval import resolve_contract_base
    from keepsail.core.git_objects import optional_regular_blob_text, regular_blob_text
    from keepsail.core.strict_yaml import parse_unique_yaml
    from keepsail.core.verification_config import (
        parse_verification_config,
        required_check_contract,
    )

    base = resolve_contract_base(root, fresh=fresh)
    config = parse_verification_config(
        regular_blob_text(root, base, ".harness/verification.yaml"))
    builtin_version = "keepsail-baseline/v1"
    policy_text = optional_regular_blob_text(root, base, ".harness/review-recognition.yaml")
    policy = parse_unique_yaml(policy_text) if policy_text is not None else None
    if isinstance(policy, dict) and policy.get("version") == "review-recognition/v2":
        from keepsail.core.effective_policy import load_effective_v2

        builtin_version = load_effective_v2(root, base).policy.builtin_checks_version
    return TrustedChecks(base, config, required_check_contract(config), builtin_version)


def candidate_commit(root: Path, state: object) -> str:
    """The frozen code subject's head when one exists, else the worktree's HEAD."""
    code = getattr(state, "current_code_subject", None)
    if isinstance(code, dict) and isinstance(code.get("head"), str) and code["head"]:
        return resolve_commit(root, code["head"])
    return resolve_commit(root)


def check_states(conclusions: dict[str, Any] | None, required_contract: dict[str, Any],
                 builtin_version: str) -> list[dict[str, Any]]:
    """Each required check's state for one product tree (plan C2.7).

    ``not checked`` (no conclusion for this content and definition), ``failed``
    (with its status spelled out), ``no conclusion`` or ``passed``.
    """
    records = {(row["source"], row["id"]): row
               for row in (conclusions or {}).get("records", []) if isinstance(row, dict)}
    rows: list[dict[str, Any]] = []
    for key, definition in expected_checks(required_contract, builtin_version).items():
        origin = "ci" if "ci" in definition else "local"
        record = records.get(key)
        if (record is None or record.get("origin") != origin
                or record.get("definition_digest") != definition["definition_digest"]):
            state, status = "not checked", None
        elif record["status"] == "pass":
            state, status = "passed", "pass"
        elif record["status"] == "no_conclusion":
            state, status = "no conclusion", "no_conclusion"
        else:
            state, status = "failed", record["status"]
        rows.append({"source": key[0], "id": key[1], "origin": origin, "state": state,
                     "status": status})
    return rows


# --------------------------------------------------------------------------- #
# Offline verification (merge gate)
# --------------------------------------------------------------------------- #
def accepted_candidate_workflows(risk_acceptance: object) -> frozenset[str]:
    """Workflows the owner explicitly accepted as the definition of this delivery's CI checks."""
    if not isinstance(risk_acceptance, dict) or risk_acceptance.get(
            "candidate_workflows_accepted") is not True:
        return frozenset()
    rows = risk_acceptance.get("obligation_changes") or []
    return frozenset(
        "/".join(part.replace("~1", "/").replace("~0", "~")
                 for part in row["path"].split("/")[1:])
        for row in rows if isinstance(row, dict) and row.get("object") == "workflows")


def expected_checks(required_contract: dict[str, Any], builtin_version: str
                    ) -> dict[tuple[str, str], dict[str, Any]]:
    """Every required check: the contract's rows plus the mandatory built-in ones when enabled."""
    layers, _ = check_definitions(required_contract)
    expected = dict(required_rows(required_contract))
    if layers["baseline"]:
        expected.update({(row["source"], row["id"]): row
                         for row in builtin_check_contract(builtin_version)["checks"]
                         if row["must_pass"]})
    return expected


def _verify_evidence(record: dict[str, Any], checked_commit: str) -> None:
    name = f"{record['source']}/{record['id']}"
    evidence = record["evidence"]
    body = {key: value for key, value in evidence.items() if key != "digest"}
    if evidence["digest"] != digest_record(body):
        raise ApprovalError(f"required check {name}: retained evidence digest does not match")
    if record["origin"] == "local":
        result = evidence["result"]
        if (not isinstance(result, dict) or set(result) != _RESULT_KEYS
                or result["id"] != record["id"] or result["status"] != record["status"]
                or result["exit_code"] != record["exit_code"]):
            raise ApprovalError(
                f"required check {name}: the retained runner result disagrees with the record")
        return
    check_runs, workflow_runs = evidence["check_runs"], evidence["workflow_runs"]
    if not isinstance(check_runs, list) or not isinstance(workflow_runs, list):
        raise ApprovalError(f"required check {name}: retained CI evidence is malformed")
    ci = record["ci"]
    derived = [ci_job_facts(check_runs, workflow_runs, workflow=ci["workflow"],
                            job=job["name"], commit=checked_commit) for job in ci["jobs"]]
    if derived != ci["jobs"]:
        raise ApprovalError(f"required check {name}: the CI facts parsed from the retained "
                            "evidence (job, workflow, head sha, conclusion) disagree with the "
                            "record")
    if combined_status(job_status(job) for job in derived) != record["status"]:
        raise ApprovalError(
            f"required check {name}: the retained CI conclusion disagrees with the record")


def verify_check_conclusions(
    root: Path, conclusions: object, *, trusted_base: str, head: str,
    required_contract: dict[str, Any], builtin_version: str, risk_acceptance: object = None,
) -> dict[str, Any]:
    """Pure Git, offline: every required check passed for exactly the merged product content.

    Raises ``ApprovalError`` naming the check on any failure.
    """
    if conclusions is None:
        raise ApprovalError("no check conclusions recorded for the delivered content; run "
                            "`keepsail verify` and/or `keepsail checks import`")
    value = validate_conclusions(conclusions)
    checked = value["checked_commit"]
    try:
        if not is_object_id(checked) or resolve_commit(root, checked) != checked:
            raise ApprovalError("the checked commit is not a full commit id")
        checked_tree = product_tree(root, checked)
        head_tree = product_tree(root, head)
    except GitScopeError as exc:
        raise ApprovalError(f"the checked commit {checked} is not readable: {exc}") from exc
    if checked_tree != value["product_tree"]:
        raise ApprovalError("check conclusions misstate the product tree of their checked commit")
    if checked_tree != head_tree:
        raise ApprovalError("check conclusions are for different product content than the "
                            "merged head (attestation paths excluded)")
    trees = {checked: checked_tree}

    def record_commit(record: dict[str, Any], name: str) -> str:
        """The commit this record's evidence is about; its product tree must be head's."""
        commit = str(record["checked_commit"])
        try:
            if not is_object_id(commit) or resolve_commit(root, commit) != commit:
                raise ApprovalError(f"required check {name}: its checked commit is not a full "
                                    "commit id")
            if commit not in trees:
                trees[commit] = product_tree(root, commit)
        except GitScopeError as exc:
            raise ApprovalError(f"required check {name}: its checked commit {commit} is not "
                                f"readable: {exc}") from exc
        if trees[commit] != head_tree:
            raise ApprovalError(f"required check {name}: its conclusion is for different "
                                "product content than the merged head (attestation paths "
                                "excluded)")
        return commit

    accepted = accepted_candidate_workflows(risk_acceptance)
    records = {(row["source"], row["id"]): row for row in value["records"]}
    expected = expected_checks(required_contract, builtin_version)
    candidate_workflows: list[str] = []
    for key, definition in expected.items():
        name = f"{key[0]}/{key[1]}"
        record = records.get(key)
        if record is None:
            raise ApprovalError(f"required check {name} has no conclusion for this content")
        origin = "ci" if "ci" in definition else "local"
        if (record["origin"] != origin
                or record["definition_digest"] != definition["definition_digest"]):
            raise ApprovalError(f"required check {name}: the conclusion is for a different "
                                "source or definition than the trusted base")
        if record["status"] != "pass":
            raise ApprovalError(f"required check {name} did not pass ({record['status']})")
        if origin == "local" and record["exit_code"] != 0:
            raise ApprovalError(f"required check {name} did not exit 0")
        commit = record_commit(record, name)
        if origin == "ci":
            ci = record["ci"]
            workflow = definition["ci"]["workflow"]
            if (ci["workflow"] != workflow
                    or [job["name"] for job in ci["jobs"]] != definition["ci"]["jobs"]):
                raise ApprovalError(f"required check {name}: workflow or jobs differ from the "
                                    "trusted base definition")
            actual = optional_blob_id(root, commit, workflow)
            if actual is None or ci["workflow_blob"] != actual:
                raise ApprovalError(f"required check {name}: the recorded workflow blob is not "
                                    f"{workflow} in the checked commit")
            if actual != optional_blob_id(root, trusted_base, workflow):
                if workflow not in accepted:
                    raise ApprovalError(
                        f"required check {name} ran under a changed {workflow}; the owner's "
                        "`keepsail policy accept --accept-candidate-workflows` is required")
                candidate_workflows.append(workflow)
        _verify_evidence(record, commit)
    return {"required_project_checks": sum(key[0] != "baseline" for key in expected),
            "required_total_checks": len(expected),
            "checked_commit": checked, "product_tree": checked_tree,
            "candidate_workflows": sorted(set(candidate_workflows))}
