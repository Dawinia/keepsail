"""Tests for the Stage 1 value-report rollup (engineering/value_report.py).

Per docs/plans/2026-07-15-value-report-stage1.md. Each test seeds a synthetic
events.jsonl and asserts the rolled-up counts. The taxonomy contract (only
review + bypass-audit leave a realized-effect trace; every number can show a
negative; never fabricate) is the acceptance oracle.
"""
import json
from pathlib import Path

from keepsail.engineering.value_report import ValueReport, build_value_report
from tests.change_logs import as_log


def _write_events(tmp_path: Path, lines: list[str]) -> Path:
    f = tmp_path / "events.jsonl"
    f.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return f


def _bypass(eid, change, ts, type_="gate_bypassed"):
    return json.dumps({
        "event_id": eid, "type": type_, "change_id": change, "timestamp": ts,
        "actor": {"type": "sensor", "identifier": "gate"}, "framework": "plain",
        "payload": {"tool": "Write", "file": "x.py"},
    })


def _evidence(eid, change, ts, *, kind="code", source="codex", decision="approve", **extra):
    """One imported external conclusion; extra holds usage, reported_cost_usd, supersedes."""
    return _ev(eid, change, ts, "review_evidence_imported", {"evidence": {
        "evidence_id": eid, "kind": kind, "decision": decision, "issuer": "owner",
        "subject_id": f"{kind}:s", "process": {"id": source, "version": "v1"}, **extra}})


def _write_blocks(tmp_path: Path, records: list[dict]) -> None:
    """Seed the Stage-2 gate-blocks telemetry log under the workspace root."""
    d = tmp_path / ".harness"
    d.mkdir(exist_ok=True)
    (d / "gate-blocks.jsonl").write_text(
        "\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8",
    )


def _block(change, file, state, ts):
    return {"ts": ts, "change_id": change, "state": state, "tool": "Write",
            "file": file, "reason": "r", "gate": "pre-tool-use"}


# --- Task 1: skeleton + windowing ---


def test_empty_stream_yields_zeroed_report(tmp_path):
    events_file = tmp_path / "events.jsonl"  # does not exist
    report = build_value_report(
        as_log(events_file), since=None, until=None, workspace_root=tmp_path
    )
    assert isinstance(report, ValueReport)
    assert report.changes_touched == 0
    assert report.undisclosed_bypasses == 0
    assert report.review_tokens is None


def test_changes_touched_counts_distinct_change_ids_in_window(tmp_path):
    events_file = _write_events(tmp_path, [
        '{"event_id":"e1","type":"intent_declared","change_id":"c1","timestamp":"2026-07-01T00:00:00Z","actor":{"type":"human","identifier":"u"},"framework":"plain","payload":{}}',
        '{"event_id":"e2","type":"intent_declared","change_id":"c2","timestamp":"2026-07-10T00:00:00Z","actor":{"type":"human","identifier":"u"},"framework":"plain","payload":{}}',
        '{"event_id":"e3","type":"intent_declared","change_id":"c3","timestamp":"2026-06-01T00:00:00Z","actor":{"type":"human","identifier":"u"},"framework":"plain","payload":{}}',
    ])
    report = build_value_report(
        as_log(events_file), since="2026-07-01", until=None, workspace_root=tmp_path
    )
    assert report.changes_touched == 2  # c3 (June) excluded


# --- Task 3: order-aware undisclosed bypasses ---


def test_undisclosed_bypass_is_order_aware(tmp_path):
    events_file = _write_events(tmp_path, [
        _bypass("e1", "c1", "2026-07-02T00:00:00Z"),  # c1: undisclosed
        _bypass("e2", "c2", "2026-07-02T00:00:00Z"),  # c2: bypass...
        _bypass("e3", "c2", "2026-07-02T01:00:00Z", "gate_bypass_disclosed"),  # ...disclosed after
        _bypass("e4", "c3", "2026-07-02T00:00:00Z", "gate_bypass_disclosed"),  # c3: disclosed 1st
        _bypass("e5", "c3", "2026-07-02T02:00:00Z"),  # ...then a LATER bypass -> undisclosed
    ])
    report = build_value_report(
        as_log(events_file), since=None, until=None, workspace_root=tmp_path
    )
    assert report.undisclosed_bypasses == 2  # c1 + c3's post-disclosure bypass


