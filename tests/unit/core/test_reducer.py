"""Reducer tests — full-rebuild derive_state per lifecycle-event-model §3.8.

Pins the 5 invariants from §3.8.5:
1. Idempotent (same input → same output)
2. Rebuildable (the caches' round-trip is in tests/unit/store/; here we test idempotence)
3. Prefix consistency (state at N = derive(events[:N]))
4. Tolerant of truncated last line
5. event_counts excludes unknown event types
"""
import logging
from pathlib import Path

import pytest

from keepsail.core.change_log import ChangeLog
from keepsail.core.events import Actor, Event, serialize_event
from keepsail.core.reducer import derive_state, derive_state_from_lines
from keepsail.core.ulid import new_event_id
from keepsail.store import changes
from tests.change_logs import as_log, log


def _make_event(change_id: str, event_type: str = "intent_declared") -> Event:
    return Event(
        event_id=new_event_id(),
        type=event_type,
        change_id=change_id,
        timestamp="2026-05-27T10:00:00Z",
        actor=Actor(type="adapter", identifier="test"),
        framework="plain",
        payload={"description": "x"},
    )


@pytest.mark.parametrize("kind,payload,cleared", [
    ("code_review_failed", {}, True),
    ("review_verdict_recorded", {"reviewer": "code-reviewer", "outcome": "rejected"}, True),
    ("review_verdict_recorded", {"reviewer": "code-reviewer", "outcome": "approved"}, False),
])
def test_later_review_rejection_clears_no_review_decision(kind, payload, cleared):
    events = [_make_event("c1", kind) for kind in (
        "intent_declared", "plan_ready", "plan_approved", "implementation_started",
        "implementation_complete", "code_review_not_required",
    )]
    events[-1].payload.update(subject_id="code:subject")
    later = _make_event("c1", kind)
    later.payload.update(payload)
    state = derive_state_from_lines([serialize_event(e) for e in [*events, later]], _effective=True)
    assert (state["c1"].no_review_decision is None) is cleared


def _seed(tmp: Path, types: list[str], change_id: str = "c1") -> ChangeLog:
    for t in types:
        changes.emit(tmp, _make_event(change_id, t),
                     skip_validation=(t in ("implementation_complete",)))
    return changes.read(tmp, change_id)


def _write_events(f: Path, *events: Event) -> ChangeLog:
    """A raw log file holding `events` in order (no store, no validation) — for
    reducer tests whose stream the per-Change store would never hold (several
    Changes interleaved in one log)."""
    with f.open("a", encoding="utf-8", newline="") as fp:
        for ev in events:
            fp.write(serialize_event(ev) + "\n")
    return as_log(f)


def test_reducer_idempotent(tmp_path: Path):
    f = _seed(tmp_path, ["intent_declared", "plan_ready"])
    a = derive_state(f)
    b = derive_state(f)
    assert a == b


def test_reducer_prefix_consistency(tmp_path: Path):
    f = _seed(tmp_path, ["intent_declared", "plan_ready", "plan_approved"])
    full = derive_state(f)
    assert full["c1"].current_state == "PLAN_APPROVED"
    # rewriting with only first 2 events should produce AWAITING_PLAN_REVIEW
    prefix = tmp_path / "events.jsonl.prefix"
    prefix.write_text("\n".join(f.content.decode("utf-8").splitlines()[:2]) + "\n",
                      encoding="utf-8")
    assert derive_state(as_log(prefix))["c1"].current_state == "AWAITING_PLAN_REVIEW"


def test_reducer_skips_unknown_event_types(tmp_path: Path):
    changes.emit(tmp_path, _make_event("c1", "intent_declared"))
    f = log(tmp_path, "c1")
    # inject an unknown event by direct append (bypassing writer)
    with open(f, "a", encoding="utf-8") as fp:
        fp.write('{"event_id":"ev_x","type":"banana","change_id":"c1",'
                 '"timestamp":"2026-05-27T10:00:00Z","actor":{"type":"adapter","identifier":"x"},'
                 '"framework":"plain"}\n')
    state = derive_state(changes.read(tmp_path, "c1"))
    assert "banana" not in state["c1"].event_counts


