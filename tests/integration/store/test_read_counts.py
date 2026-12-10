"""COST: how many times a command reads a Change's log content (plan COST).

Counts reads of `.harness/changes/<id>/events.jsonl` through `Path.read_bytes` /
`Path.read_text` (every log read in keepsail goes through one of them): derivations
share one log value, and an append returns the log value after it, so the refresh
that follows an append does not read the log again.
"""
from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.integration.lifecycle.policy_repo import OWNER_PROCESS, PolicyRepo, v2_policy

CHANGE = "counted"


class _Reads:
    def __init__(self) -> None:
        self.paths: list[Path] = []

    def of(self, change: str) -> int:
        return sum(1 for p in self.paths if p.name == "events.jsonl" and p.parent.name == change)

    def reset(self) -> None:
        self.paths.clear()


@pytest.fixture
def reads(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Reads]:
    counter = _Reads()
    original_bytes, original_text = Path.read_bytes, Path.read_text

    def read_bytes(self: Path) -> bytes:
        counter.paths.append(self)
        return original_bytes(self)

    def read_text(self: Path, *args: object, **kwargs: object) -> str:
        counter.paths.append(self)
        return original_text(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    monkeypatch.setattr(Path, "read_text", read_text)
    yield counter


def _approved(tmp_path: Path) -> PolicyRepo:
    repo, _ = PolicyRepo.approved(tmp_path / "repo", v2_policy(), CHANGE, OWNER_PROCESS)
    return repo


def test_status_of_one_change_reads_its_log_at_most_once(tmp_path: Path, reads: _Reads) -> None:
    repo = _approved(tmp_path)
    reads.reset()
    repo.ok("status", CHANGE)
    assert reads.of(CHANGE) <= 1


def test_plan_ready_reads_the_log_at_most_twice(tmp_path: Path, reads: _Reads) -> None:
    repo = PolicyRepo(tmp_path / "repo", v2_policy())
    repo.ok("change", "start", CHANGE, "--framework", "plain")
    reads.reset()
    repo.ok("plan", "ready", CHANGE, "--plan", "plan.md", "--scope", "[plan.md]",
            "--commitment", "goal=Deliver the approved change")
    assert reads.of(CHANGE) <= 2  # the view before the write + the in-lock validation


def test_implementation_record_reads_the_log_at_most_twice(tmp_path: Path,
                                                           reads: _Reads) -> None:
    repo = _approved(tmp_path)
    (repo.root / "product.txt").write_text("delivery\n", encoding="utf-8")
    repo.commit("implement")
    reads.reset()
    repo.record(CHANGE, ["product.txt"])
    assert reads.of(CHANGE) <= 2


def test_hook_decision_reads_no_change_log(tmp_path: Path, reads: _Reads,
                                           monkeypatch: pytest.MonkeyPatch) -> None:
    from keepsail.daemon.hook_entry import _decide

    repo = _approved(tmp_path)
    monkeypatch.chdir(repo.root)
    monkeypatch.delenv("KEEPSAIL_CHANGE_ID", raising=False)
    reads.reset()
    decision, _reason, _next = _decide("Edit", str(repo.root / "product.txt"))
    assert decision == "allow"
    assert reads.of(CHANGE) == 0  # the state index only, as on main


def test_context_hook_decision_reads_the_bound_log_at_most_once(
        context_workspace: object, reads: _Reads, monkeypatch: pytest.MonkeyPatch) -> None:
    from keepsail.daemon.hook_entry import _decide
    from keepsail.store.context import new_entry

    root = context_workspace.root  # type: ignore[attr-defined]
    new_entry(root, "change-a", "counted-session", "startup", "keepsail")
    monkeypatch.chdir(root)
    reads.reset()
    _decide("Edit", str(root / "src/db.py"), context_session="counted-session",
            context_change="change-a")
    assert reads.of("change-a") <= 1
    assert reads.of("change-a") == 1  # the bound Change is read, once


def _drop_index_and_other_summary(repo: PolicyRepo, other: str) -> None:
    """A lost index (cache repair) and another Change whose summary is gone."""
    from keepsail.store import _layout

    _layout.state_index(repo.root).unlink()
    _layout.change_summary(repo.root, other).unlink()


def _index_changes(repo: PolicyRepo) -> set[str]:
    from keepsail.store import _layout
    from keepsail.store._index import read_entries

    return set(read_entries(_layout.state_index(repo.root)))


def test_index_repair_reads_another_log_only_when_its_summary_is_missing(
        tmp_path: Path, reads: _Reads) -> None:
    """Index repair is a workspace-level cache repair (owner decision 2026-12-10): the
    rebuilt index must not hide an unfinished Change from the hook, so a Change whose
    summary is missing is re-folded from its own log; this Change's log is read once."""
    repo = _approved(tmp_path)
    repo.ok("change", "start", "other", "--framework", "plain")
    _drop_index_and_other_summary(repo, "other")
    reads.reset()
    repo.ok("status", CHANGE)
    assert reads.of(CHANGE) <= 1
    assert reads.of("other") == 1
    assert {CHANGE, "other"} <= _index_changes(repo)


def test_index_repair_reads_no_other_log_with_a_current_summary(
        tmp_path: Path, reads: _Reads) -> None:
    from keepsail.store import _layout

    repo = _approved(tmp_path)
    repo.ok("change", "start", "other", "--framework", "plain")
    _layout.state_index(repo.root).unlink()
    reads.reset()
    repo.ok("status", CHANGE)
    assert reads.of(CHANGE) <= 1
    assert reads.of("other") == 0
    assert {CHANGE, "other"} <= _index_changes(repo)


def test_index_repair_after_an_append_uses_the_appended_value(
        tmp_path: Path, reads: _Reads) -> None:
    repo = _approved(tmp_path)
    repo.ok("change", "start", "other", "--framework", "plain")
    (repo.root / "product.txt").write_text("delivery\n", encoding="utf-8")
    repo.commit("implement")
    _drop_index_and_other_summary(repo, "other")
    reads.reset()
    repo.record(CHANGE, ["product.txt"])
    assert reads.of(CHANGE) <= 2
    assert reads.of("other") == 1  # missing summary: re-folded once, from its own log
    assert {CHANGE, "other"} <= _index_changes(repo)


def test_verify_derives_one_run_from_one_read(tmp_path: Path, reads: _Reads) -> None:
    from keepsail.sensors import Activity, WorkspaceContext
    from keepsail.sensors.verification_runner import VerificationRunner

    repo = _approved(tmp_path)
    context = WorkspaceContext(workspace_root=repo.root, git_branch=None,
                               active_change_id=CHANGE, framework="plain")
    reads.reset()
    VerificationRunner().check(Activity(type="cli_verify", change_id=CHANGE, payload={}),
                               context)
    # The approval, the reusable conclusions and both baseline checks come from one view.
    assert reads.of(CHANGE) == 1


def _log_lines(root: Path, change: str) -> int:
    from keepsail.store import _layout

    path = _layout.change_log(root, change)
    return len(path.read_bytes().splitlines()) if path.exists() else 0


def test_verify_command_derives_from_one_view(tmp_path: Path, reads: _Reads) -> None:
    """`verify`'s precheck and its run share the command's one view; each append it
    makes validates once more under the Change's lock."""
    repo = _approved(tmp_path)
    before = _log_lines(repo.root, CHANGE)
    reads.reset()
    repo.ok("verify", CHANGE)
    counted = reads.of(CHANGE)
    reads.reset()
    appended = _log_lines(repo.root, CHANGE) - before
    assert appended >= 1
    assert counted <= 1 + appended


def test_done_derives_from_one_view(tmp_path: Path, reads: _Reads) -> None:
    """`done`'s state gate, approval, baseline checks and code subject share one view;
    its append validates once more under the lock."""
    repo = _approved(tmp_path)
    (repo.root / "product.txt").write_text("delivery\n", encoding="utf-8")
    repo.commit("implement")
    repo.record(CHANGE, ["product.txt"])
    repo.commit("record")
    reads.reset()
    result = repo.cli("done", CHANGE)
    counted = reads.of(CHANGE)
    reads.reset()
    assert result.exit_code == 0, result.output
    assert counted <= 2  # the command's view + the in-lock validation


def test_knowledge_close_out_derives_from_one_view(context_workspace: object,
                                                   reads: _Reads) -> None:
    """The close-out's facts and the note it appends share one view of the Change."""
    from click.testing import CliRunner

    from keepsail.cli import main

    root = context_workspace.root  # type: ignore[attr-defined]
    reads.reset()
    result = CliRunner().invoke(main, ["--workspace", str(root), "knowledge", "close-out",
                                       "change-a", "--none", "nothing to capture"])
    counted = reads.of("change-a")
    reads.reset()
    assert result.exit_code == 0, result.output
    assert counted <= 2  # the command's view + the in-lock validation


def test_context_supply_derives_from_one_view(context_workspace: object, reads: _Reads) -> None:
    """Context supply decides the projection, the operation and the delivery on one view,
    and checks the result on the value the delivery appended."""
    from keepsail.daemon.context_hook import retrieve_context
    from keepsail.store.context import new_entry

    root = context_workspace.root  # type: ignore[attr-defined]
    entry = new_entry(root, "change-a", "supply-session", "startup", "keepsail")
    reads.reset()
    retrieve_context(root, "change-a", entry["entry_id"], 1)
    assert reads.of("change-a") <= 2  # the command's view + the in-lock validation