# --- Task 4: review cost — tokens and usage coverage ---


def test_review_tokens_and_usage_coverage(tmp_path):
    events_file = _write_events(tmp_path, [
        _evidence("e1", "c1", "2026-07-02T00:00:00Z",
                  usage={"input_tokens": 100, "output_tokens": 20}),
        _evidence("e2", "c1", "2026-07-02T01:00:00Z", usage={"total_tokens": 300}),
        _evidence("e3", "c1", "2026-07-02T02:00:00Z"),   # no usage reported
    ])
    report = build_value_report(
        as_log(events_file), since=None, until=None, workspace_root=tmp_path
    )
    assert report.review_tokens == 420          # 120 + 300
    assert report.review_records_total == 3
    assert report.review_records_with_usage == 2
    assert report.review_component_subtotals == 1


# --- Cost breakdown (role x source) ---


def test_cost_breakdown_one_row_per_conclusion(tmp_path):
    events_file = _write_events(tmp_path, [
        _evidence("e1", "c1", "2026-07-02T00:00:00Z", kind="plan", source="codex",
                  decision="reject", usage={"total_tokens": 620000}),
        _evidence("e2", "c1", "2026-07-02T00:01:00Z", kind="plan", source="claude",
                  usage={"total_tokens": 580000}),
    ])
    report = build_value_report(
        as_log(events_file), since=None, until=None, workspace_root=tmp_path
    )
    rows = report.cost_breakdown
    assert len(rows) == 2
    codex = next(r for r in rows if r.source == "codex")
    assert codex.role == "plan"
    assert codex.change_id == "c1"
    assert codex.record_id == "e1"
    assert codex.tokens == 620000
    assert codex.outcome == "reject"


def test_cost_breakdown_missing_usage_is_none_not_zero(tmp_path):
    events_file = _write_events(tmp_path, [_evidence("e1", "c1", "2026-07-02T00:00:00Z")])
    report = build_value_report(
        as_log(events_file), since=None, until=None, workspace_root=tmp_path
    )
    assert report.cost_breakdown[0].tokens is None      # NOT 0 — usage not captured


def test_cost_breakdown_tolerates_a_minimal_conclusion(tmp_path):
    events_file = _write_events(tmp_path, [
        _ev("e1", "c1", "2026-07-02T00:00:00Z", "review_evidence_imported",
            {"evidence": {"usage": {"total_tokens": 100}}}),
    ])
    report = build_value_report(
        as_log(events_file), since=None, until=None, workspace_root=tmp_path
    )
    row = report.cost_breakdown[0]
    assert row.source == "unknown"
    assert row.record_id == "e1"
    assert row.tokens == 100


def test_cost_breakdown_respects_window(tmp_path):
    events_file = _write_events(tmp_path, [
        _evidence("e1", "c1", "2026-06-01T00:00:00Z", usage={"total_tokens": 1}),
        _evidence("e2", "c1", "2026-07-05T00:00:00Z", usage={"total_tokens": 1}),
    ])
    rows = build_value_report(
        as_log(events_file), since="2026-07-01", until=None, workspace_root=tmp_path
    ).cost_breakdown
    assert [r.record_id for r in rows] == ["e2"]   # June record excluded from breakdown too


# --- Task 5: armed decisions (footnote) ---


def test_armed_decisions_counts_ratified_with_check(tmp_path):
    dec_dir = tmp_path / "docs" / "knowledge"
    dec_dir.mkdir(parents=True)
    (dec_dir / "d-example.md").write_text(
        "---\nid: d-example\nstatus: ratified\n---\n\nBody.\n\n```check\ntrue\n```\n",
        encoding="utf-8",
    )
    events_file = tmp_path / "events.jsonl"
    report = build_value_report(
        as_log(events_file), since=None, until=None, workspace_root=tmp_path
    )
    assert report.armed_decisions == 1


# --- Code-review regressions ---


