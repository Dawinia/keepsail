from pathlib import Path

import pytest

from keepsail.core.emit_validation import (
    OrderingViolation,
    find_ordering_violations,
)
from keepsail.core.writer import EmitPreconditionError, EventWriter
from tests.unit.core.test_writer import _make_event


def test_local_rejection_is_not_detectable_if_candidate_omits_it(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from keepsail.core import emit_validation, no_review, reducer
    from keepsail.core.attestation_format import _validate_historical_review_failures
    from keepsail.core.events import serialize_event

    events = tmp_path / ".harness" / "events.jsonl"
    events.parent.mkdir()
    failed = _make_event("c1", "code_review_failed")
    failed.payload["code_subject"] = {"subject_id": "code:subject"}
    events.write_text(serialize_event(failed) + "\n", encoding="utf-8")
    no_review_event = _make_event("c1", "code_review_not_required")
    no_review_event.payload.update(subject_id="code:subject", trusted_base="base")
    state = SimpleNamespace(effective_approval=None, current_code_subject={})
    monkeypatch.setattr(reducer, "derive_state", lambda _: {"c1": state})
    monkeypatch.setattr(emit_validation, "validate_authority_context", lambda *a, **kw: None)
    monkeypatch.setattr(emit_validation, "recognition_contract_active", lambda _: False)
    monkeypatch.setattr(emit_validation, "resolve_contract_base", lambda _, **__: "base")
    monkeypatch.setattr(no_review, "verify_no_review_binding", lambda *a: None)
    with pytest.raises(EmitPreconditionError, match="local history contains"):
        emit_validation._validate_authority(events, no_review_event)
    # The offline index cannot distinguish an omitted failure from no failure.
    _validate_historical_review_failures([], "c1", "code:subject")


def test_emit_plan_ready_without_intent_declared_rejected(tmp_path: Path):
    w = EventWriter(tmp_path / "events.jsonl")
    with pytest.raises(EmitPreconditionError) as exc:
        w.emit(_make_event("c1", "plan_ready"))
    assert "plan_ready" in str(exc.value)
    assert "INTENT_DECLARED" in str(exc.value) or "intent_declared" in str(exc.value)


def test_emit_implementation_complete_needs_no_prior_verification(tmp_path: Path):
    # plan C3.2: completion no longer requires a recorded verification.
    w = EventWriter(tmp_path / "events.jsonl")
    w.emit(_make_event("c1", "intent_declared"))
    w.emit(_make_event("c1", "plan_ready"))
    w.emit(_make_event("c1", "plan_approved"))
    w.emit(_make_event("c1", "implementation_started"))
    w.emit(_make_event("c1", "implementation_complete"))
    assert (tmp_path / "events.jsonl").read_text().count("\n") == 5


def test_emit_code_review_not_required_still_needs_completion(tmp_path: Path):
    w = EventWriter(tmp_path / "events.jsonl")
    for t in ("intent_declared", "plan_ready", "plan_approved", "implementation_started"):
        w.emit(_make_event("c1", t))
    with pytest.raises(EmitPreconditionError):
        w.emit(_make_event("c1", "code_review_not_required"))


def test_emit_valid_path_succeeds(tmp_path: Path):
    w = EventWriter(tmp_path / "events.jsonl")
    for t in [
        "intent_declared",
        "plan_ready",
        "plan_approved",
        "implementation_started",
        "verification_passed",
        "implementation_complete",
    ]:
        w.emit(_make_event("c1", t))
    assert (tmp_path / "events.jsonl").read_text().count("\n") == 6


# --------------------------------------------------------------------------- #
# find_ordering_violations — whole-stream validator
# --------------------------------------------------------------------------- #


def _seed_raw(tmp_path: Path, change_id: str, types: list[str]) -> Path:
    """Append a stream bypassing emit-time validation (so illegal seqs land on disk)."""
    f = tmp_path / "events.jsonl"
    w = EventWriter(f)
    for t in types:
        w.emit(_make_event(change_id, t), skip_validation=True, historical_replay=True)
    return f


def test_find_ordering_violations_clean_stream_is_empty(tmp_path: Path):
    f = _seed_raw(
        tmp_path,
        "c1",
        [
            "intent_declared",
            "plan_ready",
            "plan_approved",
            "implementation_started",
            "verification_passed",
            "implementation_complete",
        ],
    )
    assert find_ordering_violations(f, "c1") == []


def test_find_ordering_violations_missing_file_is_empty(tmp_path: Path):
    assert find_ordering_violations(tmp_path / "nope.jsonl", "c1") == []


def test_find_ordering_violations_plan_ready_without_intent(tmp_path: Path):
    # plan_ready as a FIRST event (no prior intent_declared) is illegal.
    f = _seed_raw(tmp_path, "c1", ["plan_ready"])
    violations = find_ordering_violations(f, "c1")
    assert len(violations) == 1
    v = violations[0]
    assert isinstance(v, OrderingViolation)
    assert v.event_type == "plan_ready"
    assert v.from_state is None
    # The offending event_id is captured for diagnostics.
    assert v.event_id
    assert "plan_ready" in v.reason


def test_find_ordering_violations_impl_complete_without_verification_is_clean(tmp_path: Path):
    # plan C3.2: implementation_complete has no verification prerequisite.
    f = _seed_raw(
        tmp_path,
        "c1",
        [
            "intent_declared",
            "plan_ready",
            "plan_approved",
            "implementation_started",
            "implementation_complete",
        ],
    )
    assert find_ordering_violations(f, "c1") == []


def test_find_ordering_violations_preserves_state_after_bad_event(tmp_path: Path):
    # An illegal `merged` from INTENT_DECLARED must NOT advance state — the
    # subsequent legal `plan_ready` should still validate cleanly.
    f = _seed_raw(
        tmp_path,
        "c1",
        ["intent_declared", "merged", "plan_ready"],
    )
    violations = find_ordering_violations(f, "c1")
    # Exactly one violation (the illegal `merged`); plan_ready is fine because
    # state was preserved at INTENT_DECLARED across the bad event.
    assert [v.event_type for v in violations] == ["merged"]
    assert violations[0].from_state == "INTENT_DECLARED"


def test_find_ordering_violations_tolerates_malformed_line(tmp_path: Path):
    f = _seed_raw(tmp_path, "c1", ["intent_declared", "plan_ready"])
    # Inject a truncated/garbage line — must be skipped, not crash.
    with open(f, "a") as fp:
        fp.write('{"event_id":"ev_bad","type":"plan_re')  # no newline, truncated
    assert find_ordering_violations(f, "c1") == []


def test_find_ordering_violations_filters_by_change_id(tmp_path: Path):
    f = tmp_path / "events.jsonl"
    w = EventWriter(f)
    # c1 is clean; c2 has an illegal first event. Only c2 should report.
    w.emit(_make_event("c1", "intent_declared"), skip_validation=True, historical_replay=True)
    w.emit(_make_event("c2", "plan_ready"), skip_validation=True, historical_replay=True)
    assert find_ordering_violations(f, "c1") == []
    c2 = find_ordering_violations(f, "c2")
    assert [v.event_type for v in c2] == ["plan_ready"]
