"""Mixed-contract reports count observations, never invent executions or costs."""

import json
from pathlib import Path

from keepsail.cli.report import _render_brief, _render_human
from keepsail.engineering.value_report import build_value_report
from tests.change_logs import as_log


def event(eid, kind, payload, *, day="15", change="c"):
    return {
        "event_id": eid,
        "type": kind,
        "payload": payload,
        "change_id": change,
        "timestamp": f"2026-09-{day}T12:00:00Z",
        "framework": "plain",
        "actor": {"type": "agent", "identifier": "review"},
    }


def report(tmp_path: Path, events, **window):
    path = tmp_path / "events.jsonl"
    raw = "\n".join(json.dumps(e) for e in events).encode()
    path.write_bytes(raw)
    result = build_value_report(
        as_log(path), workspace_root=tmp_path, since=window.get("since"), until=window.get("until")
    )
    assert path.read_bytes() == raw
    return result


def external(eid="evidence-1", decision="approve", **extra):
    return {
        "evidence": {
            "evidence_id": eid,
            "kind": "code",
            "decision": decision,
            "subject_id": "code:exact",
            "issuer": "codex-subagent",
            "process": {"id": "codex-subagent-review", "version": "v1"},
            "original_evidence": {"findings": [{"id": "opaque"}], "usage": {"total_tokens": 999}},
            **extra,
        }
    }


def test_external_conclusions_do_not_prove_cost_or_invocations(tmp_path):
    evidence = external()
    r = report(
        tmp_path,
        [
            event("e", "review_evidence_imported", evidence),
            event("mirror", "code_review_passed", evidence),
        ],
    )
    assert r.external_conclusions_imported == r.external_approvals == 1
    assert r.review_records_total == 1
    assert r.review_tokens is r.review_reported_cost_usd is r.review_invocations_total is None
    row = r.cost_breakdown[0]
    assert (row.source, row.issuer, row.subject_id) == (
        "codex-subagent-review",
        "codex-subagent",
        "code:exact",
    )
    assert "external conclusion:" in _render_human(r)
    assert "invocations: unknown" in _render_human(r)
    assert "review tokens: unknown" in _render_human(r)
    assert "0/1 observable records" in _render_human(r)
    assert "unknown recorded review tokens" in _render_brief(r)


def test_replayed_conclusions_count_once_and_mirrors_do_not_count(tmp_path):
    new = event("new", "review_evidence_imported", external(usage={"total_tokens": 20}))
    reject = event(
        "reject",
        "review_evidence_imported",
        external(
            "evidence-2",
            "reject",
            supersedes="evidence-1",
            usage={"input_tokens": 10},
            reported_cost_usd=0,
        ),
    )
    r = report(
        tmp_path,
        [
            new,
            new,
            {**new, "event_id": "repeat-new"},
            reject,
            event("mirror", "code_review_failed", reject["payload"]),
            event("verify", "verification_failed", {"findings": ["not-an-independent-defect"]}),
        ],
    )
    assert r.review_records_total == 2
    assert r.cost_breakdown[0].source == "codex-subagent-review"
    assert (r.review_tokens, r.review_records_with_usage, r.review_component_subtotals) == (
        30,
        2,
        1,
    )
    assert r.review_reported_cost_usd == 0
    assert r.review_records_with_reported_cost == 1
    assert (r.external_approvals, r.external_rejections) == (1, 1)


def test_window_counts_conclusions_when_observed_not_replays(tmp_path):
    old = event(
        "old",
        "review_evidence_imported",
        external("evidence-0", usage={"total_tokens": 100}),
        day="10",
    )
    r = report(
        tmp_path,
        [
            old,
            {**old, "event_id": "replay", "timestamp": "2026-09-15T12:00:00Z"},
            event("new", "review_evidence_imported", external(usage={"total_tokens": 0})),
        ],
        since="2026-09-15",
    )
    assert r.review_tokens == 0
    assert r.review_records_with_usage == 1
    assert r.review_records_total == 1


def test_invalid_usage_is_unknown_and_explicit_zero_is_known(tmp_path):
    r = report(
        tmp_path,
        [
            event(
                str(i),
                "review_evidence_imported",
                external(str(i), usage={"total_tokens": value}, reported_cost_usd=value),
            )
            for i, value in enumerate([-1, True, "0", float("nan"), float("inf"), 0])
        ],
    )
    assert r.review_tokens == r.review_reported_cost_usd == 0
    assert r.review_records_with_usage == r.review_records_with_reported_cost == 1
    assert r.review_records_total == 6
