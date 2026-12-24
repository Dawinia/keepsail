"""Tests for the `keepsail report` CLI command (Stage 1 value report)."""
import json as _json

from click.testing import CliRunner

from keepsail.cli import main
from tests.change_logs import log, write_lines


def _seed(tmp_path, lines):
    (tmp_path / ".harness").mkdir(exist_ok=True)
    write_lines(tmp_path, lines)


def _imp(eid, change, ts, *, kind, source, total=None, **extra):
    evidence = {"evidence_id": eid, "kind": kind, "decision": "approve", "issuer": "owner",
                "subject_id": f"{kind}:s", "process": {"id": source, "version": "v1"}, **extra}
    if total is not None:
        evidence["usage"] = {"total_tokens": total}
    return _json.dumps({
        "event_id": eid, "type": "review_evidence_imported", "change_id": change,
        "timestamp": ts, "actor": {"type": "agent", "identifier": source},
        "framework": "plain", "payload": {"evidence": evidence},
    })


# --- Task 6: human rendering + registration ---


def test_report_human_shows_effect_and_bottom_line(tmp_path):
    _seed(tmp_path, [])
    result = CliRunner().invoke(main, ["--workspace", str(tmp_path), "report"])
    assert result.exit_code == 0
    assert "what it did for you" in result.output
    assert "partial metrics do not measure total verification/CI value" in result.output
    assert "review tokens: unknown" in result.output
    # CODX-003: an open finding must never be rendered as a user action.
    assert "acknowledged" not in result.output.lower()


# --- Task 7: brief + json ---


def test_report_brief_is_one_line(tmp_path):
    _seed(tmp_path, [])
    result = CliRunner().invoke(main, ["--workspace", str(tmp_path), "report", "--brief"])
    assert result.exit_code == 0
    assert result.output.strip().count("\n") == 0


def test_report_json_envelope_shape(tmp_path):
    _seed(tmp_path, [])
    result = CliRunner().invoke(main, ["--workspace", str(tmp_path), "--json", "report"])
    assert result.exit_code == 0
    env = _json.loads(result.output)
    assert env["command"] == "report"
    assert env["status"] == "pass"
    assert set(env.keys()) == {"command", "version", "status", "exit_code", "data", "errors"}
    assert "external_conclusions_imported" in env["data"]


# --- Cost breakdown (role x source) ---


def test_report_json_includes_cost_breakdown_rows(tmp_path):
    _seed(tmp_path, [
        _imp("e1", "c1", "2026-07-02T00:00:00Z", kind="plan", source="codex", total=620000),
    ])
    result = CliRunner().invoke(main, ["--workspace", str(tmp_path), "--json", "report"])
    assert result.exit_code == 0
    data = _json.loads(result.output)["data"]
    assert isinstance(data["cost_breakdown"], list)
    row = data["cost_breakdown"][0]
    assert set(row) >= {"role", "source", "change_id", "tokens", "outcome"}
    assert row["role"] == "plan"
    assert row["tokens"] == 620000


def test_report_human_shows_role_source_breakdown(tmp_path):
    _seed(tmp_path, [
        _imp("e1", "c1", "2026-07-02T00:00:00Z", kind="plan", source="codex", total=620000),
        _imp("e2", "c1", "2026-07-02T01:00:00Z", kind="plan", source="codex", total=310000),
    ])
    result = CliRunner().invoke(main, ["--workspace", str(tmp_path), "report"])
    assert result.exit_code == 0
    out = result.output
    assert "Review cost breakdown" in out
    assert "review-side" in out and "partial" in out          # caveat present
    assert [ln.split() for ln in out.splitlines() if ln.startswith("  plan/")] == [
        ["plan/codex", "930,000"]]


