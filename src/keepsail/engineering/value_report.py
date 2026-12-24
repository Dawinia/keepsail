"""Roll up the existing event stream into an honest summary (Stage 1).

Zero new event types: this module READS events.jsonl (plus the Stage-2 gate-block
telemetry log, `.harness/gate-blocks.jsonl`, for the ``edits_blocked`` floor) and
reuses core primitives. Placed in ``engineering/`` (not ``core/``) because it
composes review + decision loaders; ``engineering`` may import ``core``, preserving
d-keepsail-core-is-base.

Observation semantics are documented in docs/reporting.md. This is not a total
value score: gate telemetry and imported review conclusions have different coverage
and evidence limits. Event types this module does not name count only as activity
(``changes_touched``).
"""
from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from keepsail.core.change_log import ChangeLog
from keepsail.core.events import Event
from keepsail.core.parse_ts import parse_ts
from keepsail.core.report_facts import read_log_events, summary_events
from keepsail.store.gate_blocks import GateBlockRecord, read_blocks

# A bare `YYYY-MM-DD` upper bound means "through the end of that day" — parse_ts
# gives midnight, which would silently drop the rest of the day (CODX-008).
_DATE_ONLY_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


@dataclass(frozen=True)
class ValueReport:
    since: str | None
    until: str | None
    changes_touched: int
    # Band 1 - realized effect
    undisclosed_bypasses: int
    edits_blocked: int
    # Band 2 - cost
    review_tokens: int | None
    # footnote context
    armed_decisions: int
    # attribution - where the review tokens went (Step 1 of risk-tiered review)
    cost_breakdown: tuple[CostBreakdownRow, ...] = ()
    # Producer-stated cost. `None` means no record reported one — never 0.0, which would
    # read as "this was free". The harness never prices tokens itself.
    review_reported_cost_usd: float | None = None
    # Reopens, one record each: `implementation reopen` voids a code review the change
    # already passed, nothing verifies its `--reason`, and a count a human can falsify
    # from memory is the only check there is. Not deduped (see `derive_reopens`).
    reopens: tuple[ReopenRecord, ...] = ()
    reopens_total: int = 0
    # Coverage counts observable external evidence records, not calls.
    review_records_total: int = 0
    review_records_with_usage: int = 0
    review_records_with_reported_cost: int = 0
    review_component_subtotals: int = 0
    external_conclusions_imported: int = 0
    external_approvals: int = 0
    external_rejections: int = 0
    # External evidence does not prove an invocation count.
    review_invocations_total: int | None = None
    no_review_decisions: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class CostBreakdownRow:
    """One external evidence record in the window. None means usage unknown."""

    role: str
    source: str
    change_id: str
    tokens: int | None
    outcome: str
    record_type: str = "external_evidence"
    record_id: str = ""
    imported: bool = True
    reported_cost_usd: float | None = None
    component_subtotal: bool = False
    subject_id: str = ""
    issuer: str = ""
    process_version: str = ""
    historical_only: bool = False
    supersedes: str = ""


@dataclass(frozen=True)
class ReopenRecord:
    """One `implementation_invalidated` event, as recorded.

    `reason` is `None` when the payload carried none — `implementation reopen`
    requires the flag, so that only happens for a hand-written or imported event, and
    it must render as absent rather than as an empty explanation. It is the human's own
    words and nothing validates them; the rendering must say so.
    """

    change_id: str
    reason: str | None
    timestamp: str
    actor: str


def _read_all_events(logs: ChangeLog | Sequence[ChangeLog]) -> list[Event]:
    """Parse every event tolerantly (skip malformed), one Change log after another,
    each in append order — order within a Change is load-bearing for
    bypass-disclosure causality; no fact relates events of different Changes."""
    values = [logs] if isinstance(logs, ChangeLog) else list(logs)
    lines: list[str] = []
    for log in values:
        # Expanded per log: an event id is unique within one Change's log
        # only (plan C1.3), so completion transactions of different logs
        # must not be checked against each other.
        lines.extend(log.effective_lines)
    return read_log_events(lines)


def _ts_in_window(timestamp: str, lo: datetime | None, hi: datetime | None) -> bool:
    if lo is None and hi is None:
        return True
    ts = parse_ts(timestamp)
    if ts is None:
        return False
    return not ((lo is not None and ts < lo) or (hi is not None and ts > hi))


def _in_window(ev: Event, lo: datetime | None, hi: datetime | None) -> bool:
    """True if the event's timestamp is within [lo, hi]. With no bounds, always
    true. With a bound set, an unparseable timestamp cannot be placed -> excluded.
    """
    return _ts_in_window(ev.timestamp, lo, hi)