def test_date_only_until_includes_the_whole_day(tmp_path):
    # CODX-008: a same-day event later than midnight must be included by a
    # date-only --until (parse_ts gives midnight; the bound extends to end-of-day).
    events_file = _write_events(tmp_path, [_evidence("e1", "c1", "2026-07-10T15:00:00Z")])
    report = build_value_report(
        as_log(events_file), since=None, until="2026-07-10", workspace_root=tmp_path
    )
    assert report.changes_touched == 1            # not dropped by the midnight boundary
    assert report.external_conclusions_imported == 1


def test_non_dict_evidence_does_not_crash(tmp_path):
    # CLDX-001: a parseable event with a malformed payload must not crash the report.
    events_file = _write_events(tmp_path, [
        _ev("e1", "c1", "2026-07-02T00:00:00Z", "review_evidence_imported",
            {"evidence": "oops-not-a-dict"}),
    ])
    report = build_value_report(
        as_log(events_file), since=None, until=None, workspace_root=tmp_path
    )
    assert report.review_records_total == 1
    assert report.review_tokens is None


# --- Stage 2: gate-blocked edit targets (distinct floor) ---


def test_edits_blocked_counts_distinct_target_tuples(tmp_path):
    events_file = tmp_path / "events.jsonl"
    _write_blocks(tmp_path, [
        _block("c1", "a.py", "INTENT_DECLARED", "2026-07-16T00:00:00Z"),
        _block("c1", "a.py", "INTENT_DECLARED", "2026-07-16T00:00:01Z"),  # retry dup
        _block("c1", "b.py", "INTENT_DECLARED", "2026-07-16T00:00:02Z"),
    ])
    report = build_value_report(
        as_log(events_file), since=None, until=None, workspace_root=tmp_path
    )
    assert report.edits_blocked == 2  # (c1,a.py,S) collapses; (c1,b.py,S) distinct


def test_edits_blocked_respects_window(tmp_path):
    events_file = tmp_path / "events.jsonl"
    _write_blocks(tmp_path, [
        _block("c1", "a.py", "S", "2026-07-01T00:00:00Z"),
        _block("c1", "b.py", "S", "2026-07-20T00:00:00Z"),
        {"ts": "not-a-date", "change_id": "c1", "state": "S", "tool": "Write",
         "file": "c.py", "reason": "r", "gate": "g"},  # unparseable → excluded with a bound
    ])
    report = build_value_report(
        as_log(events_file), since="2026-07-15", until=None, workspace_root=tmp_path
    )
    assert report.edits_blocked == 1  # only the 2026-07-20 target; unparseable excluded


def test_edits_blocked_zero_when_no_log(tmp_path):
    events_file = tmp_path / "events.jsonl"
    report = build_value_report(
        as_log(events_file), since=None, until=None, workspace_root=tmp_path
    )
    assert report.edits_blocked == 0


def test_usage_tokens_counts_claude_cache_fields():
    """Cache reads are where reviewer CLIs actually bill. A real claude receipt has a
    near-empty input_tokens and millions of cache-read tokens; counting only
    input+output under-reports by ~86x."""
    from keepsail.engineering.value_report import usage_tokens

    assert usage_tokens({
        "input_tokens": 63,
        "output_tokens": 23320,
        "cache_creation_input_tokens": 110069,
        "cache_read_input_tokens": 2629763,
    }) == 63 + 23320 + 110069 + 2629763


def test_usage_tokens_does_not_add_the_codex_subset_key():
    """codex reports cached_input_tokens as a portion ALREADY INSIDE input_tokens.
    Adding it would inflate that producer's total by ~89%. The rule is per named
    key, never 'anything containing cache'."""
    from keepsail.engineering.value_report import usage_tokens

    assert usage_tokens({
        "input_tokens": 1007614,
        "cached_input_tokens": 898816,
        "output_tokens": 5903,
        "reasoning_output_tokens": 3166,
    }) == 1007614 + 5903


def test_usage_tokens_prefers_reported_total():
    from keepsail.engineering.value_report import usage_tokens

    assert usage_tokens({
        "total_tokens": 500,
        "input_tokens": 1,
        "cache_read_input_tokens": 999999,
    }) == 500


