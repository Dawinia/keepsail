"""The structure of a ``check-conclusions/v1`` object: versions, fields and their types.

Apart from `core.check_conclusions`, which produces and verifies these objects, so that
a reader of the derived summaries (the PreToolUse hook among them) can tell a malformed
one without loading Git and policy code.
"""
from __future__ import annotations

from typing import Any

CONCLUSIONS_VERSION = "check-conclusions/v1"
RECORD_VERSION = "check-conclusion/v1"
STATUSES = ("pass", "fail", "timeout", "spawn_error", "cancelled", "skipped", "no_conclusion")
_CONCLUSIONS_KEYS = frozenset({"version", "checked_commit", "product_tree", "trusted_base",
                               "required_checks_digest", "builtin_checks_version",
                               "builtin_checks_digest", "records"})
_RECORD_KEYS = frozenset({"version", "source", "id", "origin", "definition_digest", "ci",
                          "status", "exit_code", "evidence", "reused_from", "checked_commit"})
RESULT_KEYS = frozenset({"id", "status", "exit_code", "duration_ms", "must_pass",
                         "output_digest"})
_JOB_KEYS = frozenset({"name", "run_id", "url", "head_sha", "conclusion", "status",
                       "workflow_run_id"})


class ConclusionShapeError(ValueError):
    """A value is not a well-formed conclusions object."""


def check_shape(value: object) -> dict[str, Any]:
    """Structural check of a ``check-conclusions/v1`` object (values are not trusted)."""
    if (not isinstance(value, dict) or set(value) != _CONCLUSIONS_KEYS
            or value["version"] != CONCLUSIONS_VERSION):
        raise ConclusionShapeError("check conclusions have missing or unknown fields")
    for field_name in _CONCLUSIONS_KEYS - {"version", "records"}:
        if not isinstance(value[field_name], str) or not value[field_name]:
            raise ConclusionShapeError(f"check conclusions need {field_name}")
    records = value["records"]
    if not isinstance(records, list):
        raise ConclusionShapeError("check conclusion records must be a list")
    seen: set[tuple[str, str]] = set()
    for record in records:
        _validate_record(record)
        key = (record["source"], record["id"])
        if key in seen:
            raise ConclusionShapeError(f"duplicate check conclusion: {key[0]}/{key[1]}")
        seen.add(key)
    return value


def _text_or_none(value: object) -> bool:
    return value is None or isinstance(value, str)


def _is_job(job: object) -> bool:
    return (isinstance(job, dict) and set(job) == _JOB_KEYS and isinstance(job["name"], str)
            and all(_text_or_none(job[key]) for key in ("url", "head_sha", "conclusion", "status"))
            and all(job[key] is None or type(job[key]) is int
                    for key in ("run_id", "workflow_run_id")))


def _validate_record(record: object) -> None:
    if (not isinstance(record, dict) or set(record) != _RECORD_KEYS
            or record["version"] != RECORD_VERSION):
        raise ConclusionShapeError("check conclusion record has missing or unknown fields")
    for key in ("source", "id", "definition_digest", "checked_commit"):
        if not isinstance(record[key], str) or not record[key]:
            raise ConclusionShapeError(f"check conclusion record needs {key}")
    if record["status"] not in STATUSES:
        raise ConclusionShapeError(f"unknown check conclusion status {record['status']!r}")
    if record["reused_from"] is not None and (not isinstance(record["reused_from"], str)
                                              or not record["reused_from"]):
        raise ConclusionShapeError("check conclusion reused_from must be an event id")
    evidence = record["evidence"]
    if not isinstance(evidence, dict) or not isinstance(evidence.get("digest"), str):
        raise ConclusionShapeError("check conclusion needs retained evidence and its digest")
    if record["origin"] == "local":
        if record["ci"] is not None or type(record["exit_code"]) is not int:
            raise ConclusionShapeError("local check conclusion needs an exit code and no CI facts")
        if set(evidence) != {"digest", "result"}:
            raise ConclusionShapeError("local check evidence must hold the runner result")
        result = evidence["result"]
        if (not isinstance(result, dict) or set(result) != RESULT_KEYS
                or not isinstance(result["id"], str) or result["status"] not in STATUSES
                or type(result["exit_code"]) is not int or type(result["duration_ms"]) is not int
                or not isinstance(result["must_pass"], bool)
                or not _text_or_none(result["output_digest"])):
            raise ConclusionShapeError("local check evidence holds a malformed runner result")
    elif record["origin"] == "ci":
        ci = record["ci"]
        if (record["exit_code"] is not None or not isinstance(ci, dict)
                or set(ci) != {"workflow", "workflow_blob", "jobs"}
                or not isinstance(ci["workflow"], str)
                or not (ci["workflow_blob"] is None or isinstance(ci["workflow_blob"], str))
                or not isinstance(ci["jobs"], list) or not ci["jobs"]
                or not all(_is_job(job) for job in ci["jobs"])):
            raise ConclusionShapeError("CI check conclusion has invalid CI facts")
        if set(evidence) != {"digest", "repository", "check_runs", "workflow_runs"}:
            raise ConclusionShapeError("CI check evidence must hold its repository and the raw "
                                       "check and workflow runs")
        # Each run is in the host's own format: a current import retains only what
        # verification reads (check_conclusions.retained_ci_runs); older records hold
        # the runs as they were read and stay valid.
        if not all(isinstance(evidence[key], list)
                   and all(isinstance(run, dict) for run in evidence[key])
                   for key in ("check_runs", "workflow_runs")):
            raise ConclusionShapeError("CI check evidence must hold its runs as lists of objects")
        repository = evidence["repository"]
        if (not isinstance(repository, str) or repository.count("/") != 1
                or not all(repository.split("/"))):
            raise ConclusionShapeError("CI check evidence must name its repository as owner/name")
    else:
        raise ConclusionShapeError("check conclusion origin must be local or ci")