def _undisclosed_bypasses(windowed: list[Event], all_events: list[Event]) -> int:
    """Order-aware count: a `gate_bypassed` in the window is undisclosed when no
    `gate_bypass_disclosed` follows it on the same change (disclosure only covers
    bypasses BEFORE it)."""
    windowed_ids = {(e.change_id, e.event_id) for e in windowed}
    last_disclosure: dict[str, int] = {}
    for i, ev in enumerate(all_events):
        if ev.type == "gate_bypass_disclosed":
            last_disclosure[ev.change_id] = i
    count = 0
    for i, ev in enumerate(all_events):
        if ev.type != "gate_bypassed" or (ev.change_id, ev.event_id) not in windowed_ids:
            continue
        if i > last_disclosure.get(ev.change_id, -1):  # no disclosure after this bypass
            count += 1
    return count


def _edits_blocked(
    records: list[GateBlockRecord], lo: datetime | None, hi: datetime | None
) -> int:
    """Distinct out-of-lifecycle edit targets the gate held in the window, deduped
    by ``(change_id, file, state)``.

    Raw block records are append-only and duplicate on agent retries; the honest
    count is DISTINCT edit targets, not raw block events — a deliberate
    conservative floor that UNDER-counts (retries collapse), never inflates (we
    record no edit content, so a retry cannot be told from a genuinely separate
    edit to the same file in the same state). A record whose ts can't be placed is
    excluded when a window bound is set (mirrors ``_in_window``).
    """
    seen: set[tuple[str, str | None, str]] = set()
    for r in records:
        if lo is not None or hi is not None:
            ts = parse_ts(r.ts)
            if ts is None or (lo is not None and ts < lo) or (hi is not None and ts > hi):
                continue
        seen.add((r.change_id, r.file, r.state))
    return len(seen)


def _honest_int(value: object) -> int | None:
    """An integer a producer actually reported, else None.

    `bool` is excluded deliberately: `isinstance(True, int)` holds in Python, so a
    JSON `true` landing in a numeric usage field would otherwise be counted as one
    token. A nonsense value must read as 'not captured', never as a small number.
    """
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


# Cache keys that are ADDITIONAL to `input_tokens`. Summed by name, never by
# pattern — the two shipped producers disagree and a "looks like cache" rule would
# be wrong for one of them:
#
#   claude  input_tokens: 63          cache_read_input_tokens: 2,629,763   -> additive
#   codex   input_tokens: 1,007,614   cached_input_tokens:       898,816   -> ALREADY INSIDE
#
# Adding codex's key would inflate its total by ~89%; leaving it alone is already
# correct. codex's `reasoning_output_tokens` also stays uncounted — a few thousand
# against a million is below the resolution this number serves.
_ADDITIVE_CACHE_KEYS = ("cache_read_input_tokens", "cache_creation_input_tokens")
_SUMMED_USAGE_KEYS = ("input_tokens", "output_tokens", *_ADDITIVE_CACHE_KEYS)


def usage_tokens(usage: object) -> int | None:
    """Best-effort token total from a producer-reported usage dict. None if absent.

    Prefer an explicit total; else sum the named keys; else None. NEVER guess from
    arbitrary keys — an unknown shape must read as 'not captured', never fabricate.
    """
    if not isinstance(usage, dict):
        return None
    total = _honest_int(usage.get("total_tokens"))
    if total is not None:
        return total
    known = [
        value
        for value in (_honest_int(usage.get(key)) for key in _SUMMED_USAGE_KEYS)
        if value is not None
    ]
    return sum(known) if known else None


def _reported_cost(evidence: dict[str, Any]) -> float | None:
    """A cost the producer stated about itself, else None. Never derived."""
    value = evidence.get("reported_cost_usd")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        cost = float(value)
    except OverflowError:
        return None
    return cost if math.isfinite(cost) and cost >= 0 else None


def _review_cost(rows: tuple[CostBreakdownRow, ...]) -> tuple[int | None, float | None]:
    """Recorded subtotals only; absent data stays unknown."""
    tokens = [row.tokens for row in rows if row.tokens is not None]
    costs = [row.reported_cost_usd for row in rows if row.reported_cost_usd is not None]
    return sum(tokens) if tokens else None, sum(costs) if costs else None


def _cost_breakdown(events: list[Event]) -> tuple[CostBreakdownRow, ...]:
    """One row per external evidence record in the window, never usage from outside it.

    Opaque original_evidence is never parsed for usage, findings or guessed invocations.
    """
    rows: dict[tuple[str, str], CostBreakdownRow] = {}
    for ev in events:
        if ev.type != "review_evidence_imported":
            continue
        payload = ev.payload
        evidence = payload.get("evidence")
        if not isinstance(evidence, dict):
            evidence = {}
        identity = str(evidence.get("evidence_id") or ev.event_id)
        process = evidence.get("process")
        process = process if isinstance(process, dict) else {}
        usage = evidence.get("usage")
        tokens = usage_tokens(usage)
        rows[(ev.change_id, identity)] = CostBreakdownRow(
            role=str(evidence.get("kind") or "unknown"),
            source=str(process.get("id") or "unknown"), change_id=ev.change_id,
            tokens=tokens, outcome=str(evidence.get("decision") or "unknown"),
            record_id=identity, reported_cost_usd=_reported_cost(evidence),
            component_subtotal=(tokens is not None and isinstance(usage, dict)
                                and _honest_int(usage.get("total_tokens")) is None),
            subject_id=str(evidence.get("subject_id") or ""),
            issuer=str(evidence.get("issuer") or "unknown"),
            process_version=str(process.get("version") or "unknown"),
            historical_only=payload.get("historical_only") is True,
            supersedes=str(evidence.get("supersedes") or ""),
        )
    return tuple(rows.values())