def test_reducer_tolerant_to_partial_last_line(tmp_path: Path):
    changes.emit(tmp_path, _make_event("c1", "intent_declared"))
    f = log(tmp_path, "c1")
    with open(f, "a", encoding="utf-8") as fp:
        fp.write('{"event_id":"ev_y","type":"plan_re')  # truncated line, no newline
    state = derive_state(as_log(f, "c1", root=tmp_path))
    assert state["c1"].current_state == "INTENT_DECLARED"


def test_reducer_isolates_changes_by_id(tmp_path: Path):
    """Multi-change_id interleaved replay: per-change state must not bleed across changes."""
    # interleave two changes in one log value
    f = _write_events(
        tmp_path / "events.jsonl",
        _make_event("c1", "intent_declared"),
        _make_event("c2", "intent_declared"),
        _make_event("c1", "plan_ready"),
        _make_event("c2", "plan_ready"),
        _make_event("c1", "plan_approved"),
    )
    # c2 still in AWAITING_PLAN_REVIEW; c1 has advanced
    state = derive_state(f)
    assert state["c1"].current_state == "PLAN_APPROVED"
    assert state["c2"].current_state == "AWAITING_PLAN_REVIEW"
    assert state["c1"].event_counts == {"intent_declared": 1, "plan_ready": 1, "plan_approved": 1}
    assert state["c2"].event_counts == {"intent_declared": 1, "plan_ready": 1}


def test_reducer_illegal_transition_preserves_state(tmp_path: Path, caplog):
    """INVALID transition: current_state preserved, last_event_* updated, log.warning emitted."""
    changes.emit(tmp_path, _make_event("c1", "intent_declared"))
    # `merged` from INTENT_DECLARED is illegal (per transition table)
    # bypass emit-time validation to put it on disk
    changes.emit(tmp_path, _make_event("c1", "merged"), skip_validation=True,
                 historical_replay=True)
    with caplog.at_level(logging.WARNING, logger="keepsail.reducer"):
        state = derive_state(changes.read(tmp_path, "c1"))
    # state preserved at INTENT_DECLARED
    assert state["c1"].current_state == "INTENT_DECLARED"
    # last_event_* updated to the rejected event (audit trail)
    assert state["c1"].last_event_type == "merged"
    # warning emitted
    assert any("illegal transition" in r.message for r in caplog.records)


def test_reducer_clock_drift_warning_fires(tmp_path: Path, caplog):
    """Clock drift > threshold emits warning but does not reorder."""
    # craft two events with timestamps out of order by 10 minutes
    ev1 = Event(
        event_id=new_event_id(), type="intent_declared", change_id="c1",
        timestamp="2026-05-27T10:10:00Z",
        actor=Actor(type="adapter", identifier="test"),
        framework="plain", payload={},
    )
    ev2 = Event(
        event_id=new_event_id(), type="plan_ready", change_id="c1",
        timestamp="2026-05-27T10:00:00Z",  # 10 min EARLIER than ev1 (clock drift)
        actor=Actor(type="adapter", identifier="test"),
        framework="plain", payload={},
    )
    changes.emit(tmp_path, ev1)
    changes.emit(tmp_path, ev2)
    with caplog.at_level(logging.WARNING, logger="keepsail.reducer"):
        state = derive_state(changes.read(tmp_path, "c1"))
    # append order respected — plan_ready still moves state forward
    assert state["c1"].current_state == "AWAITING_PLAN_REVIEW"
    assert any("timestamp drift" in r.message for r in caplog.records)


def _ev(change_id: str, event_type: str, framework: str) -> Event:
    """Local helper — _make_event hardcodes framework='plain'; we need to vary it."""
    return Event(
        event_id=new_event_id(), type=event_type, change_id=change_id,
        timestamp="2026-05-27T10:00:00Z",
        actor=Actor(type="adapter", identifier="test"),
        framework=framework,  # type: ignore[arg-type]
        payload={},
    )


