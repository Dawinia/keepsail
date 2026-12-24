# tests/unit/core/test_review_verdict.py
"""Unit tests for core.review_verdict parse + coverage."""
from __future__ import annotations

from pathlib import Path

import pytest

from keepsail.core.review_verdict import (
    VerdictError,
    check_coverage,
    parse_verdict_file,
    verdict_blocks,
)

_OK = """
bundle_digest: abc123
checklist:
  - item: spec-compliance
    status: pass
  - item: scope-adherence
    status: pass
  - item: code-quality
    status: pass
  - item: edge-cases
    status: pass
findings: []
"""


def _write(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "v.yaml"
    p.write_text(text, encoding="utf-8")
    return p


def test_parse_ok(tmp_path: Path) -> None:
    v = parse_verdict_file(_write(tmp_path, _OK))
    assert v["bundle_digest"] == "abc123"
    assert len(v["checklist"]) == 4


def test_parse_rejects_missing_file(tmp_path: Path) -> None:
    with pytest.raises(VerdictError, match="not found"):
        parse_verdict_file(tmp_path / "nope.yaml")


def test_parse_rejects_non_mapping(tmp_path: Path) -> None:
    with pytest.raises(VerdictError, match="mapping"):
        parse_verdict_file(_write(tmp_path, "- a\n- b\n"))


def test_parse_rejects_bad_status(tmp_path: Path) -> None:
    bad = _OK.replace("status: pass", "status: maybe", 1)
    with pytest.raises(VerdictError, match="status"):
        parse_verdict_file(_write(tmp_path, bad))


def test_parse_rejects_findings_required_when_a_check_fails(tmp_path: Path) -> None:
    # a checklist item fails but findings empty → invalid
    text = """
bundle_digest: x
checklist:
  - item: spec-compliance
    status: fail
findings: []
"""
    with pytest.raises(VerdictError, match="findings"):
        parse_verdict_file(_write(tmp_path, text))


def test_check_coverage_missing_item(tmp_path: Path) -> None:
    v = parse_verdict_file(_write(tmp_path, _OK))
    # require an item the verdict didn't cover
    missing = check_coverage(v, ["spec-compliance", "scope-adherence", "code-quality",
                                 "edge-cases", "security"])
    assert missing == ["security"]


def test_check_coverage_complete(tmp_path: Path) -> None:
    v = parse_verdict_file(_write(tmp_path, _OK))
    assert check_coverage(v, ["spec-compliance", "scope-adherence",
                              "code-quality", "edge-cases"]) == []


def test_json_schema_is_strict_with_nullable_optional_fields() -> None:
    from keepsail.core.review_verdict import review_verdict_json_schema

    schema = review_verdict_json_schema(["spec-compliance"])

    def assert_all_object_properties_required(node: object) -> None:
        if not isinstance(node, dict):
            return
        properties = node.get("properties")
        if isinstance(properties, dict):
            assert set(node.get("required", [])) == set(properties)
            for child in properties.values():
                assert_all_object_properties_required(child)
        assert_all_object_properties_required(node.get("items"))

    assert_all_object_properties_required(schema)
    checklist_item = schema["properties"]["checklist"]["items"]
    finding = schema["properties"]["findings"]["items"]
    prior_finding = schema["properties"]["prior_findings"]["items"]
    assert checklist_item["properties"]["note"]["type"] == ["string", "null"]
    assert finding["properties"]["line"]["type"] == ["integer", "null"]
    assert prior_finding["properties"]["note"]["type"] == ["string", "null"]


def test_read_change_events_filters_and_tolerates(tmp_path: Path) -> None:
    from keepsail.core.review_verdict import read_change_events
    from tests.change_logs import as_log

    f = tmp_path / "events.jsonl"
    f.write_text(
        '{"event_id":"e1","type":"intent_declared","change_id":"c",'
        '"timestamp":"2026-06-23T00:00:00Z",'
        '"actor":{"type":"human","identifier":"t"},"framework":"plain","payload":{}}\n'
        "this is not json\n"
        '{"event_id":"e2","type":"code_review_failed","change_id":"other",'
        '"timestamp":"2026-06-23T00:00:01Z",'
        '"actor":{"type":"human","identifier":"t"},"framework":"plain","payload":{}}\n'
        '{"event_id":"e3","type":"code_review_failed","change_id":"c",'
        '"timestamp":"2026-06-23T00:00:02Z",'
        '"actor":{"type":"human","identifier":"t"},"framework":"plain","payload":{}}\n',
        encoding="utf-8",
    )
    evs = read_change_events(as_log(f), "c")
    assert [e.event_id for e in evs] == ["e1", "e3"]  # malformed skipped, "other" filtered


def test_read_change_events_missing_file_returns_empty(tmp_path: Path) -> None:
    from keepsail.core.review_verdict import read_change_events
    from tests.change_logs import as_log

    assert read_change_events(as_log(tmp_path / "nope.jsonl"), "c") == []


# NOTE: severity FIRST so `id:` is on its own 4-space-indented line and the
# string-replace below actually strips it (B1 fix — a `- id:` inline list item
# cannot be stripped by line).
_FAIL_NO_ID = """
bundle_digest: abc123
checklist:
  - item: spec-compliance
    status: fail
findings:
  - severity: blocker
    file: src/x.py
    summary: boom
"""


def test_findings_require_id(tmp_path: Path) -> None:
    with pytest.raises(VerdictError, match="id"):
        parse_verdict_file(_write(tmp_path, _FAIL_NO_ID))


def test_prior_findings_shape_validated(tmp_path: Path) -> None:
    base = _OK + "prior_findings:\n  - id: f-001\n    disposition: resolved\n"
    assert parse_verdict_file(_write(tmp_path, base))  # resolved needs no note → ok

    bad_disp = _OK + "prior_findings:\n  - id: f-001\n    disposition: bogus\n"
    with pytest.raises(VerdictError, match="disposition"):
        parse_verdict_file(_write(tmp_path, bad_disp))

    wontfix_no_note = _OK + "prior_findings:\n  - id: f-001\n    disposition: wontfix\n"
    with pytest.raises(VerdictError, match="note"):
        parse_verdict_file(_write(tmp_path, wontfix_no_note))

    missing_id = _OK + "prior_findings:\n  - disposition: resolved\n"
    with pytest.raises(VerdictError, match="id"):
        parse_verdict_file(_write(tmp_path, missing_id))


def test_check_disposed() -> None:
    from keepsail.core.review_verdict import check_disposed

    verdict = {"prior_findings": [{"id": "f1", "disposition": "resolved"}]}
    assert check_disposed(verdict, ["f1"]) == []
    assert check_disposed(verdict, ["f1", "f2"]) == ["f2"]  # order preserved
    assert check_disposed({}, ["f1"]) == ["f1"]  # no prior_findings → all undisposed


def test_verdict_blocks_code_review_grades_by_severity() -> None:
    # A code-review verdict blocks only when a finding is at or above the
    # threshold; below it passes-with-open-finding.
    minor = {
        "scope_sufficient": True,
        "checklist": [{"item": "x", "status": "fail"}],
        "findings": [{"id": "n1", "severity": "minor"}],
    }
    major = {
        "scope_sufficient": True,
        "checklist": [{"item": "x", "status": "fail"}],
        "findings": [{"id": "b1", "severity": "major"}],
    }
    assert not verdict_blocks(minor, reviewer="code-reviewer", blocking_severity="major")
    assert verdict_blocks(major, reviewer="code-reviewer", blocking_severity="major")
    # A stricter threshold blocks the minor too.
    assert verdict_blocks(minor, reviewer="code-reviewer", blocking_severity="minor")
    # A looser threshold lets the major pass-with-open.
    assert not verdict_blocks(major, reviewer="code-reviewer", blocking_severity="blocker")


def test_verdict_blocks_plan_review_uses_checklist_fail() -> None:
    # Plan review ignores finding severity and blocks on any checklist fail
    # (its findings are not tracked, so it must not relax).
    minor_fail = {
        "scope_sufficient": True,
        "checklist": [{"item": "x", "status": "fail"}],
        "findings": [{"id": "n1", "severity": "minor"}],
    }
    clean = {
        "scope_sufficient": True,
        "checklist": [{"item": "x", "status": "pass"}],
        "findings": [],
    }
    assert verdict_blocks(minor_fail, reviewer="plan-reviewer", blocking_severity="major")
    assert not verdict_blocks(clean, reviewer="plan-reviewer", blocking_severity="major")


def test_verdict_blocks_scope_insufficient_always_blocks() -> None:
    for reviewer in ("code-reviewer", "plan-reviewer"):
        assert verdict_blocks(
            {"scope_sufficient": False, "checklist": [], "findings": []},
            reviewer=reviewer,
            blocking_severity="major",
        )


def test_verdict_blocks_never_raises_on_malformed_shapes() -> None:
    # Non-list findings/checklist and unknown/non-scalar severities degrade to
    # non-blocking, never a crash (tolerant derive discipline).
    assert not verdict_blocks(
        {"findings": "oops", "checklist": "oops"},
        reviewer="code-reviewer",
        blocking_severity="major",
    )
    assert not verdict_blocks(
        {"findings": [{"id": "x", "severity": ["major"]}]},
        reviewer="code-reviewer",
        blocking_severity="major",
    )
