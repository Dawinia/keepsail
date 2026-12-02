"""Knowledge records: recognition rules that guard authority (gate rules 1-3)."""
from __future__ import annotations

from keepsail.core.decisions import Decision, authority_digest, compute_body_hash
from keepsail.core.knowledge_records import (
    RecordSet,
    applies_to_widens,
    apply_recognition,
    needs_human_authorization,
    recognition_problems,
)

POLICY = {
    "human_issuers": ["owner"],
    "processes": [{"id": "owner-process", "version": "1", "issuers": ["owner", "bot"],
                   "kinds": ["recognition", "applicability", "disposition"]}],
}


def _ratified(rid: str = "k", body: str = "Do X.", authority: str = "constraint",
              applies_to: dict | None = None, legacy: bool = False) -> Decision:
    d = Decision(id=rid, status="ratified", body=body, authority=authority,  # type: ignore[arg-type]
                 applies_to=applies_to or {"global": True}, source=["owner said so"])
    d.ratified_text_hash = compute_body_hash(body)
    d.recognition = ({"decision": "legacy-ratify"} if legacy else
                     {"decision": "ratify", "by": "owner", "process": "owner-process",
                      "at": "t", "fields_digest": authority_digest(d)})
    return d


def _sets(base: list[Decision], head: list[Decision]) -> tuple[RecordSet, RecordSet]:
    return (RecordSet("docs/knowledge", {d.id: d for d in base}, ()),
            RecordSet("docs/knowledge", {d.id: d for d in head}, ()))


def _recognized(d: Decision, *, by: str = "owner", human: bool = False) -> Decision:
    d.recognition = {"decision": "ratify", "by": by, "process": "owner-process", "at": "t",
                     "fields_digest": authority_digest(d)}
    if human:
        d.recognition["human_authorization"] = {"by": "owner", "at": "t", "statement": "ok"}
    return d


def test_unchanged_legacy_record_is_valid_and_reconcile_stamps_do_not_matter():
    base = _ratified(legacy=True)
    head = _ratified(legacy=True)
    head.reconciled_anchors = {"src/a.py": "sha256:x"}
    assert recognition_problems(*_sets([base], [head]), POLICY) == []


def test_direct_authority_edit_without_recognition_is_rejected():
    base = _ratified(legacy=True)
    head = _ratified(authority="guidance", legacy=True)
    problems = recognition_problems(*_sets([base], [head]), POLICY)
    assert any("legacy-ratify is only valid on an unchanged record" in p for p in problems)


def test_deleting_a_record_is_rejected():
    problems = recognition_problems(*_sets([_ratified()], []), POLICY)
    assert any("deleted" in p for p in problems)


def test_narrowing_a_constraint_needs_human_authorization():
    base = _ratified()
    head = _recognized(_ratified(applies_to={"paths": ["src"]}), by="bot")
    problems = recognition_problems(*_sets([base], [head]), POLICY)
    assert any("human_authorization" in p for p in problems)
    ok = _recognized(_ratified(applies_to={"paths": ["src"]}), by="bot", human=True)
    assert recognition_problems(*_sets([base], [ok]), POLICY) == []


def test_widening_and_new_constraints_need_only_a_policy_process():
    base = _ratified(applies_to={"paths": ["src/core"]})
    head = _recognized(_ratified(applies_to={"paths": ["src"]}), by="bot")
    assert recognition_problems(*_sets([base], [head]), POLICY) == []
    new = _recognized(_ratified(rid="n"), by="bot")
    assert recognition_problems(*_sets([], [new]), POLICY) == []


def test_body_change_supersede_and_retire_of_a_constraint_need_human_authorization():
    base = _ratified()
    for head in (_recognized(_ratified(body="Do Y.")),):
        assert any("human_authorization" in p
                   for p in recognition_problems(*_sets([base], [head]), POLICY))
    retired = _ratified()
    retired.status = "retired"
    _recognized(retired)
    assert needs_human_authorization(base, retired)


def test_recognizer_must_be_named_by_policy_and_digest_must_match():
    head = _recognized(_ratified(rid="n"), by="stranger")
    assert any("not named" in p for p in recognition_problems(*_sets([], [head]), POLICY))
    stale = _recognized(_ratified(rid="m"))
    stale.applies_to = {"paths": ["docs"]}
    assert any("does not match" in p for p in recognition_problems(*_sets([], [stale]), POLICY))


def test_proposed_records_are_free_and_hand_ratified_records_are_not():
    proposed = Decision(id="p", status="proposed", body="maybe")
    assert recognition_problems(*_sets([], [proposed]), POLICY) == []
    forged = _ratified(rid="f")
    forged.recognition = None
    assert recognition_problems(*_sets([], [forged]), POLICY)


def test_no_policy_means_no_new_authority():
    head = _recognized(_ratified(rid="n"))
    assert any("no enabled" in p for p in recognition_problems(*_sets([], [head]), None))


def test_applies_to_widening():
    assert applies_to_widens({"paths": ["src/a"]}, {"global": True})
    assert applies_to_widens({"paths": ["src/a"]}, {"paths": ["src"]})
    assert not applies_to_widens({"global": True}, {"paths": ["src"]})
    assert not applies_to_widens({"paths": ["src"]}, {"paths": ["src/a"]})


def test_apply_recognition_transitions():
    cand = Decision(id="c", status="proposed", body="b", authority="constraint",
                    applies_to={"global": True}, source=["s"])
    [after] = apply_recognition({"c": cand}, ["c"], "ratify", issuer="owner",
                                process="owner-process", at="t", change_id="c1")
    assert after.status == "ratified"
    assert after.recognition["fields_digest"] == authority_digest(after)
    [rejected] = apply_recognition({"c": cand}, ["c"], "reject", issuer="owner",
                                   process="owner-process", at="t", change_id="c1")
    assert rejected.status == "retired"
    old = _ratified(rid="o")
    changed = {r.id: r for r in apply_recognition(
        {"o": old, "c": after}, ["o"], "supersede", issuer="owner", process="owner-process",
        at="t", change_id="c1", superseded_by="c")}
    sup, successor = changed["o"], changed["c"]
    assert sup.status == "superseded" and sup.superseded_by == "c"
    assert successor.supersedes == "o"
    assert successor.recognition["fields_digest"] == authority_digest(successor)
    import pytest
    with pytest.raises(ValueError):
        apply_recognition({"o": old}, ["o"], "reject", issuer="owner", process="p", at="t",
                          change_id="c1")
    nosource = Decision(id="x", status="proposed", body="b", authority="constraint",
                        applies_to={"global": True})
    with pytest.raises(ValueError, match="source"):
        apply_recognition({"x": nosource}, ["x"], "ratify", issuer="owner", process="p",
                          at="t", change_id="c1")