def test_reducer_preserves_framework_across_non_declaration_events(tmp_path: Path):
    """Non-declaration events (plan_ready, intent_abandoned, etc.) must NOT clobber framework.

    Bug context: CLI `change abandon` and sensor-emitted events default framework='plain'
    because their actor has no framework context. The reducer previously assigned
    cs.framework = ev.framework unconditionally, erasing the original framework choice
    from the derived state even though events.jsonl preserved it.
    """
    changes.emit(tmp_path, _ev("c1", "intent_declared", "openspec"))
    changes.emit(tmp_path, _ev("c1", "plan_ready", "plain"))       # sensor-emitted default
    changes.emit(tmp_path, _ev("c1", "intent_abandoned", "plain"))  # CLI-emitted default
    state = derive_state(changes.read(tmp_path, "c1"))
    assert state["c1"].framework == "openspec"


def test_reducer_intent_redeclared_can_change_framework(tmp_path: Path):
    """intent_redeclared IS allowed to update framework (user explicitly switches).

    Distinguishes the fix from a blanket 'never update framework after first event' —
    redeclaration is the canonical channel for switching frameworks mid-change.
    """
    changes.emit(tmp_path, _ev("c1", "intent_declared", "openspec"))
    changes.emit(tmp_path, _ev("c1", "intent_redeclared", "spec-kit"))
    state = derive_state(changes.read(tmp_path, "c1"))
    assert state["c1"].framework == "spec-kit"


def _raw_line(event_type: str, ts: object) -> str:
    """A hand-crafted events.jsonl line (bypasses EventWriter — the point is a
    stream the strict emit path would never produce)."""
    import json as _json
    return _json.dumps({
        "event_id": new_event_id(), "type": event_type, "change_id": "c1",
        "timestamp": ts, "actor": {"type": "adapter", "identifier": "test"},
        "framework": "plain", "payload": {},
    })


# F3 (review 2026-07-02): a non-str timestamp on a malformed-but-valid-JSON line
# used to crash the drift check (`.replace` on int, only ValueError caught) —
# violating the reducer's "TOLERANT, never raise" contract. Both crash shapes:

def test_reducer_skips_int_timestamp_line(tmp_path: Path):
    # shape (a): valid event, THEN the int-timestamp line (direct crash site)
    f = tmp_path / "events.jsonl"
    f.write_text(_raw_line("intent_declared", "2026-05-27T10:00:00Z") + "\n"
                 + _raw_line("plan_ready", 123) + "\n", encoding="utf-8")
    state = derive_state(as_log(f))  # must not raise
    assert state["c1"].current_state == "INTENT_DECLARED"
    assert "plan_ready" not in state["c1"].event_counts


def test_reducer_survives_int_timestamp_then_valid_event(tmp_path: Path):
    # shape (b): int-timestamp line FIRST — it used to detonate one line LATER,
    # as prev_ts of the next (valid) event.
    f = tmp_path / "events.jsonl"
    f.write_text(_raw_line("intent_declared", 123) + "\n"
                 + _raw_line("intent_declared", "2026-05-27T10:00:00Z") + "\n"
                 + _raw_line("plan_ready", "2026-05-27T10:01:00Z") + "\n", encoding="utf-8")
    state = derive_state(as_log(f))  # must not raise
    assert state["c1"].current_state == "AWAITING_PLAN_REVIEW"


def test_reducer_tolerates_mixed_naive_aware_timestamps(tmp_path: Path):
    """F11b (2026-07-03): a tz-less timestamp followed by an aware one (backward)
    must not raise — the old inline drift parse compared a naive datetime against
    an aware one and TypeError'd past its `except ValueError` guard. parse_ts now
    normalizes both to aware-UTC so the comparison is safe."""
    f = tmp_path / "events.jsonl"
    f.write_text(
        _raw_line("intent_declared", "2026-07-03T10:00:05") + "\n"        # naive
        + _raw_line("plan_ready", "2026-07-03T10:00:00+00:00") + "\n",    # aware, earlier
        encoding="utf-8",
    )
    state = derive_state(as_log(f))  # must not raise
    assert "c1" in state
    assert state["c1"].current_state == "AWAITING_PLAN_REVIEW"