def test_usage_tokens_absent_usage_is_none_not_zero():
    from keepsail.engineering.value_report import usage_tokens

    assert usage_tokens(None) is None
    assert usage_tokens({}) is None
    assert usage_tokens("nope") is None


def test_usage_tokens_never_raises_on_junk_values():
    from keepsail.engineering.value_report import usage_tokens

    assert usage_tokens({"input_tokens": "x", "cache_read_input_tokens": None}) is None
    assert usage_tokens({"input_tokens": 10, "cache_read_input_tokens": "x"}) == 10
    assert usage_tokens({"input_tokens": True, "output_tokens": 5}) == 5


def test_report_sums_producer_reported_cost(tmp_path):
    """The producers state their own cost; the report adds those up and says so.
    It does not price tokens itself."""
    events_file = _write_events(tmp_path, [
        _evidence("e1", "c1", "2026-07-02T00:00:00Z", reported_cost_usd=1.340269),
        _evidence("e2", "c1", "2026-07-02T01:00:00Z", reported_cost_usd=0.659731),
    ])
    report = build_value_report(
        as_log(events_file), since=None, until=None, workspace_root=tmp_path
    )
    assert report.review_reported_cost_usd == 2.0
    assert report.review_records_with_reported_cost == 2


def test_report_reported_cost_is_none_when_no_record_reported_one(tmp_path):
    """None, not 0.0 — a report that shows $0.00 for uncaptured cost is lying."""
    events_file = _write_events(tmp_path, [
        _evidence("e1", "c1", "2026-07-02T00:00:00Z",
                  usage={"input_tokens": 10, "output_tokens": 5}),
    ])
    report = build_value_report(
        as_log(events_file), since=None, until=None, workspace_root=tmp_path
    )
    assert report.review_reported_cost_usd is None
    assert report.review_records_with_reported_cost == 0


def test_report_reported_cost_ignores_junk_values(tmp_path):
    events_file = _write_events(tmp_path, [
        _evidence("e1", "c1", "2026-07-02T00:00:00Z", reported_cost_usd="1.34"),
        _evidence("e2", "c1", "2026-07-02T01:00:00Z", reported_cost_usd=True),
        _evidence("e3", "c1", "2026-07-02T02:00:00Z", reported_cost_usd=0.5),
    ])
    report = build_value_report(
        as_log(events_file), since=None, until=None, workspace_root=tmp_path
    )
    assert report.review_reported_cost_usd == 0.5
    assert report.review_records_with_reported_cost == 1


def _reopen(eid, change, ts, *, reason="why", payload=None):
    return _ev(eid, change, ts, "implementation_invalidated",
               {"reason": reason} if payload is None else payload)


def test_reopens_are_not_deduped(tmp_path):
    """Every reopen counts separately even when two are identical in every field but
    their id: folding them together would report `1` for a human who acted twice."""
    events_file = _write_events(tmp_path, [
        _reopen("e1", "c1", "2026-08-09T10:00:00Z", reason="same words"),
        _reopen("e2", "c1", "2026-08-09T10:00:00Z", reason="same words"),
    ])
    report = build_value_report(
        as_log(events_file), since=None, until=None, workspace_root=tmp_path
    )
    assert report.reopens_total == 2


def test_reopen_with_no_recorded_reason_reads_as_absent_not_empty(tmp_path):
    """A malformed or reason-less payload must never render as an empty explanation.
    `None` is distinguishable downstream; `""` is not."""
    events_file = _write_events(tmp_path, [
        _reopen("e1", "c1", "2026-08-09T10:00:00Z", payload={"other": "x"}),
        _reopen("e2", "c1", "2026-08-09T11:00:00Z", payload={"reason": 17}),
        _reopen("e3", "c1", "2026-08-09T12:00:00Z", payload=["not", "a", "dict"]),
    ])
    report = build_value_report(
        as_log(events_file), since=None, until=None, workspace_root=tmp_path
    )
    assert report.reopens_total == 3
    assert [r.reason for r in report.reopens] == [None, None, None]


