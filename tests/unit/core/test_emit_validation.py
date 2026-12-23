from pathlib import Path

import pytest

from keepsail.core.emit_validation import (
    EmitPreconditionError,
    OrderingViolation,
    find_ordering_violations,
)
from keepsail.core.events import Actor, Event, serialize_event
from keepsail.core.reducer import derive_state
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


def test_local_rejection_is_not_detectable_if_candidate_omits_it(tmp_path, monkeypatch):
    from keepsail.core import emit_validation, no_review
    from keepsail.core.attestation_format import _validate_historical_review_failures
    from keepsail.core.events import serialize_event

    events = tmp_path / ".harness" / "events.jsonl"
    events.parent.mkdir()
    failed = _make_event("c1", "code_review_failed")
    failed.payload["code_subject"] = {"subject_id": "code:subject"}
    events.write_text(serialize_event(failed) + "\n", encoding="utf-8")
    no_review_event = _make_event("c1", "code_review_not_required")
    no_review_event.payload.update(subject_id="code:subject", trusted_base="base")
    monkeypatch.setattr(emit_validation, "validate_authority_context", lambda *a, **kw: None)
    monkeypatch.setattr(emit_validation, "recognition_contract_active", lambda _: False)
    monkeypatch.setattr(emit_validation, "resolve_contract_base", lambda _, **__: "base")
    monkeypatch.setattr(no_review, "verify_no_review_binding", lambda *a: None)
    with pytest.raises(EmitPreconditionError, match="local history contains"):
        emit_validation._validate_authority(as_log(events, "c1", root=tmp_path),
                                            no_review_event, ledger_inputs=lambda: None)
    # The offline index cannot distinguish an omitted failure from no failure.
    _validate_historical_review_failures([], "c1", "code:subject")


def test_emit_plan_ready_without_intent_declared_rejected(tmp_path: Path):
    with pytest.raises(EmitPreconditionError) as exc:
        changes.emit(tmp_path, _make_event("c1", "plan_ready"))
    assert "plan_ready" in str(exc.value)
    assert "INTENT_DECLARED" in str(exc.value) or "intent_declared" in str(exc.value)


def test_emit_implementation_complete_needs_no_prior_verification(tmp_path: Path):
    # plan C3.2: completion no longer requires a recorded verification.
    for t in ("intent_declared", "plan_ready", "plan_approved", "implementation_started",
              "implementation_complete"):
        changes.emit(tmp_path, _make_event("c1", t))
    assert log(tmp_path, "c1").read_text(encoding="utf-8").count("\n") == 5


def test_emit_code_review_not_required_still_needs_completion(tmp_path: Path):
    for t in ("intent_declared", "plan_ready", "plan_approved", "implementation_started"):
        changes.emit(tmp_path, _make_event("c1", t))
    with pytest.raises(EmitPreconditionError):
        changes.emit(tmp_path, _make_event("c1", "code_review_not_required"))


def test_emit_valid_path_succeeds(tmp_path: Path):
    for t in [
        "intent_declared",
        "plan_ready",
        "plan_approved",
        "implementation_started",
        "verification_passed",
        "implementation_complete",
    ]:
        changes.emit(tmp_path, _make_event("c1", t))
    assert log(tmp_path, "c1").read_text(encoding="utf-8").count("\n") == 6


@pytest.mark.parametrize("conclusion", ["plan_approved", "plan_rejected"])
def test_old_contract_plan_conclusion_needs_a_revision_in_plan_approved(tmp_path, conclusion):
    for t in ("intent_declared", "plan_ready", "plan_approved"):
        changes.emit(tmp_path, _make_event("c1", t))
    before = log(tmp_path, "c1").read_bytes()
    with pytest.raises(EmitPreconditionError, match="no submitted revision") as exc:
        changes.emit(tmp_path, _make_event("c1", conclusion))
    assert "plan redeclare --plan" in str(exc.value)
    assert log(tmp_path, "c1").read_bytes() == before


@pytest.mark.parametrize("prior,conclusion,expected", [
    (("intent_declared", "plan_ready"), "plan_approved", "PLAN_APPROVED"),
    (("intent_declared", "plan_ready"), "plan_rejected", "PLAN_REJECTED"),
    (("intent_declared", "plan_ready", "plan_approved", "implementation_started"),
     "plan_approved", "IMPLEMENTATION_IN_PROGRESS"),
    (("intent_declared", "plan_ready", "plan_approved", "implementation_started"),
     "plan_rejected", "IMPLEMENTATION_IN_PROGRESS"),
])
def test_old_contract_plan_conclusions_in_other_states(tmp_path, prior, conclusion, expected):
    for t in (*prior, conclusion):
        changes.emit(tmp_path, _make_event("c1", t))
    state = derive_state(changes.read(tmp_path, "c1"))["c1"]
    assert (state.current_state, state.last_event_type) == (expected, conclusion)


# --------------------------------------------------------------------------- #
# find_ordering_violations — whole-stream validator
# --------------------------------------------------------------------------- #


def _seed_raw(tmp_path: Path, change_id: str, types: list[str]):
    """Append a stream bypassing emit-time validation (so illegal seqs land on disk);
    returns the Change's log value."""
    for t in types:
        changes.emit(tmp_path, _make_event(change_id, t), skip_validation=True,
                     historical_replay=True)
    return changes.read(tmp_path, change_id)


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
    assert find_ordering_violations(as_log(tmp_path / "nope.jsonl"), "c1") == []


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
    _seed_raw(tmp_path, "c1", ["intent_declared", "plan_ready"])
    # Inject a truncated/garbage line — must be skipped, not crash.
    with open(log(tmp_path, "c1"), "a", encoding="utf-8") as fp:
        fp.write('{"event_id":"ev_bad","type":"plan_re')  # no newline, truncated
    assert find_ordering_violations(changes.read(tmp_path, "c1"), "c1") == []


def test_find_ordering_violations_filters_by_change_id(tmp_path: Path):
    # One stream holding two Changes (the per-Change store never writes this; the
    # validator must still filter by change_id).
    raw = tmp_path / "events.jsonl"
    # c1 is clean; c2 has an illegal first event. Only c2 should report.
    raw.write_text(serialize_event(_make_event("c1", "intent_declared")) + "\n"
                   + serialize_event(_make_event("c2", "plan_ready")) + "\n", encoding="utf-8")
    f = as_log(raw)
    assert find_ordering_violations(f, "c1") == []
    c2 = find_ordering_violations(f, "c2")
    assert [v.event_type for v in c2] == ["plan_ready"]