def test_report_human_breakdown_renders_all_groups_never_capped(tmp_path):
    # CODX-001: every role/source group must render, however many there are.
    _seed(tmp_path, [
        _imp("e1", "c1", "2026-07-02T00:00:00Z", kind="plan", source="codex", total=10),
        _imp("e2", "c1", "2026-07-02T00:01:00Z", kind="plan", source="claude", total=10),
        _imp("e3", "c1", "2026-07-02T00:02:00Z", kind="code", source="codex", total=10),
        _imp("e4", "c1", "2026-07-02T00:03:00Z", kind="code", source="claude", total=10),
        _imp("e5", "c1", "2026-07-02T00:04:00Z", kind="plan", source="gemini", total=10),
    ])
    result = CliRunner().invoke(main, ["--workspace", str(tmp_path), "report"])
    assert result.exit_code == 0
    assert "plan/gemini" in result.output          # 5th group not dropped
    # all 5 distinct role/source group lines render (3 plan + 2 code), no cap
    assert result.output.count("\n  plan/") == 3
    assert result.output.count("\n  code/") == 2


def test_report_human_omits_breakdown_when_no_review_runs(tmp_path):
    _seed(tmp_path, [])
    result = CliRunner().invoke(main, ["--workspace", str(tmp_path), "report"])
    assert result.exit_code == 0
    assert "Review cost breakdown" not in result.output


def test_report_human_breakdown_renders_unknown_tokens_as_dash(tmp_path):
    _seed(tmp_path, [
        _imp("e1", "c1", "2026-07-02T00:00:00Z", kind="code", source="claude"),   # no usage
    ])
    result = CliRunner().invoke(main, ["--workspace", str(tmp_path), "report"])
    assert result.exit_code == 0
    assert "—" in result.output          # unknown tokens shown as em dash, never 0


# --- Task 8: error handling ---


def test_report_without_harness_exits_no_config(tmp_path):
    result = CliRunner().invoke(main, ["--workspace", str(tmp_path), "report"])
    assert result.exit_code == 3  # EXIT_NO_CONFIG


def test_report_bad_since_is_ignored_not_crash(tmp_path):
    _seed(tmp_path, [])
    result = CliRunner().invoke(
        main, ["--workspace", str(tmp_path), "report", "--since", "not-a-date"]
    )
    assert result.exit_code == 0


# --- Stage 2: gate-held targets rendered honestly across all modes ---

from keepsail.cli.report import _bottom_line, _render_brief, _render_human  # noqa: E402
from keepsail.engineering.value_report import ValueReport  # noqa: E402


def _vr(**over):
    base = dict(
        since=None, until=None, changes_touched=1, undisclosed_bypasses=0, edits_blocked=0,
        review_tokens=0, armed_decisions=0,
    )
    base.update(over)
    return ValueReport(**base)


def test_human_render_shows_distinct_blocked_targets():
    out = _render_human(_vr(edits_blocked=3))
    assert "3 distinct out-of-lifecycle edit target" in out


def test_brief_render_shows_blocked_targets():
    # CODX-004/CODX-006: --brief must reflect the signal AND carry the unit.
    out = _render_brief(_vr(edits_blocked=2))
    assert "2 distinct target(s) held" in out


def test_bottom_line_counts_blocks_as_a_catch():
    out = _bottom_line(_vr(undisclosed_bypasses=0, edits_blocked=2))
    assert "no measurable catches" not in out
    assert "2" in out


def test_footnote_no_longer_claims_gate_leaves_no_trace():
    out = _render_human(_vr(edits_blocked=0))
    note = out.split("Note:")[1]
    assert "lifecycle gate" not in note


def _imp_with_cost(eid, change, ts, *, cost, total=100):
    extra = {} if cost is None else {"reported_cost_usd": cost}
    return _imp(eid, change, ts, kind="code", source="claude", total=total, **extra)


def test_report_human_shows_producer_reported_cost(tmp_path):
    _seed(tmp_path, [
        _imp_with_cost("e1", "c1", "2026-07-02T00:00:00Z", cost=1.340269),
        _imp_with_cost("e2", "c1", "2026-07-02T01:00:00Z", cost=0.659731),
    ])
    res = CliRunner().invoke(main, ["--workspace", str(tmp_path), "report"],
                             catch_exceptions=False)
    assert res.exit_code == 0
    assert "producer-reported cost: $2.00" in res.output
    assert "2/2 observable records" in res.output