def test_reopens_respect_the_window(tmp_path):
    """Windowed like every other band: a `--since` that excludes a reopen must
    exclude it from the count too, or the number stops matching the window it is
    printed under."""
    events_file = _write_events(tmp_path, [
        _reopen("e1", "c1", "2026-07-01T10:00:00Z", reason="old"),
        _reopen("e2", "c1", "2026-08-09T10:00:00Z", reason="new"),
    ])
    report = build_value_report(
        as_log(events_file), since="2026-08-01", until=None, workspace_root=tmp_path
    )
    assert report.reopens_total == 1
    assert [r.reason for r in report.reopens] == ["new"]


def test_logs_of_different_changes_may_reuse_an_event_id(tmp_path):
    """An event id is unique within one Change's log only (plan C1.3): each log's
    completion transactions are expanded on their own, then the logs are joined."""
    from keepsail.core.completion_transaction import encode_completion
    from keepsail.core.events import Actor, Event

    common = dict(timestamp="2026-07-02T00:00:00Z",
                  actor=Actor(type="human", identifier="u"), framework="plain")
    first = tmp_path / "a" / "events.jsonl"
    first.parent.mkdir()
    first.write_text(json.dumps({
        "event_id": "shared", "type": "intent_declared", "change_id": "a",
        "timestamp": "2026-07-01T00:00:00Z", "actor": {"type": "human", "identifier": "u"},
        "framework": "plain", "payload": {}}) + "\n", encoding="utf-8")
    second = tmp_path / "b" / "events.jsonl"
    second.parent.mkdir()
    second.write_bytes(encode_completion([
        Event(event_id="shared", type="implementation_complete", change_id="b",
              payload={"code_subject": {"subject_id": "code:subject"}}, **common),
        Event(event_id="two", type="code_review_not_required", change_id="b",
              payload={"subject_id": "code:subject", "trusted_base": "a" * 40,
                       "policy_digest": "b" * 64, "reason": "outside review scope"}, **common),
    ]))
    report = build_value_report([as_log(first), as_log(second)], since=None, until=None,
                                workspace_root=tmp_path)
    assert report.changes_touched == 2


def _ev(eid, change, ts, type_, payload=None, actor=("human", "u")):
    return json.dumps({
        "event_id": eid, "type": type_, "change_id": change, "timestamp": ts,
        "actor": {"type": actor[0], "identifier": actor[1]}, "framework": "plain",
        "payload": payload or {},
    })


def test_bypass_window_membership_is_keyed_by_change_and_event_id(tmp_path):
    """Event ids are unique within one Change's log only (plan C1.3): an
    out-of-window bypass of one Change is not counted because another Change's
    event with the same id is in the window."""
    from tests.change_logs import write_lines

    (tmp_path / ".harness").mkdir()
    write_lines(tmp_path, [_bypass("e1", "a", "2026-07-01T00:00:00Z"),
                           _bypass("e1", "b", "2026-07-10T00:00:00Z")])
    from keepsail.store import changes

    report = build_value_report(changes.read_all(tmp_path), since="2026-07-05", until=None,
                                workspace_root=tmp_path)
    assert report.undisclosed_bypasses == 1


def _retired_lines() -> list[str]:
    """One record of each kind the retired review rounds wrote, on Changes a and d."""
    usage = {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 3}
    receipt = {"run_id": "run-1", "usage": usage, "reported_cost_usd": 0.25}
    verdict = {"findings": [{"id": "F1"}], "prior_findings": [{"id": "F0",
                                                               "disposition": "resolved"}]}
    return [
        _ev("s1", "a", "2026-07-02T00:00:00Z", "review_round_started",
            {"round_id": "rd1", "reviewer": "plan-reviewer",
             "runs": [{"run_id": "run-1", "source": "claude", "usage": usage}]}),
        _ev("r1", "a", "2026-07-02T01:00:00Z", "review_result_imported",
            {"round_id": "rd1", "reviewer": "code-reviewer", "run_id": "run-1",
             "receipt": receipt, "verdict": verdict}),
        _ev("f1", "a", "2026-07-02T02:00:00Z", "review_run_failed",
            {"round_id": "rd1", "run_id": "run-2", "receipt": receipt}),
        _ev("c1", "a", "2026-07-02T03:00:00Z", "review_round_closed",
            {"round_id": "rd1", "outcome": "rejected"}),
        _ev("b1", "a", "2026-07-02T04:00:00Z", "review_budget_exceeded",
            {"reviewer": "plan-reviewer", "attempted_round": 7}),
        _ev("au1", "a", "2026-07-02T05:00:00Z", "review_round_authorized", {"reason": "more"}),
        _ev("w1", "a", "2026-07-02T06:00:00Z", "review_verdict_recorded", {"outcome": "approved"}),
        _ev("d1", "d", "2026-07-20T00:00:00Z", "review_result_imported",
            {"round_id": "rd9", "reviewer": "code-reviewer", "run_id": "run-9",
             "receipt": receipt, "verdict": verdict}),
    ]


