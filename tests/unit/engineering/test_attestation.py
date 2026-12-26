"""Unit tests for the Layer-2 merge-gate domain logic (HG-DF C)."""
from __future__ import annotations

import pytest

from keepsail.core.clock import utc_now_iso
from keepsail.core.events import Actor, Event
from keepsail.core.git_diff import DiffEntry, parse_name_status_z
from keepsail.core.ulid import new_event_id
from keepsail.engineering.attestation import (
    canonical_path,
    derive_independence,
    parse_name_status,
)


# --------------------------------------------------------------------------- #
# Task 1: canonical_path
# --------------------------------------------------------------------------- #
def test_canonical_path_strips_dot_slash_and_normalizes():
    assert canonical_path("./src/x.py") == "src/x.py"
    assert canonical_path("src/x.py") == "src/x.py"
    assert canonical_path("src/../src/x.py") == "src/x.py"
    assert canonical_path("docs/a/") == "docs/a"
    assert canonical_path("  src/x.py  ") == "src/x.py"
    assert canonical_path(".") == ""


# --------------------------------------------------------------------------- #
# Task 2: parse_name_status
# --------------------------------------------------------------------------- #
def test_parse_name_status_handles_amd_and_rename():
    raw = "A\tsrc/new.py\nM\tdocs/x.md\nD\told.py\nR096\tsrc/a.py\tsrc/b.py\n\n"
    entries = parse_name_status(raw)
    assert entries == [
        DiffEntry(status="A", paths=("src/new.py",)),
        DiffEntry(status="M", paths=("docs/x.md",)),
        DiffEntry(status="D", paths=("old.py",)),
        DiffEntry(status="R096", paths=("src/a.py", "src/b.py")),
    ]


def test_parse_name_status_canonicalizes_paths():
    entries = parse_name_status("A\t./src/x.py\n")
    assert entries[0].paths == ("src/x.py",)


def test_parse_name_status_z_preserves_unusual_names_and_both_rename_paths():
    raw = "R100\0old\tname\0new\nname\0A\0 leading and trailing \0"
    assert parse_name_status_z(raw) == [
        DiffEntry("R100", ("old\tname", "new\nname")),
        DiffEntry("A", (" leading and trailing ",)),
    ]
    for invalid in ("A\0unterminated", "R100\0old\0", "A\0\0", "A123\0path\0"):
        with pytest.raises(ValueError):
            parse_name_status_z(invalid)


# --------------------------------------------------------------------------- #
# Task 3: extract + write
# --------------------------------------------------------------------------- #
def _ev(t: str, ident: str, atype: str = "human", payload: dict | None = None) -> Event:
    return Event(
        event_id="e", type=t, change_id="c", timestamp="2026-06-04T00:00:00Z",
        actor=Actor(type=atype, identifier=ident), framework="plain",
        payload=payload or {},
    )


def test_independence_independent_when_reviewer_differs() -> None:
    evs = [_ev("intent_declared", "alice@x"), _ev("code_review_passed", "bob@x")]
    r = derive_independence(evs)["code_review"]
    assert r["classification"] == "independent"
    assert r["reviewer"] == "bob@x"


def test_independence_self_signed_when_same_identity() -> None:
    evs = [_ev("intent_declared", "alice@x"), _ev("code_review_passed", "alice@x")]
    assert derive_independence(evs)["code_review"]["classification"] == "self-signed"


@pytest.mark.parametrize("kind,milestone,role", [
    ("plan", "plan_approved", "plan_review"),
    ("code", "code_review_passed", "code_review"),
])
@pytest.mark.parametrize("defect", [
    None, "missing", "wrong_subject", "wrong_digest", "rejected", "historical", "skipped",
])
def test_external_disclosure_uses_exact_referenced_evidence(kind, milestone, role, defect):
    from keepsail.core.review_evidence import evidence_digest

    evidence = {
        "version": "review-evidence/v1", "evidence_id": "external-1", "kind": kind,
        "subject_id": f"{kind}:subject", "decision": "approve",
        "process": {"id": "recognized-review", "version": "1"}, "issuer": "reviewer",
        "original_evidence": {"report": "approve"}, "provenance": {"change_id": "c"},
    }
    if defect == "rejected":
        evidence["decision"] = "reject"
    payload = {"evidence": evidence, "evidence_digest": evidence_digest(evidence),
               "historical_only": defect == "historical"}
    if defect == "wrong_digest":
        payload["evidence_digest"] = "mismatched"
    subject = "different" if defect == "wrong_subject" else evidence["subject_id"]
    conclusion = {"evidence_id": "external-1",
                  "approval" if kind == "plan" else "code_subject": {"subject_id": subject}}
    if defect == "skipped":
        conclusion["skipped"] = True
    events = [_ev("intent_declared", "importer")]
    if defect != "missing":
        events.append(_ev("review_evidence_imported", "importer", payload=payload))
    events.append(_ev(milestone, "importer", payload=conclusion))
    row = derive_independence(events)[role]
    if defect is None:
        assert row["classification"] == "external-evidence"
        assert row["reviewer"] is None and row["importer"] == "importer"
        assert row["process"] == evidence["process"]
        assert row["issuer"] == "reviewer" and row["subject_id"] == evidence["subject_id"]
    else:
        assert row["classification"] == ("skipped" if defect == "skipped" else "self-signed")


