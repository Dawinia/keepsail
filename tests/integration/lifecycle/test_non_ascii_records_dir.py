"""The merge gate holds a Change to its knowledge whatever script the records directory's
name is written in. Each case runs for an ASCII and a Chinese directory: same result,
same reason."""
from __future__ import annotations

from pathlib import Path

import pytest

from keepsail.cli import main
from keepsail.core.attestation_replay import _knowledge_attestation
from keepsail.core.canonical_record import ApprovalError
from keepsail.core.knowledge_records import records_at_commit
from keepsail.core.knowledge_signals import (
    Signal,
    signals_at_commit,
    signals_in_workspace,
    write_signal,
)
from keepsail.core.reducer import derive_state
from tests.change_logs import as_log
from tests.git_names import commit_names
from tests.integration.lifecycle.test_knowledge_gate import (
    ATTESTATION,
    CONFIG,
    complete,
    implement,
    replay,
)
from tests.integration.lifecycle.test_knowledge_use import TIER2_BODY
from tests.unit.core.test_knowledge import Workspace, git, version, write_record

RECORDS = {"database-choice", "d-store"}


def build(root: Path, records_dir: str) -> Workspace:
    """The trusted base gains two constraints, a signal and an anchor in RECORDS_DIR."""
    w = Workspace(root, verification_config=CONFIG)
    git(root, "switch", "-q", "main")
    (root / ".harness/knowledge.yaml").write_text(
        f"version: knowledge-config/v1\nrecords_dir: {records_dir}\n", encoding="utf-8")
    write_record(root, version(), change=None)
    write_record(root, version(knowledge_id="d-store", body=TIER2_BODY), change=None)
    write_signal(root, Signal(record="database-choice", kind="doubt", change="earlier",
                              raised_at="2026-12-01T00:00:00Z", text_hash=None, authority=None,
                              ref="r1", reason="Is this still wanted?"))
    (root / "src").mkdir()
    (root / "src/store.py").write_text("# @knowledge:d-store\nx = 1\n", encoding="utf-8")
    git(root, "add", "-A", "docs", "src", ".harness/knowledge.yaml")
    git(root, "commit", "-qm", "recognized knowledge")
    git(root, "switch", "-q", "candidate-change-a")
    git(root, "merge", "-q", "--no-edit", "main")
    return w


@pytest.fixture(params=["docs/records", "docs/知识"], ids=["ascii", "chinese"])
def records_dir(request) -> str:
    return request.param


@pytest.fixture
def workspace(from_template, records_dir) -> Workspace:
    return from_template(f"records-dir-{records_dir}", lambda root: build(root, records_dir))


@pytest.fixture
def delivered(from_template, records_dir) -> Workspace:
    """change-a implemented, reviewed and attested."""
    def make(root: Path) -> Workspace:
        w = build(root, records_dir)
        implement(w)
        w.deliver()
        complete(w)
        return w

    return from_template(f"records-dir-delivered-{records_dir}", make)


def judge(w: Workspace) -> None:
    """The knowledge part of the merge gate for change-a at HEAD."""
    log = as_log(replay(w.root / ATTESTATION), "change-a")
    _knowledge_attestation(w.root, log, derive_state(log)["change-a"], base="main", head="HEAD")


def commit_all(w: Workspace) -> None:
    git(w.root, "add", "-A", "docs", "src")
    git(w.root, "commit", "-qm", "change after the attestation")


def test_records_and_signals_are_read_from_the_commit(workspace, records_dir):
    found = records_at_commit(workspace.root, "main")
    assert set(found.records) == RECORDS and not found.errors
    signals = signals_at_commit(workspace.root, "main", records_dir)
    assert signals.signals == signals_in_workspace(workspace.root).signals != {}


def test_the_constraints_are_delivered_and_required(workspace):
    w = workspace
    implement(w)
    w.cli("done", "change-a", code=2)  # the records in main were never delivered
    assert {c["knowledge_id"] for c in w.deliver()["constraints"]} == RECORDS


def test_a_compliant_change_passes_the_merge_gate(delivered):
    base, head = (git(delivered.root, "rev-parse", ref) for ref in ("main", "HEAD"))
    delivered.cli("attest", "verify", "--base", base, "--head", head)
    judge(delivered)


def test_the_gate_refuses_a_deleted_constraint(delivered, records_dir):
    (delivered.root / records_dir / "database-choice.md").unlink()
    commit_all(delivered)
    with pytest.raises(ApprovalError, match="database-choice was deleted"):
        judge(delivered)


def test_the_gate_refuses_a_change_that_leaves_no_record_at_all(delivered, records_dir):
    for record in (delivered.root / records_dir).glob("*.md"):
        record.unlink()
    commit_all(delivered)
    with pytest.raises(ApprovalError, match="database-choice was deleted"):
        judge(delivered)


def test_the_gate_refuses_a_quietly_weakened_constraint(delivered, records_dir):
    path = delivered.root / records_dir / "database-choice.md"
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("authority: constraint", "authority: guidance"),
                    encoding="utf-8")
    commit_all(delivered)
    with pytest.raises(ApprovalError, match="recognition does not match"):
        judge(delivered)


def test_the_gate_refuses_changed_anchored_code_without_a_reconcile(delivered):
    (delivered.root / "src/store.py").write_text("# @knowledge:d-store\nx = 2\n",
                                                 encoding="utf-8")
    commit_all(delivered)
    with pytest.raises(ApprovalError, match="d-store has no reconcile statement"):
        judge(delivered)


def test_the_gate_refuses_a_signal_removed_without_a_ruling(delivered, records_dir):
    for signal in (delivered.root / records_dir / "signals").glob("*.md"):
        signal.unlink()
    commit_all(delivered)
    with pytest.raises(ApprovalError, match="was removed without a recognition"):
        judge(delivered)


def test_the_gate_refuses_a_diff_with_a_name_that_is_not_utf8(delivered):
    head = commit_names(delivered.root, [b"bad\xff.txt"])
    result = delivered.runner.invoke(main, ["--workspace", str(delivered.root), "attest", "verify",
                                            "--base", "main", "--head", head])
    assert result.exit_code == 4 and "non-UTF-8 path" in result.output


def test_a_name_that_is_not_utf8_is_refused_only_among_the_records(workspace, records_dir):
    root, prefix = workspace.root, records_dir.encode("utf-8")
    elsewhere = commit_names(root, [b"other/bad\xff.md", prefix + b"/bad\xff.txt"], parent="main")
    assert set(records_at_commit(root, elsewhere).records) == RECORDS
    assert len(signals_at_commit(root, elsewhere, records_dir).signals) == 1

    # `_x.md` and `.x.md` are no records, but one that cannot be read must not go unseen.
    for start in (b"", b"_", b"."):
        record = commit_names(root, [prefix + b"/" + start + b"bad\xff.md"], parent="main")
        with pytest.raises(ApprovalError, match=r"not UTF-8.*bad\\xff\.md"):
            records_at_commit(root, record)
        signal = commit_names(root, [prefix + b"/signals/" + start + b"bad\xff.md"],
                              parent="main")
        with pytest.raises(ApprovalError, match=r"not UTF-8.*bad\\xff\.md"):
            signals_at_commit(root, signal, records_dir)