def _rich_lines() -> list[str]:
    return [
        _ev("i1", "a", "2026-07-01T00:00:00Z", "intent_declared", {"description": "a"}),
        _bypass("g1", "a", "2026-07-05T00:00:00Z"),
        _bypass("g2", "a", "2026-07-05T01:00:00Z", type_="gate_bypass_disclosed"),
        _bypass("g3", "a", "2026-07-06T00:00:00Z"),
        _ev("e1", "b", "2026-07-02T00:00:00Z", "intent_declared"),
        _ev("v1", "b", "2026-07-03T00:00:00Z", "review_evidence_imported",
            {"historical_only": True, "evidence": {
                "evidence_id": "ev-1", "kind": "code", "decision": "approve",
                "process": {"id": "codex-exec-review", "version": "3", "more": 1},
                "usage": {"input_tokens": 4}, "reported_cost_usd": 1.5,
                "subject_id": "code:s", "issuer": "owner", "supersedes": "ev-0",
                "original_evidence": {"text": "y" * 200}}}),
        _ev("v2", "b", "2026-07-03T00:00:00Z", "review_evidence_imported",
            {"evidence": {"evidence_id": "ev-1", "decision": "reject"}}),  # replay
        _ev("ro1", "b", "2026-07-05T01:00:00Z", "implementation_invalidated",
            {"reason": "why"}, actor=("human", "owner")),
        _ev("p1", "b", "2026-07-05T02:00:00Z", "plan_approved", {"skipped": True}),
        _ev("p2", "b", "2026-07-05T03:00:00Z", "code_review_passed", {"skipped": False}),
        _ev("t1", "c", "2026-08-01T00:00:00Z", "intent_declared"),
        _ev("t2", "c", "not-a-time", "plan_ready"),
    ]


def _files(root: Path, lines: list[str]) -> list:
    """The per-Change log values of these lines."""
    from keepsail.store import changes
    from tests.change_logs import write_lines

    (root / ".harness").mkdir(parents=True)
    write_lines(root, lines)
    return changes.read_all(root)


def test_retired_review_records_count_only_as_activity(tmp_path):
    """Plan 2026-12-24-retire-review-rounds, REPORT: records of the retired review
    rounds change no field but `changes_touched`, from logs and from summaries."""
    from dataclasses import asdict

    from keepsail.engineering.value_report import build_value_report_from_summaries
    from keepsail.store.changes import load_index

    failed = ("x1", "a", "2026-07-04T02:00:00Z", "code_review_failed")
    findings = {"verdict": {"findings": [{"id": "F9"}]}}
    declared = _ev("d0", "d", "2026-07-01T00:00:00Z", "intent_declared")
    plain = _files(tmp_path / "plain", [*_rich_lines(), _ev(*failed), declared])
    mixed = _files(tmp_path / "mixed", [*_rich_lines(), _ev(*failed, findings), declared,
                                        *_retired_lines()])
    _, summaries = load_index(tmp_path / "mixed")
    for since, until, touched in [
        (None, None, 4),
        ("2026-07-15", "2026-07-25", 1),  # only d's retired record
        ("2026-07-10", "2026-07-19", 0),
        ("2026-07-21", "2026-07-25", 0),
    ]:
        window = {"since": since, "until": until, "workspace_root": tmp_path}
        want = {**asdict(build_value_report(plain, **window)), "changes_touched": touched}
        assert asdict(build_value_report(mixed, **window)) == want, window
        assert asdict(build_value_report_from_summaries(summaries, **window)) == want, window