def test_independence_skipped_marker_overrides_identity_match() -> None:
    evs = [_ev("intent_declared", "alice@x"),
           _ev("code_review_passed", "alice@x", payload={"skipped": True})]
    assert derive_independence(evs)["code_review"]["classification"] == "skipped"


def test_independence_ci_forward_compat_via_constructed_event() -> None:
    evs = [_ev("intent_declared", "alice@x"),
           _ev("code_review_passed", "ci-runner", atype="ci")]
    assert derive_independence(evs)["code_review"]["classification"] == "ci"


def test_independence_unattributed_when_author_is_cli() -> None:
    evs = [_ev("intent_declared", "cli"), _ev("code_review_passed", "bob@x")]
    assert derive_independence(evs)["code_review"]["classification"] == "unattributed"


def test_independence_unattributed_when_reviewer_is_cli() -> None:
    evs = [_ev("intent_declared", "alice@x"), _ev("code_review_passed", "cli")]
    assert derive_independence(evs)["code_review"]["classification"] == "unattributed"


def test_independence_unattributed_legacy_cli_pair_not_selfsigned() -> None:
    evs = [_ev("intent_declared", "cli"), _ev("code_review_passed", "cli")]
    assert derive_independence(evs)["code_review"]["classification"] == "unattributed"


def test_independence_unattributed_when_no_code_review() -> None:
    evs = [_ev("intent_declared", "alice@x")]
    assert derive_independence(evs)["code_review"]["classification"] == "unattributed"


def test_independence_last_code_review_passed_wins() -> None:
    evs = [_ev("intent_declared", "alice@x"),
           _ev("code_review_passed", "alice@x"),   # reject cycle, then:
           _ev("code_review_passed", "bob@x")]
    r = derive_independence(evs)["code_review"]
    assert r["classification"] == "independent"
    assert r["reviewer"] == "bob@x"


def _events(*specs):
    """Build a list[Event] from (type, payload) specs for change 'c'."""
    out = []
    for etype, payload in specs:
        out.append(Event(
            event_id=new_event_id(), type=etype, change_id="c",
            timestamp=utc_now_iso(), actor=Actor(type="human", identifier="t"),
            framework="plain", payload=payload or {}))
    return out


def test_derive_independence_surfaces_override_and_reason():
    evs = _events(
        ("intent_declared", {}),
        ("code_review_passed", {"reviewer": "code-reviewer", "reason": "deadlock",
                                "skipped": True, "override": True}))
    cr = derive_independence(evs)["code_review"]
    assert cr["skipped"] is True
    assert cr["override"] is True
    assert cr["reason"] == "deadlock"


def test_derive_independence_bare_skip_no_override():
    evs = _events(
        ("intent_declared", {}),
        ("code_review_passed", {"reviewer": "code-reviewer", "reason": "manual_skip",
                                "skipped": True}))
    cr = derive_independence(evs)["code_review"]
    assert cr["skipped"] is True
    assert cr["override"] is False


def test_derive_independence_classifies_plan_review_too():
    evs = _events(
        ("intent_declared", {}),
        ("plan_approved", {"reviewer": "plan-reviewer", "reason": "wedged",
                           "skipped": True, "override": True}),
        ("code_review_passed", {"reviewer": "code-reviewer"}))
    d = derive_independence(evs)
    assert d["plan_review"]["skipped"] is True
    assert d["plan_review"]["override"] is True
    assert d["plan_review"]["reason"] == "wedged"
    # and the two rows stay independent of one another
    assert d["code_review"]["skipped"] is False


def test_derive_independence_plan_review_unattributed_without_a_milestone():
    d = derive_independence(_events(("intent_declared", {})))
    assert d["plan_review"]["classification"] == "unattributed"
    assert d["plan_review"]["skipped"] is False


def test_gate_bypass_disclosure_counts_append_order():
    from keepsail.engineering.attestation import gate_bypass_disclosure

    def ev(t):
        return Event(event_id="x", type=t, change_id="c1", timestamp="2026-01-01T00:00:00Z",
                     actor=Actor(type="sensor", identifier="gate"), framework="plain", payload={})

    r = gate_bypass_disclosure([ev("gate_bypassed"), ev("gate_bypass_disclosed")])
    assert r["undisclosed"] == 0
    r = gate_bypass_disclosure([ev("gate_bypass_disclosed"), ev("gate_bypassed")])
    assert r["undisclosed"] == 1
    r = gate_bypass_disclosure([ev("gate_bypassed"), ev("gate_bypassed")])
    assert r["undisclosed"] == 2