def test_report_human_omits_cost_line_when_nobody_reported_one(tmp_path):
    """A `$0.00` line would read as 'this was free'. Omit it instead."""
    _seed(tmp_path, [_imp_with_cost("e1", "c1", "2026-07-02T00:00:00Z", cost=None)])
    res = CliRunner().invoke(main, ["--workspace", str(tmp_path), "report"],
                             catch_exceptions=False)
    assert res.exit_code == 0
    assert "producer-reported cost" not in res.output


# --- one reopen prints as one safe row, whatever its fields carry ---


def test_report_human_says_the_reason_is_unverified(tmp_path):
    """`--reason` records what was typed, not what was true — a known tax of the
    design. The surface that displays it has to say so, or it reads as a checked
    claim."""
    _seed(tmp_path, [_reopened("e1", "c1", "2026-08-09T10:00:00Z", reason="<why>")])
    res = CliRunner().invoke(main, ["--workspace", str(tmp_path), "report"],
                             catch_exceptions=False)
    assert res.exit_code == 0
    assert "<why>" in res.output          # a placeholder is rendered verbatim, not cleaned
    assert "verified by nothing" in res.output


def test_report_human_marks_the_timestamp_as_utc(tmp_path):
    """AUTH-002. The whole mechanism rests on a human falsifying the record from
    memory, and time is the field memory keys on. An unlabelled `10:18` read by
    someone who reopened at 18:18 local is their own act looking like a stranger's
    — the exact misreading the count exists to prevent.

    Marked rather than converted: `report` also runs in CI and in other people's
    shells, where "local" is a different answer for the same row.
    """
    _seed(tmp_path, [_reopened("e1", "c1", "2026-08-09T10:18:46Z", reason="mine")])
    res = CliRunner().invoke(main, ["--workspace", str(tmp_path), "report"],
                             catch_exceptions=False)
    assert res.exit_code == 0
    assert "2026-08-09 10:18 UTC" in res.output


def test_report_human_names_who_reopened(tmp_path):
    """AUTH-003. The row names the actor, not only `--json`.

    It matters most for the stated audience: with two people on a repo, rows with no
    name mean neither of them can falsify the ones that are not theirs.
    """
    _seed(tmp_path, [_reopened("e1", "c1", "2026-08-09T10:00:00Z", reason="mine")])
    res = CliRunner().invoke(main, ["--workspace", str(tmp_path), "report"],
                             catch_exceptions=False)
    assert res.exit_code == 0
    assert "someone@example.test" in res.output


def test_report_human_collapses_whitespace_that_would_forge_a_row(tmp_path):
    """AUTH-004. A `--reason` carrying a newline plus the row's leading spaces prints
    as two rows indistinguishable from two reopens — a forged row in the one
    surface the design calls the mechanism.

    Tabs collapse too, for the same reason: they forge column alignment just as well
    as a newline forges a row. The verbatim text survives in `--json`, which is where
    an audit reads it; the human view owes one row per reopen.
    """
    forged = "ok\n    2026-08-09 10:00  c1  code-reviewer  someone@example.test  routine"
    _seed(tmp_path, [_reopened("e1", "c1", "2026-08-09T10:00:00Z", reason=forged)])
    res = CliRunner().invoke(main, ["--workspace", str(tmp_path), "report"],
                             catch_exceptions=False)
    assert res.exit_code == 0
    rows = [ln for ln in res.output.splitlines() if "routine" in ln]
    assert len(rows) == 1, rows
    assert "ok 2026-08-09 10:00 c1 code-reviewer" in rows[0]   # collapsed, not dropped


def test_report_json_keeps_the_reason_exactly_as_typed(tmp_path):
    """The collapsing is a rendering concern only. `--json` is the audit surface and
    must still carry the bytes that were recorded."""
    forged = "ok\n    forged row"
    _seed(tmp_path, [_reopened("e1", "c1", "2026-08-09T10:00:00Z", reason=forged)])
    res = CliRunner().invoke(main, ["--json", "--workspace", str(tmp_path), "report"],
                             catch_exceptions=False)
    assert res.exit_code == 0
    assert _json.loads(res.output)["data"]["reopens"][0]["reason"] == forged