def test_a_summary_of_the_previous_version_is_folded_again(tmp_path):
    """Version 1 counted a replayed import of a retired run once and dropped the time
    of the replay. The report must not depend on which version wrote the summary."""
    import json

    from keepsail.engineering.value_report import build_value_report_from_summaries
    from keepsail.store import _layout, _summary
    from keepsail.store.changes import load_index

    run = {"run_id": "run-1", "receipt": {"run_id": "run-1", "usage": {"total_tokens": 9}}}
    _files(tmp_path, [
        _ev("d0", "d", "2026-07-01T00:00:00Z", "intent_declared"),
        _ev("r1", "d", "2026-07-10T00:00:00Z", "review_result_imported", run),
        _ev("r2", "d", "2026-07-20T00:00:00Z", "review_result_imported", run),
    ])
    load_index(tmp_path)
    path = _layout.change_summary(tmp_path, "d")
    current = json.loads(path.read_text(encoding="utf-8"))
    old = {name: value for name, value in current.items() if name != "checksum"}
    old["report"] = {
        "version": "report-summary/v1", "acceptance": None,
        "other_ts": ["2026-07-01T00:00:00Z"],
        "events": [{"id": "r1", "type": "review_result_imported", "payload": run,
                    "ts": "2026-07-10T00:00:00Z", "actor": ["agent", "u"]}]}
    path.write_text(json.dumps(_summary.sealed(old)), encoding="utf-8")

    _, summaries = load_index(tmp_path)
    for since, touched in (("2026-07-10", 1), ("2026-07-15", 1), ("2026-07-21", 0)):
        report = build_value_report_from_summaries(
            summaries, since=since, until=None, workspace_root=tmp_path)
        assert report.changes_touched == touched, since
        assert report.review_records_total == 0 and report.review_tokens is None
    assert json.loads(path.read_text(encoding="utf-8")) == current


def test_report_summaries_reproduce_the_report_over_full_logs(tmp_path):
    """Plan C1.2: report reads per-Change summaries; they carry
    exactly the facts the report needs, so the result equals the full-log one."""
    from dataclasses import asdict

    from keepsail.core.completion_transaction import encode_completion
    from keepsail.core.events import Actor, Event
    from keepsail.engineering.value_report import build_value_report_from_summaries
    from keepsail.store import changes
    from keepsail.store.changes import load_index
    from tests.change_logs import log, write_lines

    (tmp_path / ".harness").mkdir()
    write_lines(tmp_path, _rich_lines())
    common = dict(timestamp="2026-07-06T00:00:00Z", change_id="b",
                  actor=Actor(type="human", identifier="u"), framework="plain")
    with log(tmp_path, "b").open("ab") as handle:
        handle.write(encode_completion([
            Event(event_id="n0", type="implementation_complete",
                  payload={"code_subject": {"subject_id": "code:s"}}, **common),
            Event(event_id="n1", type="code_review_not_required",
                  payload={"subject_id": "code:s", "trusted_base": "a" * 40,
                           "policy_digest": "b" * 64, "reason": "outside review scope"},
                  **common)]))
    _, summaries = load_index(tmp_path)
    assert set(summaries) == {"a", "b", "c"}
    for since, until in [(None, None), ("2026-07-03", None), (None, "2026-07-04"),
                         ("2026-07-04", "2026-07-05"), ("2026-07-07", "2026-07-31")]:
        full = build_value_report(changes.read_all(tmp_path), since=since, until=until,
                                  workspace_root=tmp_path)
        compact = build_value_report_from_summaries(summaries, since=since, until=until,
                                                    workspace_root=tmp_path)
        assert asdict(compact) == asdict(full), (since, until)
        if since is None and until is None:  # the fixture exercises every fact
            assert full.no_review_decisions and full.reopens
            assert full.review_records_total == 1 and full.review_component_subtotals == 1
            assert full.review_tokens == 4 and full.review_reported_cost_usd == 1.5
            assert full.undisclosed_bypasses == 1 and full.external_approvals == 1
    assert full.changes_touched == 0
    assert build_value_report_from_summaries(
        summaries, since=None, until=None, workspace_root=tmp_path).changes_touched == 3
