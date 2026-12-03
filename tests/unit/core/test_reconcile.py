"""The reconcile decision (pure) and its fingerprint."""

from __future__ import annotations

import pytest

from keepsail.core.reconcile import (
    fingerprint_bytes,
    reconcile_problems,
    validate_reconcile_note,
)


def test_fingerprint_ignores_checkout_line_ending_conversion() -> None:
    assert fingerprint_bytes(b"first\r\nsecond\r\n") == fingerprint_bytes(b"first\nsecond\n")


def decide(*, changed, head=None, base=None, notes=(), fps=None, text="h1"):
    head = {"d-a": {"src/a.py"}} if head is None else head
    base = head if base is None else base
    fps = {"src/a.py": "fp-a2", "src/b.py": "fp-b"} if fps is None else fps
    return [(p.record_id, p.reason) for p in reconcile_problems(
        tier2={"d-a": text}, head_anchors=head, base_anchors=base, changed=changed,
        fingerprints=fps, notes=notes)]


def note(anchors=None, text="h1"):
    return {"kind": "reconcile", "record_id": "d-a", "text_hash": text,
            "anchors": {"src/a.py": "fp-a2"} if anchors is None else anchors, "reason": "ok"}


def test_untouched_record_needs_nothing():
    assert decide(changed={"src/other.py"}) == []


def test_touched_record_without_a_note_is_missing():
    assert decide(changed={"src/a.py"}) == [("d-a", "missing")]


def test_a_matching_note_satisfies_it():
    assert decide(changed={"src/a.py"}, notes=[note()]) == []


def test_the_latest_note_must_match_the_code_and_the_text():
    assert decide(changed={"src/a.py"}, notes=[note(), note({"src/a.py": "fp-a1"})]) == [
        ("d-a", "stale")]
    assert decide(changed={"src/a.py"}, notes=[note(text="h0")]) == [("d-a", "stale")]


def test_a_note_covers_every_file_anchoring_the_record_at_head():
    head = {"d-a": {"src/a.py", "src/b.py"}}
    assert decide(changed={"src/a.py"}, head=head, notes=[note()]) == [("d-a", "stale")]
    full = note({"src/a.py": "fp-a2", "src/b.py": "fp-b"})
    assert decide(changed={"src/a.py"}, head=head, notes=[full]) == []


def test_removing_an_anchor_touches_the_record():
    assert decide(changed={"src/a.py"}, head={"d-a": {"src/b.py"}},
                  base={"d-a": {"src/a.py", "src/b.py"}}) == [("d-a", "missing")]


def test_a_rename_touches_through_either_end():
    # git reports both ends of a rename; the head file carries the anchor now.
    head = {"d-a": {"src/new.py"}}
    base = {"d-a": {"src/old.py"}}
    fps = {"src/new.py": "fp-new"}
    assert decide(changed={"src/old.py", "src/new.py"}, head=head, base=base, fps=fps) == [
        ("d-a", "missing")]
    renamed = note({"src/new.py": "fp-new"})
    assert decide(changed={"src/old.py", "src/new.py"}, head=head, base=base, fps=fps,
                  notes=[renamed]) == []


def test_note_shape_is_exact():
    validate_reconcile_note(note())
    with pytest.raises(ValueError):
        validate_reconcile_note({**note(), "extra": 1})
    with pytest.raises(ValueError):
        validate_reconcile_note({**note(), "reason": " "})
    # Empty anchors: the Change removed the record's last anchor.
    validate_reconcile_note({**note(), "anchors": {}})
    with pytest.raises(ValueError):
        validate_reconcile_note({**note(), "anchors": {"src/a.py": ""}})