def derive_reopens(events: list[Event]) -> tuple[ReopenRecord, ...]:
    """Every `implementation_invalidated` in these events, in append order.

    Not deduped: each event is one deliberate act, and collapsing two identical
    reopens would report `1` for someone who voided two reviews. Never raises — a
    malformed payload yields a record with `reason=None` rather than being dropped,
    because a lost reopen is the one failure this count cannot tolerate.
    """
    out: list[ReopenRecord] = []
    for ev in events:
        if ev.type != "implementation_invalidated":
            continue
        payload = ev.payload if isinstance(ev.payload, dict) else {}
        reason = payload.get("reason")
        out.append(ReopenRecord(
            change_id=ev.change_id,
            reason=reason if isinstance(reason, str) and reason else None,
            timestamp=ev.timestamp,
            actor=ev.actor.identifier if ev.actor is not None else "unknown",
        ))
    return tuple(out)


def _armed_decisions(workspace_root: Path) -> int:
    """Ratified decisions carrying an executable check (bite-test). Best-effort:
    any load error -> 0 (the footnote must never crash the report)."""
    try:
        from keepsail.core.decisions import load_decisions
        decisions, _errors = load_decisions(workspace_root)
    except Exception:
        return 0
    return sum(1 for d in decisions if d.status == "ratified" and d.check is not None)


def build_value_report(
    logs: ChangeLog | Sequence[ChangeLog],
    *,
    since: str | None,
    until: str | None,
    workspace_root: Path,
) -> ValueReport:
    """The report over Change log values (read in full)."""
    return _build(_read_all_events(logs), [], since=since, until=until,
                  workspace_root=workspace_root)


def build_value_report_from_summaries(
    summaries: Mapping[str, object],
    *,
    since: str | None,
    until: str | None,
    workspace_root: Path,
) -> ValueReport:
    """The report over the per-Change report summaries kept in each Change's
    derived summary.json (core.report_facts); no Change log is read (plan C1.2)."""
    events: list[Event] = []
    other: list[tuple[str, str]] = []
    for change_id in sorted(summaries):
        rebuilt, timestamps = summary_events(change_id, summaries[change_id])
        events.extend(rebuilt)
        other.extend(timestamps)
    return _build(events, other, since=since, until=until, workspace_root=workspace_root)


def _build(
    all_events: list[Event],
    other_timestamps: list[tuple[str, str]],
    *,
    since: str | None,
    until: str | None,
    workspace_root: Path,
) -> ValueReport:
    lo = parse_ts(since) if since else None
    hi = parse_ts(until) if until else None
    if hi is not None and until is not None and _DATE_ONLY_RE.fullmatch(until.strip()):
        # Date-only upper bound is inclusive of the whole day (the CLI/docs promise
        # events "on/before this ISO date"); extend midnight to end-of-day (CODX-008).
        hi = hi.replace(hour=23, minute=59, second=59, microsecond=999999)
    windowed = [e for e in all_events if _in_window(e, lo, hi)]
    touched = {e.change_id for e in windowed} | {
        change_id for change_id, ts in other_timestamps if _ts_in_window(ts, lo, hi)}
    block_records = read_blocks(workspace_root)
    rows = _cost_breakdown(windowed)
    review_tokens, reported_cost = _review_cost(rows)
    reopens = derive_reopens(windowed)
    return ValueReport(
        since=since,
        until=until,
        changes_touched=len(touched),
        undisclosed_bypasses=_undisclosed_bypasses(windowed, all_events),
        edits_blocked=_edits_blocked(block_records, lo, hi),
        review_tokens=review_tokens,
        armed_decisions=_armed_decisions(workspace_root),
        cost_breakdown=rows,
        review_reported_cost_usd=reported_cost,
        reopens=reopens,
        reopens_total=len(reopens),
        review_records_total=len(rows),
        review_records_with_usage=sum(row.tokens is not None for row in rows),
        review_records_with_reported_cost=sum(row.reported_cost_usd is not None for row in rows),
        review_component_subtotals=sum(row.component_subtotal for row in rows),
        external_conclusions_imported=len(rows),
        external_approvals=sum(row.outcome == "approve" for row in rows),
        external_rejections=sum(row.outcome == "reject" for row in rows),
        no_review_decisions=tuple({"change_id": event.change_id, "timestamp": event.timestamp,
                                   **event.payload} for event in windowed
                                  if event.type == "code_review_not_required"),
    )