def test_report_human_marks_a_missing_reason_as_absent(tmp_path):
    """A reopen whose payload carried no reason must not render as a blank
    where the words go — that reads as 'approved, no comment'."""
    _seed(tmp_path, [_json.dumps({
        "event_id": "e1", "type": "implementation_invalidated", "change_id": "c1",
        "timestamp": "2026-08-09T10:00:00Z",
        "actor": {"type": "human", "identifier": "someone@example.test"},
        "framework": "plain", "payload": {"other": "x"},
    })])
    res = CliRunner().invoke(main, ["--workspace", str(tmp_path), "report"],
                             catch_exceptions=False)
    assert res.exit_code == 0
    assert "(no reason recorded)" in res.output


def test_report_human_treats_an_all_whitespace_reason_as_absent(tmp_path):
    """The AUTH-004 collapse opened this: `derive_reopens` maps `""` to None,
    but `"   "` is a truthy string that survives derivation and collapses to `""` at
    render time — a row with a blank where the words go, which reads as 'approved,
    no comment' rather than as nothing recorded.
    """
    _seed(tmp_path, [_reopened("e1", "c1", "2026-08-09T10:00:00Z", reason="  \t \n ")])
    res = CliRunner().invoke(main, ["--workspace", str(tmp_path), "report"],
                             catch_exceptions=False)
    assert res.exit_code == 0
    assert "(no reason recorded)" in res.output


def test_report_human_cannot_be_made_to_print_a_forged_row_by_any_field(tmp_path):
    """AUTH-005. The AUTH-004 hardening covered `reason` alone, but every field on the
    row is interpolated into the same single line. `actor` is the reachable vector:
    `resolve_identity`'s `KEEPSAIL_ACTOR` branch only strips the ends, so an
    interior newline survives into the record.

    One reopen must print as one row no matter which field carries the
    newline; `--json` keeps the bytes.
    """
    forged_actor = "me\n    2026-08-09 09:00 UTC  c1  code-reviewer  someone-else  routine"
    (tmp_path / ".harness").mkdir()
    # A newline cannot be in a Change's log directory name, so the forged
    # change_id is planted by hand inside Change c1's own log.
    path = log(tmp_path, "c1")
    path.parent.mkdir(parents=True)
    path.write_text(_json.dumps({
        "event_id": "e1", "type": "implementation_invalidated", "change_id": "c1\nsplit",
        "timestamp": "2026-08-09T10:00:00Z",
        "actor": {"type": "human", "identifier": forged_actor},
        "framework": "plain", "payload": {"reason": "ok\nthen"},
    }) + "\n", encoding="utf-8")
    res = CliRunner().invoke(main, ["--workspace", str(tmp_path), "report"],
                             catch_exceptions=False)
    assert res.exit_code == 0
    rows = [ln for ln in res.output.splitlines() if ln.startswith("    2026-08-09")]
    assert len(rows) == 1, rows


def test_report_human_keeps_an_unparseable_timestamp_on_one_row(tmp_path):
    """AUTH-005, the fallback branch: `_fmt_when` returns the raw string when the
    timestamp will not parse, which puts unfiltered event text on the row."""
    _seed(tmp_path, [_json.dumps({
        "event_id": "e1", "type": "implementation_invalidated", "change_id": "c1",
        "timestamp": "not-a-date\n    forged  row  here  now",
        "actor": {"type": "human", "identifier": "me"},
        "framework": "plain", "payload": {"reason": "ok"},
    })])
    res = CliRunner().invoke(main, ["--workspace", str(tmp_path), "report"],
                             catch_exceptions=False)
    assert res.exit_code == 0
    assert "not-a-date forged row here now  c1  me  ok" in res.output
    rows = [ln for ln in res.output.splitlines() if "forged" in ln]
    assert len(rows) == 1, rows


