"""Knowledge capture and decay signals: close-out, signals, the owner queue, #167.

Plan docs/plans/2026-12-04-knowledge-capture-and-decay.md, verification scenarios.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from keepsail.core.decisions import load_decisions, parse_decision_file, write_decision
from keepsail.core.knowledge import (
    KnowledgeError,
    check,
    report,
    workspace_close_out,
)
from keepsail.store import changes
from tests.change_logs import log as change_log
from tests.integration.lifecycle.test_knowledge_gate import (
    close_out_and_commit,
    complete,
    gate_workspace,  # noqa: F401 - pytest fixture
    implement,
    verdict,
)
from tests.unit.core.test_knowledge import Workspace, git, policy, version, write_record

NONE = ("--none", "no product knowledge to keep")


@pytest.fixture
def w(knowledge_workspace) -> Workspace:
    return knowledge_workspace


def _inputs(w: Workspace):
    return changes.knowledge_inputs(w.root, "change-a")


def status(w: Workspace) -> dict:
    inputs = _inputs(w)
    view = report(w.root, "change-a", inputs=inputs)
    return workspace_close_out(w.root, inputs.ledger, "change-a", view)


def close_out(w: Workspace, *args: str, code: int = 0) -> dict:
    return w.cli("knowledge", "close-out", "change-a", *args, code=code).get("data", {})


def challenge(w: Workspace, digest: str, delivery: str, **deps) -> str:
    op = w.operation(record={"kind": "challenge", "decision": "challenge",
                             "reason": "wrong for src/db", "version_digest": digest,
                             "delivery_id": delivery, **deps})
    w.submit("record", op)
    return op["operation_id"]


def base_record(w: Workspace, v: dict) -> str:
    """A ratified record in the trusted base (so it is not this Change's candidate)."""
    from tests.integration.lifecycle.test_knowledge_gate import on_main

    digest: dict[str, str] = {}
    on_main(w, f"record {v['knowledge_id']}",
            lambda: digest.setdefault("d", write_record(w.root, v, change=None)))
    return digest["d"]


def guidance(w: Workspace) -> str:
    return base_record(w, version(knowledge_id="naming", body="Prefer short names",
                                  authority="guidance"))


def recognize(w: Workspace, rid: str, decision: str = "ratify", code: int = 0) -> dict:
    w.counter += 1
    evidence = w.write({
        "schema_version": "knowledge-evidence/v1", "evidence_id": f"rec-{w.counter}",
        "kind": "recognition", "subject_id": f"knowledge-records:{rid}", "decision": decision,
        "process": {"id": "test-process", "version": "1"}, "issuer": "owner",
        "authorization_effect": "requires-human-authorization",
        "human_authorization": {"by": "owner", "statement": "keep"},
        "original_evidence": {"decision": decision},
        "provenance": {"policy_digest": policy()["policy_digest"]}})
    return w.cli("knowledge", "recognize", rid, "--decision", decision, "--by", "owner",
                 "--process", "test-process", "--change", "change-a", "--evidence",
                 str(evidence), code=code).get("data", {})


def propose(w: Workspace, rid: str = "cand") -> dict:
    return w.cli("knowledge", "new", rid, "--text", "A candidate principle",
                 "--authority", "guidance", "--global", "--source", "owner ruling",
                 "--change", "change-a")["data"]


def done_refused(w: Workspace, *expected: str) -> str:
    """done exits 2 and its message names every EXPECTED reason."""
    from keepsail.cli import main

    result = w.runner.invoke(main, ["--workspace", str(w.root), "done", "change-a"])
    assert result.exit_code == 2, result.output
    for text in expected:
        assert text in result.output, result.output
    return result.output


def signals(w: Workspace) -> list[Path]:
    return sorted((w.root / "docs/knowledge/signals").glob("*.md"))


# 1, 2 ----------------------------------------------------------------------------------

def test_close_out_states_none_with_a_reason_or_lists_the_candidates(w):
    assert status(w)["status"] == "missing"
    check(w.root, "change-a", inputs=_inputs(w))  # reported, never blocking here
    assert check(w.root, "change-a", inputs=_inputs(w))["close_out"]["status"] == "missing"
    close_out(w, code=2)  # no candidate and no reason
    close_out(w, *NONE)
    assert status(w)["status"] == "current"
    propose(w)
    assert status(w)["status"] == "stale"
    close_out(w, *NONE, code=2)  # candidates exist: --none refused
    assert close_out(w)["candidates"] == ["cand"]
    assert status(w)["status"] == "current"


def test_knowledge_new_notes_the_candidate_and_proposed_fields(w):
    data = propose(w)
    assert data["change"] == "change-a" and data["noted"]
    record = parse_decision_file(w.root / "docs/knowledge/cand.md")
    assert record.status == "proposed" and record.proposed["change"] == "change-a"


# 1a, 4 #167 ----------------------------------------------------------------------------


def test_guidance_challenge_is_unresolved_but_never_blocks(w):
    digest = guidance(w)
    cid = challenge(w, digest, w.deliver()["delivery_id"], dependent_paths=["src/db"])
    view = report(w.root, "change-a", inputs=_inputs(w))
    assert view["unresolved_challenges"] == [cid]
    assert not any("challenge" in b for b in view["blocking_reasons"])
    w.deliver()  # the basis holds unresolved challenges
    check(w.root, "change-a", inputs=_inputs(w))
    check(
        w.root, "change-a", inputs=_inputs(w), paths=["src/db/x.py"]
    )  # dependent path: still not blocked
    written = close_out(w, *NONE)["signals_written"]
    assert len(written) == 1
    text = (w.root / written[0]).read_text(encoding="utf-8")
    assert "kind: challenge" in text and cid in text
    assert status(w)["status"] == "current"


def test_constraint_challenge_still_blocks_dependent_paths_even_before_close_out(w):
    digest = base_record(w, version())
    challenge(w, digest, w.deliver()["delivery_id"], dependent_paths=["src/db"])
    check(
        w.root, "change-a", inputs=_inputs(w), paths=["docs"]
    )  # independent: close-out not needed
    with pytest.raises(KnowledgeError, match="unresolved dependent challenge"):
        check(w.root, "change-a", inputs=_inputs(w), paths=["src/db/x.py"])


def test_close_out_does_not_block_the_independence_check_when_stale(w):
    digest = guidance(w)
    close_out(w, *NONE)
    challenge(w, digest, w.deliver()["delivery_id"], dependent_paths=["src/db"])
    assert status(w)["status"] == "stale"
    check(w.root, "change-a", inputs=_inputs(w), paths=["src/db/x.py"])
    check(w.root, "change-a", inputs=_inputs(w), paths=["docs"])


# 8e: a fact after close-out counts even when resolved ----------------------------------


def test_a_challenge_raised_and_upheld_after_close_out_still_makes_it_stale(w):
    digest = guidance(w)
    delivery = w.deliver()["delivery_id"]
    close_out(w, *NONE)
    cid = challenge(w, digest, delivery, dependency="global")
    w.submit("import", w.operation(evidence=w.evidence("disposition", cid, "uphold")))
    w.deliver()
    assert status(w)["status"] == "stale"
    data = close_out(w, *NONE)
    assert data["signals_written"] == [] and cid in [f["id"] for f in data["facts"]]
    assert status(w)["status"] == "current"


# 6: exemption -------------------------------------------------------------------------


def test_an_owner_exemption_becomes_a_signal(w):
    digest = base_record(w, version())
    subject = f"database-choice@{digest}"
    w.deliver()
    exemption = w.evidence(
        "applicability",
        subject,
        "not_applicable",
        target_change_id="change-a",
        authorization_effect="requires-human-authorization",
        human_authorization={"by": "owner", "statement": "exempt"},
    )
    w.submit("import", w.operation(evidence=exemption))
    written = close_out(w, "--none", "nothing new")["signals_written"]
    assert len(written) == 1 and "kind: exemption" in (w.root / written[0]).read_text("utf-8")


# 7, 8b: doubts -------------------------------------------------------------------------


def test_a_doubt_is_traced_then_filed_and_is_never_a_record(w):
    base_record(w, version())
    data = w.cli(
        "knowledge",
        "signal",
        "database-choice",
        "--change",
        "change-a",
        "--reason",
        "the platform no longer uses SQL",
    )["data"]
    assert (w.root / data["signal"]).is_file()
    records, errors = load_decisions(w.root)
    assert not errors and [r.id for r in records] == ["database-choice"]
    w.deliver()
    assert [
        v["knowledge_id"] for v in report(w.root, "change-a", inputs=_inputs(w))["constraints"]
    ] == ["database-choice"]
    (w.root / data["signal"]).unlink()  # dropped silently...
    rewritten = close_out(w, "--none", "nothing new")["signals_written"]
    assert len(rewritten) == 1  # ...close-out files it again


def test_signal_needs_a_ratified_record(w):
    w.cli("knowledge", "signal", "nothing", "--change", "change-a", "--reason", "x", code=2)


# 8a, 8c: recognition closes earlier facts only ----------------------------------------


def test_recognition_computes_and_records_the_closing_on_one_view(w):
    from tests.one_view import assert_one_view, one_view

    base_record(w, version())
    w.deliver()
    w.cli("knowledge", "signal", "database-choice", "--change", "change-a", "--reason", "old")
    close_out(w, *NONE)
    with one_view("change-a") as seen:
        closed = recognize(w, "database-choice")
    assert closed["closed_facts"] and "lock" in seen
    assert_one_view(seen)


def test_recognition_closes_the_facts_before_it_and_not_later_ones(w):
    base_record(w, version())
    w.deliver()
    w.cli("knowledge", "signal", "database-choice", "--change", "change-a", "--reason", "old")
    close_out(w, *NONE)
    closed = recognize(w, "database-choice")  # the owner keeps the record
    assert len(closed["closed_signals"]) == 1 and closed["closed_facts"]
    assert signals(w) == []
    w.deliver()
    assert status(w)["status"] == "current"  # closing a covered fact keeps it current
    later = w.cli(
        "knowledge", "signal", "database-choice", "--change", "change-a", "--reason", "new doubt"
    )["data"]
    (w.root / later["signal"]).unlink()
    st = status(w)
    assert st["status"] == "stale" and st["unhandled"]  # the earlier recognition does not close it
    assert len(close_out(w, *NONE)["signals_written"]) == 1


def test_recognize_then_close_out_writes_no_signal(w):
    digest = guidance(w)
    cid = challenge(w, digest, w.deliver()["delivery_id"], dependency="global")
    recognize(w, "naming")
    w.deliver()
    data = close_out(w, *NONE)
    assert cid in [f["id"] for f in data["facts"]] and data["signals_written"] == []


# 8f, 8g: candidates --------------------------------------------------------------------


def test_a_candidate_proposed_after_close_out_and_then_rejected_still_counts(w):
    close_out(w, *NONE)
    propose(w)
    recognize(w, "cand", "reject")
    assert status(w)["status"] == "stale"
    assert close_out(w)["candidates"] == ["cand"]


def test_a_candidate_removed_before_done_is_refused(w):
    close_out(w, *NONE)
    propose(w)
    (w.root / "docs/knowledge/cand.md").unlink()
    close_out(w, *NONE, code=2)
    assert any("leaves only through" in r for r in status(w)["problems"])


# 9, 10: queue and session start -------------------------------------------------------


def test_queue_lists_candidates_signals_and_due_revisits(w):
    base_record(w, version())
    w.deliver()
    propose(w)
    w.cli("knowledge", "signal", "database-choice", "--change", "change-a", "--reason", "a")
    w.cli("knowledge", "signal", "database-choice", "--change", "change-a", "--reason", "b")
    record = parse_decision_file(w.root / "docs/knowledge/database-choice.md")
    record.path = w.root / "docs/knowledge/database-choice.md"
    record.revisit = {"after": "2000-01-01", "when": "once other users exist"}
    write_decision(record)
    check(w.root, "change-a", inputs=_inputs(w))  # revisit is not an authority field
    queue = w.cli("knowledge", "queue")["data"]
    assert queue["summary"] == {
        "candidates": 1,
        "signals": 2,
        "signal_records": 1,
        "revisits": 1,
        "oldest_days": queue["summary"]["oldest_days"],
    }
    assert queue["signals"][0]["record"] == "database-choice"
    resume = w.runner.invoke(
        __import__("keepsail.cli", fromlist=["main"]).main,
        ["--workspace", str(w.root), "change", "resume", "change-a"],
    )
    assert "Owner knowledge queue: 1 candidates, 2 signals on 1 records, 1 revisits" in (
        resume.output
    )
    from keepsail.daemon.context_hook import _queue_summary

    summary = _queue_summary(w.root)
    assert summary is not None and summary["signals"] == 2 and "not binding" in summary["note"]


def test_a_future_revisit_is_not_due_and_an_empty_queue_prints_nothing(w):
    from keepsail.core.knowledge_signals import build_queue, queue_line

    base_record(w, version())
    record = parse_decision_file(w.root / "docs/knowledge/database-choice.md")
    record.path = w.root / "docs/knowledge/database-choice.md"
    record.revisit = {"after": "2999-01-01"}
    write_decision(record)
    assert queue_line(build_queue(w.root)["summary"]) is None


# 1, 5, 8, 12: done and the merge gate --------------------------------------------------


def test_done_requires_a_current_close_out(gate_workspace):  # noqa: F811
    """Scenario 1. The gate cannot be reached without a close-out: attest write needs a
    completed Change and done refuses first. The gate's own close-out check (the same
    close_out_status at head) is exercised by the stale, candidate and signal gate tests."""
    w = gate_workspace
    implement(w)
    w.deliver()
    done_refused(w, "knowledge close-out is missing", "has no knowledge close-out")
    close_out(w, *NONE)
    w.cli("done", "change-a")


def test_gate_accepts_a_committed_challenge_signal_and_refuses_when_it_is_dropped(gate_workspace):  # noqa: F811
    w = gate_workspace
    implement(w)
    delivery = w.deliver()
    digest = delivery["constraints"][0]["version_digest"]
    challenge(w, digest, delivery["delivery_id"], dependent_paths=["docs/elsewhere"])
    w.deliver()
    assert close_out_and_commit(w)["signals_written"]
    att = complete(w)
    trace = json.loads(att.read_text(encoding="utf-8"))["lifecycle"]
    assert any(r.get("type") == "knowledge_noted" for r in trace["lifecycle"])
    assert verdict(w).ok, verdict(w).blockers
    git(w.root, "rm", "-q", "-r", "docs/knowledge/signals")
    git(w.root, "commit", "-qm", "drop the signal")
    result = verdict(w)
    assert not result.ok and any("facts without a signal file" in b for b in result.blockers), (
        result.blockers
    )


def test_gate_refuses_a_base_signal_removed_without_recognition_until_one_closes_it(gate_workspace):  # noqa: F811
    """Scenario 8: a base signal deleted without this Change's recognition is refused;
    the owner's recognition (`knowledge recognize` closes the signal) lets the gate pass."""
    from tests.integration.lifecycle.test_knowledge_gate import on_main, record_coverage

    w = gate_workspace

    def file_signal() -> None:
        from keepsail.core.knowledge_signals import Signal, write_signal

        write_signal(
            w.root,
            Signal(
                record="database-choice",
                kind="doubt",
                change="other",
                raised_at="2026-12-01T00:00:00Z",
                text_hash=None,
                authority="constraint",
                ref="op-other",
                reason="old doubt",
            ),
        )

    on_main(w, "a signal from another Change", file_signal)
    implement(w)
    w.deliver()
    complete(w)
    assert verdict(w).ok, verdict(w).blockers
    git(w.root, "rm", "-q", "-r", "docs/knowledge/signals")
    git(w.root, "commit", "-qm", "drop it")
    result = verdict(w)
    assert any("without a recognition" in b for b in result.blockers), result.blockers
    git(w.root, "revert", "--no-edit", "HEAD")  # the signal back; the owner closes it
    w.cli("implementation", "reopen", "change-a", "--reason", "owner recognition")
    closed = recognize(w, "database-choice")
    assert len(closed["closed_signals"]) == 1 and signals(w) == []
    git(w.root, "add", "-A", "docs/knowledge")
    git(w.root, "commit", "-qm", "owner recognition closes the signal")
    record_coverage(w)
    w.deliver()
    w.cli("done", "change-a")
    result = _attest(w, "code-b")
    assert result.ok, result.blockers


# Code review round 1 ------------------------------------------------------------------


def test_a_replayed_signal_operation_keeps_one_signal_file(w):
    from keepsail.core.knowledge import change_revision, load_ledger, load_policy

    base_record(w, version())
    w.deliver()
    ledger, _ = load_ledger(changes.read(w.root, "change-a"), load_policy(w.root))
    args = (
        "knowledge",
        "signal",
        "database-choice",
        "--change",
        "change-a",
        "--reason",
        "old",
        "--operation-id",
        "doubt-once",
        "--expected-revision",
        change_revision(ledger, "change-a"),
    )
    first = w.cli(*args)["data"]["signal"]
    assert w.cli(*args)["data"]["signal"] == first
    assert [p.name for p in signals(w)] == [Path(first).name]
    recognize(w, "database-choice")  # the owner closes the signal
    assert w.cli(*args)["data"]["signal"] is None  # a late retry does not reopen it
    assert signals(w) == []
    w.deliver()
    assert close_out(w, *NONE)["signals_written"] == []


def test_global_session_start_shows_the_queue_without_a_knowledge_policy(w, capsys, monkeypatch):
    from types import SimpleNamespace

    import keepsail.core.knowledge as knowledge
    from keepsail.cli.change import _emit_global_knowledge

    propose(w)
    monkeypatch.setattr(knowledge, "load_policy", lambda root: None)
    capsys.readouterr()
    _emit_global_knowledge(SimpleNamespace(obj={}), w.root)
    out = capsys.readouterr().out
    assert "Owner knowledge queue: 1 candidates" in out and "Global knowledge" not in out
    assert w.cli("knowledge", "queue")["data"]["summary"]["candidates"] == 1


def test_recognition_closes_an_earlier_exemption_but_not_a_later_one(w):
    digest = base_record(w, version())
    subject = f"database-choice@{digest}"
    w.deliver()

    def exempt(n: int) -> None:
        w.submit(
            "import",
            w.operation(
                evidence=w.evidence(
                    "applicability",
                    subject,
                    "not_applicable",
                    target_change_id="change-a",
                    authorization_effect="requires-human-authorization",
                    human_authorization={"by": "owner", "statement": f"exempt {n}"},
                )
            ),
        )

    exempt(1)
    recognize(w, "database-choice")  # after the exemption: closes it
    w.deliver()
    data = close_out(w, *NONE)
    assert data["signals_written"] == [] and any(f["kind"] == "exemption" for f in data["facts"])
    exempt(2)  # after the recognition: not closed
    w.deliver()
    st = status(w)
    assert st["status"] == "stale" and st["unhandled"]
    written = close_out(w, *NONE)["signals_written"]
    assert len(written) == 1 and "kind: exemption" in (w.root / written[0]).read_text("utf-8")


def test_context_mode_session_start_carries_the_queue_field_and_failure_line(
    context_workspace, capsys, monkeypatch
):
    import io

    from keepsail.daemon.context_hook import run_context_hook

    root = context_workspace.root
    write_record(
        root, version(knowledge_id="idea", body="Maybe cache"), status="proposed", change=None
    )
    monkeypatch.chdir(root)
    monkeypatch.setenv("KEEPSAIL_CHANGE_ID", "change-a")

    def start(payload: dict) -> str:
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
        capsys.readouterr()
        run_context_hook("session-start", "keepsail")
        return json.loads(capsys.readouterr().out)["hookSpecificOutput"]["additionalContext"]

    hint = json.loads(
        start(
            {
                "hook_event_name": "SessionStart",
                "session_id": "queue-a",
                "source": "startup",
                "cwd": str(root),
            }
        )
    )
    assert hint["change"] == "change-a" and hint["knowledge_queue"]["candidates"] == 1
    assert "not binding" in hint["knowledge_queue"]["note"]
    failure = start(
        {
            "hook_event_name": "SessionStart",
            "session_id": "queue-b",
            "source": "startup",
            "cwd": str(root),
            "agent_id": "child",
        }
    )
    assert failure.startswith("Keepsail context unavailable")
    assert "Owner knowledge queue: 1 candidates" in failure


def test_a_deleted_noted_candidate_is_refused_at_done_and_at_the_gate(gate_workspace):  # noqa: F811
    from tests.integration.lifecycle.test_knowledge_gate import record_coverage

    w = gate_workspace
    implement(w)
    w.deliver()
    # 8g before done: a noted candidate deleted is refused by close-out and by done;
    # the way out is the owner's rejection (the file stays, retired).
    close_out(w, *NONE)
    propose(w, "gone")
    gone = w.root / "docs/knowledge/gone.md"
    text = gone.read_text(encoding="utf-8")
    gone.unlink()
    close_out(w, *NONE, code=2)
    done_refused(w, "candidate gone was proposed in this Change but its record is gone")
    assert any("leaves only through" in r for r in status(w)["problems"])
    gone.write_text(text, encoding="utf-8")
    recognize(w, "gone", "reject")
    assert parse_decision_file(gone).status == "retired"
    git(w.root, "add", "docs/knowledge/gone.md")
    git(w.root, "commit", "-qm", "rejected candidate")
    # 8g at the gate: a candidate deleted after the attestation.
    propose(w)
    git(w.root, "add", "docs/knowledge/cand.md")
    git(w.root, "commit", "-qm", "propose a candidate")
    record_coverage(w)
    complete(w)
    assert verdict(w).ok, verdict(w).blockers
    git(w.root, "rm", "-q", "docs/knowledge/cand.md")
    git(w.root, "commit", "-qm", "drop the candidate")
    result = verdict(w)
    assert not result.ok and any("leaves only through" in b for b in result.blockers), (
        result.blockers
    )
    git(w.root, "revert", "--no-edit", "HEAD")
    assert verdict(w).ok, verdict(w).blockers


# Code review round 4: each fact after close-out at done and at the merge gate ---------


def _exempt(w: Workspace, digest: str, n: int) -> None:
    w.submit(
        "import",
        w.operation(
            evidence=w.evidence(
                "applicability",
                f"database-choice@{digest}",
                "not_applicable",
                target_change_id="change-a",
                authorization_effect="requires-human-authorization",
                human_authorization={"by": "owner", "statement": f"exempt {n}"},
            )
        ),
    )


def _fact(w: Workspace, kind: str, n: int, digest: str) -> None:
    """One fact of KIND recorded into change-a's trace (n makes it distinct)."""
    if kind in ("challenge-upheld", "challenge-inapplicable"):
        cid = challenge(w, digest, w.deliver()["delivery_id"], dependency="global")
        if kind == "challenge-upheld":
            w.submit("import", w.operation(evidence=w.evidence("disposition", cid, "uphold")))
        else:  # the challenged version stops applying
            from tests.integration.lifecycle.test_knowledge_gate import on_main

            on_main(
                w,
                f"database-choice v{n}",
                lambda: write_record(
                    w.root, version(body=f"Use PostgreSQL, revision {n}"), change=None
                ),
            )
    elif kind == "doubt":
        w.cli(
            "knowledge",
            "signal",
            "database-choice",
            "--change",
            "change-a",
            "--reason",
            f"doubt {n}",
        )
    elif kind == "exemption":
        _exempt(w, digest, n)
    else:  # candidate-ratify / candidate-reject
        # Scoped away from this Change's paths, so a ratified candidate does not change
        # what this Change must be delivered.
        w.cli(
            "knowledge",
            "new",
            f"cand{n}",
            "--text",
            "A candidate principle",
            "--authority",
            "guidance",
            "--path",
            "docs/elsewhere",
            "--source",
            "owner ruling",
            "--change",
            "change-a",
        )
        recognize(w, f"cand{n}", "ratify" if kind == "candidate-ratify" else "reject")
    w.deliver()


def _verify_committed(w: Workspace) -> None:
    """Record check conclusions for the committed content.

    A signal written after close-out may still be uncommitted here; it is not
    delivered content, so it is set aside while `verify` observes a clean tree.
    """
    names = git(w.root, "ls-files", "--others", "--exclude-standard").splitlines()
    kept = {name: (w.root / name).read_bytes() for name in names if name.strip()}
    for name in kept:
        (w.root / name).unlink()
    try:
        w.cli("verify", "change-a")
    finally:
        for name, data in kept.items():
            (w.root / name).write_bytes(data)


def _attest(w: Workspace, eid: str | None) -> object:
    from keepsail.core.reducer import derive_state
    from tests.integration.lifecycle.test_knowledge_gate import review

    if eid:
        code = derive_state(changes.read(w.root, "change-a"))["change-a"]
        review(w, "change-a", "code", code.current_code_subject["subject_id"], eid)
    _verify_committed(w)
    w.cli("attest", "write", "change-a")
    git(w.root, "add", ".harness/attestations/v4/change-a.jsonl")
    git(w.root, "commit", "-qm", "attest")
    return verdict(w)


def _stale_at_gate(result, reason: str) -> bool:
    return not result.ok and any("close-out is stale" in b and reason in b for b in result.blockers)


NEW_FACTS = "new challenges, exemptions, doubts or candidates since the close-out"
NEW_CANDIDATES = "candidates changed since the close-out"


# Each pair runs one kind before done (local status and done refuse, close-out again
# passes) and the other after done (the gate refuses), so both enforcement points see a
# fact of each scenario while one workspace serves both.
@pytest.mark.parametrize(
    ("before", "after", "recover"),
    [
        ("challenge-inapplicable", "challenge-upheld", True),  # 3, 8e
        ("exemption", "doubt", True),  # 8d
        ("doubt", "exemption", False),  # 8d, the converse
        ("candidate-ratify", "candidate-reject", True),  # 8f
        ("candidate-reject", "candidate-ratify", False),  # 8f, the converse
    ],
)
def test_a_fact_after_close_out_is_refused_at_done_and_at_the_gate(
        gate_workspace, before, after, recover):  # noqa: F811
    """Scenarios 3, 8d, 8e, 8f: the old close-out stays stale even when the fact is
    resolved, ratified or rejected; done and the gate refuse until close-out again.

    A challenge whose version stops applying because the trusted base moved also moves the
    code subject, so after done it cannot reach the gate without a new done (which refuses
    the stale close-out); that kind runs before done only. A first exemption after done
    changes the delivered basis the same way, so the exemption after done here follows one
    made before it. One case of each kind of fact ends with the recovery: close-out again,
    then the gate passes.
    """
    from tests.integration.lifecycle.test_knowledge_gate import record_coverage

    w = gate_workspace
    implement(w)
    digest = w.deliver()["constraints"][0]["version_digest"]
    if after == "exemption" and before != "exemption":
        _fact(w, "exemption", 0, digest)  # the basis holds an exemption already
    close_out_and_commit(w)
    _fact(w, before, 1, digest)
    assert status(w)["status"] == "stale"
    done_refused(w, "knowledge close-out is stale")  # done refuses the stale close-out
    data = close_out_and_commit(w)
    if before.startswith("candidate"):
        assert data["candidates"] == ["cand1"]
        git(w.root, "add", "docs/knowledge")
        git(w.root, "commit", "-qm", "candidate")
    else:
        assert any(f["kind"] == before.split("-")[0] for f in data["facts"])
    record_coverage(w)
    w.deliver()
    w.cli("done", "change-a")
    if after.startswith("candidate"):  # a candidate after the attestation
        assert _attest(w, "code-a").ok
        _fact(w, after, 2, digest)
        git(w.root, "add", "docs/knowledge")
        git(w.root, "commit", "-qm", "a later candidate")
        assert _stale_at_gate(verdict(w), NEW_CANDIDATES)
    else:
        if after.startswith("challenge"):  # the version current after phase 1
            digest = report(w.root, "change-a", inputs=_inputs(w))["constraints"][0][
                "version_digest"
            ]
        _fact(w, after, 2, digest)  # after done: the gate refuses
        assert _stale_at_gate(_attest(w, "code-a"), NEW_FACTS)
        if after == "challenge-upheld":
            assert close_out(w, *NONE)["signals_written"] == []  # resolved: no signal
            result = _attest(w, None)  # close-out again: the gate passes
            assert result.ok, result.blockers
            return
    if not recover:
        return
    # Recovery: close-out again with the new candidate or signal committed, then done and
    # the gate pass.
    w.cli("implementation", "reopen", "change-a", "--reason", "close-out again")
    data = close_out_and_commit(w)
    if after.startswith("candidate"):
        assert "cand2" in data["candidates"]
    git(w.root, "add", "-A", "docs/knowledge")
    git(w.root, "commit", "-q", "--allow-empty", "-m", "close-out again")
    record_coverage(w)
    w.deliver()
    w.cli("done", "change-a")
    result = _attest(w, "code-b")
    assert result.ok, result.blockers


def test_recognition_after_close_out_keeps_it_current_through_done_and_gate(gate_workspace):  # noqa: F811
    """Scenario 8a: the owner re-ratifies after close-out; the challenge's and the
    exemption's signals are closed and done and the gate pass (the challenge is on a
    guidance record: an exemption of the same version would resolve it by itself)."""
    from tests.integration.lifecycle.test_knowledge_gate import record_coverage

    w = gate_workspace
    guidance(w)
    implement(w)
    delivery = w.deliver()
    naming = next(
        v["version_digest"] for v in delivery["guidance"] if v["knowledge_id"] == "naming"
    )
    challenge(w, naming, delivery["delivery_id"], dependency="global")
    _exempt(w, delivery["constraints"][0]["version_digest"], 1)
    w.deliver()
    written = close_out_and_commit(w)["signals_written"]
    assert len(written) == 2
    recognize(w, "database-choice")
    recognize(w, "naming")
    assert signals(w) == [] and status(w)["status"] == "current"
    git(w.root, "add", "-A", "docs/knowledge")
    git(w.root, "commit", "-qm", "owner recognition closes the signals")
    record_coverage(w)
    w.deliver()
    w.cli("done", "change-a")
    result = _attest(w, "code-a")
    assert result.ok, result.blockers


def test_an_earlier_recognition_does_not_close_later_facts_at_the_gate(gate_workspace):  # noqa: F811
    """Scenarios 8b, 8c: a doubt, a guidance challenge and an exemption raised after the
    owner's recognition of their records; their signals removed at head are unhandled."""
    from tests.integration.lifecycle.test_knowledge_gate import record_coverage

    w = gate_workspace
    guidance(w)
    implement(w)
    digest = w.deliver()["constraints"][0]["version_digest"]
    recognize(w, "database-choice")  # the earlier recognitions
    recognize(w, "naming")
    git(w.root, "add", "-A", "docs/knowledge")
    git(w.root, "commit", "-qm", "owner recognition")
    naming = next(
        v["version_digest"]
        for v in report(w.root, "change-a", inputs=_inputs(w))["guidance"]
        if v["knowledge_id"] == "naming"
    )
    challenge(w, naming, w.deliver()["delivery_id"], dependency="global")
    w.cli("knowledge", "signal", "database-choice", "--change", "change-a", "--reason", "d")
    _exempt(w, digest, 1)
    w.deliver()
    close_out(w, *NONE)  # writes the remaining signal files
    files = {p: p.read_text(encoding="utf-8") for p in signals(w)}
    assert len(files) == 3
    for path in files:
        path.unlink()  # locally: none of them is handled
    st = status(w)
    assert st["status"] != "current" and len(st["unhandled"]) == 3
    unhandled = st["unhandled"]
    for path, text in files.items():
        path.write_text(text, encoding="utf-8")
    git(w.root, "add", "docs/knowledge/signals")
    git(w.root, "commit", "-qm", "signals")
    record_coverage(w)
    w.deliver()
    w.cli("done", "change-a")
    assert _attest(w, "code-a").ok
    git(w.root, "rm", "-q", "-r", "docs/knowledge/signals")
    git(w.root, "commit", "-qm", "drop the signals")
    result = verdict(w)
    blocker = next((b for b in result.blockers if "close-out" in b), "")
    assert not result.ok and "facts without a signal file" in blocker, result.blockers
    for fact in unhandled:  # each fact kind is unhandled on its own
        assert fact in blocker, (fact, blocker)
    # 8b: the owner's later recognition closes them and the gate passes again.
    w.cli("implementation", "reopen", "change-a", "--reason", "owner recognition")
    closed = recognize(w, "database-choice")["closed_facts"]
    closed += recognize(w, "naming")["closed_facts"]
    assert sorted(closed) == sorted(unhandled)
    git(w.root, "add", "-A", "docs/knowledge")
    git(w.root, "commit", "-qm", "owner recognition closes the facts")
    record_coverage(w)
    w.deliver()
    assert status(w)["status"] == "current"
    w.cli("done", "change-a")
    result = _attest(w, "code-b")
    assert result.ok, result.blockers


# Code review round 7 ------------------------------------------------------------------


def test_another_changes_signal_with_the_same_ref_does_not_file_this_changes_fact(w):
    """Refs are operation ids, unique within a Change only: a fact is filed by this
    Change's own signal, and every signal file must name an existing record."""
    from keepsail.core.knowledge_signals import Signal, write_signal

    base_record(w, version())
    w.deliver()
    data = w.cli(
        "knowledge",
        "signal",
        "database-choice",
        "--change",
        "change-a",
        "--reason",
        "mine",
        "--operation-id",
        "doubt-same",
    )["data"]
    (w.root / data["signal"]).unlink()
    write_signal(
        w.root,
        Signal(
            record="database-choice",
            kind="doubt",
            change="other",
            raised_at="2026-12-01T00:00:00Z",
            text_hash=None,
            authority="constraint",
            ref="doubt-same",
            reason="theirs",
        ),
    )
    st = status(w)
    assert st["unhandled"] == ["doubt-same"]  # the other Change's file does not count
    written = close_out(w, *NONE)["signals_written"]
    assert len(written) == 1 and "change: change-a" in (w.root / written[0]).read_text("utf-8")
    write_signal(
        w.root,
        Signal(
            record="ghost",
            kind="doubt",
            change="third",
            raised_at="2026-12-01T00:00:00Z",
            text_hash=None,
            authority=None,
            ref="doubt-same",
            reason="stray",
        ),
    )
    assert any("ghost" in p for p in status(w)["problems"])


def test_an_operation_id_and_an_evidence_id_never_name_two_facts(w):
    """One id must not stand for both an exemption and a doubt (close-out lists facts by id)."""
    digest = base_record(w, version())
    w.deliver()
    exemption = w.evidence(
        "applicability",
        f"database-choice@{digest}",
        "not_applicable",
        target_change_id="change-a",
        authorization_effect="requires-human-authorization",
        human_authorization={"by": "owner", "statement": "exempt"},
    )
    exemption["evidence_id"] = "same-id"
    w.submit("import", w.operation(evidence=exemption))
    w.cli(
        "knowledge",
        "signal",
        "database-choice",
        "--change",
        "change-a",
        "--reason",
        "x",
        "--operation-id",
        "same-id",
        code=2,
    )
    w.cli(
        "knowledge",
        "signal",
        "database-choice",
        "--change",
        "change-a",
        "--reason",
        "x",
        "--operation-id",
        "other-id",
    )
    again = w.evidence(
        "applicability",
        f"database-choice@{digest}",
        "not_applicable",
        target_change_id="change-a",
        authorization_effect="requires-human-authorization",
        human_authorization={"by": "owner", "statement": "exempt again"},
    )
    again["evidence_id"] = "other-id"
    w.submit("import", w.operation(evidence=again), code=2)
    w.deliver()
    close_out(w, *NONE)
    assert status(w)["status"] == "current"


def test_a_log_with_an_id_shared_before_the_check_still_replays(w):
    """The shared-namespace rule applies to new operations only (append-only log)."""
    from keepsail.core.events import Actor, Event, serialize_event
    from keepsail.core.knowledge import CONCLUSION_EVENT
    from keepsail.core.ulid import new_event_id

    digest = base_record(w, version())
    w.deliver()
    w.cli(
        "knowledge",
        "signal",
        "database-choice",
        "--change",
        "change-a",
        "--reason",
        "x",
        "--operation-id",
        "old-shared",
    )
    exemption = w.evidence(
        "applicability",
        f"database-choice@{digest}",
        "not_applicable",
        target_change_id="change-a",
        authorization_effect="requires-human-authorization",
        human_authorization={"by": "owner", "statement": "exempt"},
    )
    exemption["evidence_id"] = "old-shared"
    request = {**w.operation(evidence=exemption)}
    from keepsail.core.knowledge import load_policy

    payload = {
        "request": request,
        "result": {"evidence_id": "old-shared", "decision": "not_applicable", "effective": True},
        "policy_digest": load_policy(w.root)["policy_digest"],
    }
    line = serialize_event(
        Event(  # as an older keepsail appended it
            event_id=new_event_id(),
            type=CONCLUSION_EVENT,
            change_id="change-a",
            timestamp="2026-12-05T00:00:00Z",
            actor=Actor(type="agent", identifier="knowledge-cli"),
            framework="plain",
            payload=payload,
        )
    )
    with change_log(w.root, "change-a").open("a", encoding="utf-8") as log:
        log.write(line if line.endswith("\n") else line + "\n")
    report(w.root, "change-a", inputs=_inputs(w))  # the log still loads
    w.cli("knowledge", "show", "--change", "change-a")