def test_report_human_row_survives_control_characters(tmp_path):
    """AUTH-008. `_one_line` collapsed whitespace, but `\\x1b` is not whitespace —
    `str.split()` splits on `str.isspace()` alone. A reason carrying `\\x1b[1A\\x1b[2K`
    moves the terminal cursor up and erases the row already printed
    above it, so one row can delete another from the display.

    Fixed as a whitelist, not a third blacklist: the two previous rounds each added
    one more excluded class and each missed the next. `str.isprintable()` is False
    for C0/C1 controls, bidi overrides, NBSP and the newlines and tabs of the earlier
    rounds all at once, and True for ordinary text in any script.
    """
    _seed(tmp_path, [_reopened(
        "e1", "c1", "2026-08-09T10:00:00Z", reason="quiet\x1b[1A\x1b[2Kgone",
    )])
    res = CliRunner().invoke(main, ["--workspace", str(tmp_path), "report"],
                             catch_exceptions=False)
    assert res.exit_code == 0
    assert "\x1b" not in res.output
    assert "quiet [1A [2Kgone" in res.output      # neutralised, not dropped


def test_report_human_row_survives_a_bidi_override(tmp_path):
    """AUTH-008, the other named vector: a right-to-left override reorders the
    characters after it, so a reason can display as text it does not contain."""
    _seed(tmp_path, [_reopened(
        "e1", "c1", "2026-08-09T10:00:00Z", reason="ok‮nwonknu",
    )])
    res = CliRunner().invoke(main, ["--workspace", str(tmp_path), "report"],
                             catch_exceptions=False)
    assert res.exit_code == 0
    assert "‮" not in res.output


def test_report_human_row_keeps_non_ascii_text_intact(tmp_path):
    """The whitelist must not be a latin-1 filter. Reasons are typed by humans in
    whatever language they think in, and this repo's own records are in Chinese."""
    _seed(tmp_path, [_reopened(
        "e1", "c1", "2026-08-09T10:00:00Z", reason="计划正文没变 只是扩 scope 🙂",
    )])
    res = CliRunner().invoke(main, ["--workspace", str(tmp_path), "report"],
                             catch_exceptions=False)
    assert res.exit_code == 0
    assert "计划正文没变 只是扩 scope 🙂" in res.output


def test_report_json_keeps_control_characters_as_recorded(tmp_path):
    """Neutralising is a rendering rule, exactly as the AUTH-004 note argues. The
    audit surface still carries what was recorded."""
    reason = "quiet\x1b[1A\x1b[2Kgone"
    _seed(tmp_path, [_reopened("e1", "c1", "2026-08-09T10:00:00Z", reason=reason)])
    res = CliRunner().invoke(main, ["--json", "--workspace", str(tmp_path), "report"],
                             catch_exceptions=False)
    assert res.exit_code == 0
    assert _json.loads(res.output)["data"]["reopens"][0]["reason"] == reason


# --- code-only-recovery: `implementation reopen` gets the same countable trace ---


def _reopened(eid, change, ts, *, reason="fold in two minor findings",
              actor="someone@example.test"):
    return _json.dumps({
        "event_id": eid, "type": "implementation_invalidated", "change_id": change,
        "timestamp": ts, "actor": {"type": "human", "identifier": actor},
        "framework": "plain", "payload": {"reason": reason},
    })


def test_report_human_shows_reopen_count_and_every_reason(tmp_path):
    """A verb that voids a passed code review needs a visible count: nothing verifies
    the reason, so a count a human can falsify from memory is the only check there is."""
    _seed(tmp_path, [
        _reopened("e1", "c1", "2026-08-11T10:18:46Z", reason="fold in AUTH-005/006"),
        _reopened("e2", "c2", "2026-08-11T11:10:38Z", reason="spotted a deadlock"),
    ])
    res = CliRunner().invoke(main, ["--workspace", str(tmp_path), "report"],
                             catch_exceptions=False)
    assert res.exit_code == 0
    assert "2 frozen implementation(s) returned to editing" in res.output
    assert "already passed" not in res.output   # CR-001: half of them had not
    # CR-004: a rule that holds at emit time, not a prediction the events cannot make.
    # A reopened change can be abandoned and never reviewed again.
    assert "requiring a new completion under the applicable delivery policy" in res.output
    assert "sending the change back through code review" not in res.output
    assert "fold in AUTH-005/006" in res.output
    assert "spotted a deadlock" in res.output
    assert "c1" in res.output and "c2" in res.output


def test_report_human_states_zero_reopens_rather_than_omitting_the_line(tmp_path):
    """A human has to be able to tell "none recorded" from "the section isn't shown"."""
    _seed(tmp_path, [])
    res = CliRunner().invoke(main, ["--workspace", str(tmp_path), "report"],
                             catch_exceptions=False)
    assert res.exit_code == 0
    assert "0 frozen implementation(s) returned to editing" in res.output


def test_report_reopen_row_survives_a_newline_in_any_field(tmp_path):
    """One reopen prints as one row: a reason carrying a newline would otherwise
    forge a second, and the count would stop matching what the reader can see."""
    _seed(tmp_path, [
        _reopened("e1", "c1", "2026-08-11T10:18:46Z", reason="line one\nline two"),
    ])
    res = CliRunner().invoke(main, ["--workspace", str(tmp_path), "report"],
                             catch_exceptions=False)
    rows = [ln for ln in res.output.splitlines() if "line one" in ln or "line two" in ln]
    assert len(rows) == 1
    assert "line one line two" in rows[0]


def test_report_reopen_without_a_reason_reads_as_absent(tmp_path):
    _seed(tmp_path, [_json.dumps({
        "event_id": "e1", "type": "implementation_invalidated", "change_id": "c1",
        "timestamp": "2026-08-11T10:18:46Z",
        "actor": {"type": "human", "identifier": "someone@example.test"},
        "framework": "plain", "payload": {},
    })])
    res = CliRunner().invoke(main, ["--workspace", str(tmp_path), "report"],
                             catch_exceptions=False)
    assert "(no reason recorded)" in res.output


def test_report_json_carries_every_reopen_record(tmp_path):
    _seed(tmp_path, [
        _reopened("e1", "c1", "2026-08-11T10:18:46Z"),
        _reopened("e2", "c1", "2026-08-11T11:10:38Z", reason="and again"),
    ])
    res = CliRunner().invoke(main, ["--workspace", str(tmp_path), "--json", "report"],
                             catch_exceptions=False)
    data = _json.loads(res.output)["data"]
    assert data["reopens_total"] == 2
    # Not deduped: two identical acts are two acts, and collapsing them would
    # understate in the direction that hides the abuse the count exists to expose.
    assert [r["reason"] for r in data["reopens"]] == [
        "fold in two minor findings", "and again",
    ]


def test_report_reads_no_change_log_once_the_summaries_are_current(tmp_path, monkeypatch):
    """Plan C1.2: report is a listing command; it uses the per-Change summaries,
    so once they are current it opens no Change log."""
    import io
    from pathlib import Path

    _seed(tmp_path, [
        _imp("e1", "c1", "2026-07-01T00:00:00Z", kind="code", source="codex", total=100),
        _imp("e2", "c2", "2026-07-02T00:00:00Z", kind="plan", source="claude", total=50),
    ])
    first = CliRunner().invoke(main, ["--workspace", str(tmp_path), "--json", "report"],
                               catch_exceptions=False)
    assert first.exit_code == 0, first.output
    opened: list[str] = []
    real_open = io.open

    def tracking_open(file, *args, **kwargs):
        if Path(str(file)).name == "events.jsonl":
            opened.append(str(file))
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(io, "open", tracking_open)
    try:
        again = CliRunner().invoke(main, ["--workspace", str(tmp_path), "--json", "report"],
                                   catch_exceptions=False)
    finally:
        monkeypatch.setattr(io, "open", real_open)
    assert again.exit_code == 0, again.output
    assert opened == []
    assert _json.loads(again.output)["data"]["review_tokens"] == 150
    assert again.output == first.output
