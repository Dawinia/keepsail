"""Writing an event leaves its Change's caches up to date, whoever writes it.

The caches are each Change's summary and the list of finished Changes. The store updates
them itself (`keepsail.store.changes`), so no command, hook or sensor has to, and where
that fails the write still counts. What finds merged Changes is checked in
`tests/integration/lifecycle/test_on_merge_finds_merged.py`.
"""
from __future__ import annotations

import subprocess
import sys
import textwrap
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, ClassVar
from unittest import mock

import pytest
from click.testing import CliRunner

from keepsail.adapters.framework.openspec import OpenSpecAdapter
from keepsail.cli import main
from keepsail.core.change_log import ChangeLog
from keepsail.core.events import Actor, Event
from keepsail.core.ulid import new_event_id
from keepsail.sensors import Sensor, SensorResult, WorkspaceContext
from keepsail.sensors.dispatcher import SensorDispatcher
from keepsail.store import _index, _layout, _writer, changes, governing, history
from tests.change_logs import assert_caches_kept, derive_all, seed, value
from tests.integration.lifecycle.policy_repo import (
    OLD_PROCESS,
    OWNER_PROCESS,
    PolicyRepo,
    v1_policy,
    v2_policy,
)
from tests.integration.lifecycle.test_check_conclusions_flow import delivered, fake_github


@pytest.fixture(autouse=True)
def _no_change_named(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KEEPSAIL_CHANGE_ID", raising=False)


def _event(change: str, kind: str = "gate_bypassed") -> Event:
    return Event(event_id=new_event_id(), type=kind, change_id=change,
                 timestamp="2026-07-03T00:00:00Z", actor=Actor(type="human", identifier="t"),
                 framework="plain", payload={})


def _wrote(root: Path, change: str, write: Callable[[], Any]) -> Any:
    """What WRITE returns, once it has written to CHANGE's log and left its caches current."""
    before = value(root, change).size
    result = write()
    assert value(root, change).size > before, "nothing was written"
    assert_caches_kept(root, change)
    return result


# --- Every command, hook and background job that writes an event -------------------------

def test_the_commands_of_a_delivery(tmp_path: Path) -> None:
    policy, change = v1_policy(), "delivery"
    repo = PolicyRepo(tmp_path / "repo", policy)

    def ok(*args: str, data: Any = None) -> None:
        _wrote(repo.root, change, lambda: repo.ok(*args, data=data))

    def reviewed(kind: str, subject: str) -> None:
        ok("review", "import", change, "--evidence", "-",
           data=repo.evidence(change, kind, subject, OLD_PROCESS, policy,
                              evidence_id=f"{kind}-{subject}"))

    def implemented() -> None:
        _wrote(repo.root, change, lambda: repo.record(change, ["product.txt"]))
        ok("done", change)

    ok("change", "start", change, "--framework", "plain")
    reviewed("plan", _wrote(repo.root, change, lambda: repo.plan(change)))
    revision = _wrote(repo.root, change, lambda: repo.revise(change))
    ok("plan", "withdraw", change, "--candidate", revision, "--reason", "not adopted")
    ok("implementation", "start", change)
    (repo.root / "product.txt").write_text("delivery\n", encoding="utf-8")
    repo.commit("implement")
    implemented()
    ok("implementation", "reopen", change, "--reason", "more work")
    implemented()
    ok("verify", change)
    reviewed("code", repo.state(change).current_code_subject["subject_id"])
    ok("on-merge", "--commit", repo.commit("merge"), "--change", change)
    assert repo.state(change).current_state == "ARCHIVED"


def test_abandoning_a_change(tmp_path: Path) -> None:
    seed(tmp_path, "one", "PLAN_APPROVED")
    args = ["--workspace", str(tmp_path), "change", "abandon", "one", "--reason", "x"]
    assert _wrote(tmp_path, "one", lambda: CliRunner().invoke(main, args)).exit_code == 0


def test_disclosing_a_gate_bypass(tmp_path: Path) -> None:
    policy = v1_policy()
    repo, _ = PolicyRepo.approved(tmp_path / "repo", policy, "delivery", OLD_PROCESS)
    (repo.root / "product.txt").write_text("delivery\n", encoding="utf-8")
    repo.commit("implement")
    repo.record("delivery", ["product.txt"])
    repo.ok("done", "delivery")
    repo.code_review("delivery", OLD_PROCESS, policy)
    repo.ok("verify", "delivery")
    _wrote(repo.root, "delivery", lambda: repo.ok(
        "attest", "write", "delivery", "--disclose-gate-bypass", "the hook was broken"))


def test_accepting_a_policy_change(tmp_path: Path) -> None:
    repo, _ = PolicyRepo.approved(tmp_path / "repo", v1_policy(), "switch", OLD_PROCESS,
                                  risk_boundary="Stop requiring code review")
    repo.write_policy(v2_policy(plan=OWNER_PROCESS, code_review="off"))
    repo.commit("propose the policy")
    _wrote(repo.root, "switch", lambda: repo.ok("policy", "accept", "switch"))


def test_importing_check_conclusions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, head = delivered(tmp_path)
    fake_github(monkeypatch, head, "success")
    _wrote(repo.root, "feature", lambda: repo.ok("checks", "import", "feature"))


def _interrupted_completion(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> PolicyRepo:
    """`done` writes its two events as one transaction and stops before the first byte."""
    repo, _ = PolicyRepo.approved(tmp_path / "repo", v2_policy(), "delivery", OWNER_PROCESS)
    (repo.root / "product.txt").write_text("delivery\n", encoding="utf-8")
    repo.commit("implement")
    repo.record("delivery", ["product.txt"])

    def interrupted(*_args: object) -> None:
        raise OSError("interrupted")

    with monkeypatch.context() as patched:
        patched.setattr(_writer, "_write_all", interrupted)
        assert repo.cli("done", "delivery").exit_code != 0
    assert _layout.completion_journal(repo.root, "delivery").is_file()
    return repo


def test_recovering_a_completion(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _interrupted_completion(tmp_path, monkeypatch)
    _wrote(repo.root, "delivery",
           lambda: repo.ok("change", "recover-completion", "delivery"))
    assert repo.state("delivery").current_state == "READY_TO_MERGE"


def _openspec(root: Path) -> None:
    (root / ".harness").mkdir()
    (root / "openspec/specs").mkdir(parents=True)
    (root / "openspec/changes/foo").mkdir(parents=True)
    (root / "openspec/changes/foo/proposal.md").write_text("## Why\nx\n", encoding="utf-8")


def _scan_once(root: Path) -> None:
    result = CliRunner().invoke(main, ["--workspace", str(root), "adapter", "scan-once",
                                       "openspec"])
    assert result.exit_code == 0, result.output


def _observe(root: Path) -> None:
    from keepsail.daemon.framework_observer import _observe_and_emit

    _observe_and_emit(OpenSpecAdapter(), root)


@pytest.mark.parametrize("scan", [_scan_once, _observe])
def test_observing_a_framework(tmp_path: Path, scan: Callable[[Path], None]) -> None:
    _openspec(tmp_path)
    _wrote(tmp_path, "foo", lambda: scan(tmp_path))


def test_a_bypass_the_edit_hook_records(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from keepsail.daemon.hook_entry import _decide

    seed(tmp_path, "c1", "INTENT_DECLARED")
    (tmp_path / ".harness/gate-disabled").touch()
    monkeypatch.chdir(tmp_path)
    decision = _wrote(tmp_path, "c1", lambda: _decide("Edit", str(tmp_path / "x.py")))
    assert decision.decision == "allow" and not decision.notice


@pytest.mark.parametrize("problem", [None, OSError("the host is away")])
def test_an_opened_pull_request(tmp_path: Path, problem: Exception | None) -> None:
    """Also when the sensor that writes to the pull request crashes afterwards."""
    from keepsail.engineering.gh import GhError

    seed(tmp_path, "one", "PLAN_APPROVED")
    fails = None if problem is None else GhError(str(problem))
    with (mock.patch("keepsail.sensors.pr_decorator.view_pr", return_value={"body": ""},
                     side_effect=fails),
          mock.patch("keepsail.sensors.pr_decorator.edit_pr_body")):
        result = _wrote(tmp_path, "one", lambda: CliRunner().invoke(main, [
            "--workspace", str(tmp_path), "pr", "emit-opened", "--pr", "42", "--change", "one"]))
    assert result.exit_code == (0 if problem is None else 4), result.output


def test_the_knowledge_operations(context_workspace: Any) -> None:
    from keepsail.daemon.context_hook import retrieve_context
    from keepsail.store.context import new_entry

    root = context_workspace.root
    entry = new_entry(root, "change-a", "kept-session", "startup", "keepsail")
    _wrote(root, "change-a", lambda: retrieve_context(root, "change-a", entry["entry_id"], 1))
    args = ["--workspace", str(root), "knowledge", "close-out", "change-a", "--none", "nothing"]
    assert _wrote(root, "change-a", lambda: CliRunner().invoke(main, args)).exit_code == 0


class _Sensor(Sensor):
    name: ClassVar[str] = "example"
    version: ClassVar[str] = "0.1.0"
    triggers_on_events: ClassVar[tuple[str, ...]] = ("plan_ready",)

    def __init__(self, check: Callable[[], SensorResult]) -> None:
        super().__init__()
        self._check = check

    def check(self, trigger: object, context: object) -> SensorResult:
        return self._check()


def _reports() -> SensorResult:
    return SensorResult(status="pass", summary="ok", emit_events=[
        _event("c1", "plan_approved"), _event("c1", "implementation_started")])


def _crashes() -> SensorResult:
    raise RuntimeError("broken")


def _takes_too_long() -> SensorResult:
    import time

    time.sleep(0.5)
    return SensorResult(status="pass", summary="late")


@pytest.mark.parametrize("check, last", [
    (_reports, "implementation_started"), (_crashes, "sensor_crashed"),
    (_takes_too_long, "sensor_timeout_exceeded")])
def test_a_sensor(tmp_path: Path, check: Callable[[], SensorResult], last: str) -> None:
    seed(tmp_path, "c1", "AWAITING_PLAN_REVIEW")
    dispatcher = SensorDispatcher([_Sensor(check)], change_id="c1", timeout_s=0.1,
                                  context=WorkspaceContext(workspace_root=tmp_path))
    _wrote(tmp_path, "c1", lambda: dispatcher.on_event_emit(_event("c1", "plan_ready")))
    assert f'"type":"{last}"' in value(tmp_path, "c1").lines[-1]


# --- The three ways to write, and what they do with the caches ---------------------------

Write = Callable[[Path], "ChangeLog | None"]


def _append(root: Path) -> ChangeLog:
    return changes.append(root, [_event("delivery"), _event("delivery")])


def _emit(root: Path) -> ChangeLog:
    return changes.emit(root, _event("delivery"))


def _recover(root: Path) -> ChangeLog | None:
    return changes.recover_completion(root, "delivery")


@pytest.fixture(params=[_append, _emit, _recover])
def written(request: pytest.FixtureRequest, tmp_path: Path,
            monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Write, int]:
    """A workspace, a way to write to its Change `delivery`, and how many events that adds."""
    write: Write = request.param
    if write is _recover:
        return _interrupted_completion(tmp_path, monkeypatch).root, write, 2
    seed(tmp_path, "delivery", "PLAN_APPROVED")
    return tmp_path, write, 2 if write is _append else 1


def _events(root: Path) -> int:
    return sum(derive_all(root)["delivery"].event_counts.values())


def test_a_write_updates_the_caches_from_what_it_wrote(
        written: tuple[Path, Write, int], monkeypatch: pytest.MonkeyPatch) -> None:
    root, write, _ = written
    read: list[Path] = []
    real = _index.read_log_value
    monkeypatch.setattr(_index, "read_log_value", lambda path: read.append(path) or real(path))
    log = _wrote(root, "delivery", lambda: write(root))
    assert log.content == value(root, "delivery").content
    assert read == []


def test_finishing_a_change_puts_it_on_the_list(tmp_path: Path) -> None:
    seed(tmp_path, "c1", "PLAN_APPROVED")
    _wrote(tmp_path, "c1", lambda: changes.emit(tmp_path, _event("c1", "intent_abandoned")))
    assert "c1" in (_index.read_finished(tmp_path) or ())


def test_the_log_is_released_before_the_caches_are_locked(
        written: tuple[Path, Write, int], monkeypatch: pytest.MonkeyPatch) -> None:
    root, write, _ = written
    held: list[Path] = []
    taken: list[Path] = []
    real = _writer.exclusive_file_lock

    @contextmanager
    def watched(path: Path) -> Iterator[None]:
        taken.append(path)
        assert held == [], f"{path} is taken while {held} is held"
        with real(path):
            held.append(path)
            try:
                yield
            finally:
                held.remove(path)

    for module in (_writer, _index):
        monkeypatch.setattr(module, "exclusive_file_lock", watched)
    _wrote(root, "delivery", lambda: write(root))
    assert taken == [_layout.change_lock(root, "delivery"), _layout.state_lock(root)]


def _no_lock(root: Path, _monkeypatch: pytest.MonkeyPatch) -> None:
    lock = _layout.state_lock(root)
    lock.unlink(missing_ok=True)
    lock.mkdir(parents=True)


def _no_file(_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def full(*_args: object) -> None:
        raise OSError("no space left")

    monkeypatch.setattr(_index, "replace_bytes", full)


def _no_fold(_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_args: object) -> None:
        raise RuntimeError("cannot fold")

    monkeypatch.setattr(_index, "fold", broken)


FAULTS = [_no_lock, _no_file, _no_fold]


@pytest.mark.parametrize("fault", FAULTS)
def test_a_write_counts_when_the_caches_cannot_be_updated(
        written: tuple[Path, Write, int], fault: Callable[..., None],
        monkeypatch: pytest.MonkeyPatch) -> None:
    root, write, added = written
    before = _events(root)
    with monkeypatch.context() as patched:
        fault(root, patched)
        log = write(root)
        assert log is not None and log.content == value(root, "delivery").content
        assert _events(root) == before + added
        # The caches are behind; the edit gate's question is answered from the log.
        state = governing.governing_change(root)
        assert state is not None and state == derive_all(root)["delivery"]
    if fault is _no_lock:
        _layout.state_lock(root).rmdir()
    history.load_summaries(root)
    assert_caches_kept(root, "delivery")


@pytest.mark.parametrize("argv", [["change", "start", "new-change"],
                                  ["change", "abandon", "one", "--reason", "x"]])
def test_a_command_that_wrote_its_event_succeeds_without_the_caches(
        tmp_path: Path, argv: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    seed(tmp_path, "one", "PLAN_APPROVED")
    before = value(tmp_path, argv[2]).size
    _no_lock(tmp_path, monkeypatch)
    result = CliRunner().invoke(main, ["--workspace", str(tmp_path), *argv])
    assert result.exit_code == 0, result.output
    assert result.stderr == ""
    log = value(tmp_path, argv[2])
    assert log.size > before
    assert len(log.lines) == (1 if before == 0 else 4)


@pytest.mark.parametrize("options", [[], ["--json"]])
@pytest.mark.parametrize("state", ["PLAN_APPROVED", "ARCHIVED"])
def test_status_of_one_change_answers_without_the_caches(
        tmp_path: Path, options: list[str], state: str,
        monkeypatch: pytest.MonkeyPatch) -> None:
    seed(tmp_path, "c1", state)

    def status() -> tuple[int, str]:
        result = CliRunner().invoke(main, ["--workspace", str(tmp_path), *options,
                                           "status", "c1"])
        return result.exit_code, result.output

    usual = status()
    assert usual[0] == 0
    assert_caches_kept(tmp_path, "c1")
    _layout.change_summary(tmp_path, "c1").unlink()
    _no_lock(tmp_path, monkeypatch)
    assert status() == usual


# --- Two processes at once ---------------------------------------------------------------

_WORKER = textwrap.dedent("""
    import sys, time
    from pathlib import Path
    from keepsail.store import changes
    from tests.integration.store.test_writes_keep_the_caches import _event

    root, change, ready, last = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]), sys.argv[4:]
    ready.touch()
    deadline = time.monotonic() + 60
    while len(list(ready.parent.glob("ready-*"))) < 2:
        if time.monotonic() > deadline:
            sys.exit(9)
        time.sleep(0.002)
    for _ in range(25):
        changes.emit(root, _event(change))
    for kind in last:
        changes.emit(root, _event(change, kind))
""")


@pytest.mark.parametrize("names, last", [
    (("c1", "c1"), None), (("c1", "c2"), None), (("c1", "c2"), "intent_abandoned")],
    ids=["one Change", "two Changes", "two Changes that finish"])
def test_two_processes_write_at_once(tmp_path: Path, names: tuple[str, str],
                                     last: str | None) -> None:
    root = tmp_path / "work"
    for name in set(names):
        seed(root, name, "PLAN_APPROVED")
    workers = [subprocess.Popen(
        [sys.executable, "-c", _WORKER, str(root), name, str(tmp_path / f"ready-{n}"),
         *([last] if last else [])],
        cwd=Path(__file__).resolve().parents[3], stderr=subprocess.PIPE, text=True,
        encoding="utf-8") for n, name in enumerate(names)]
    try:
        for worker in workers:
            _, said = worker.communicate(timeout=120)
            assert worker.returncode == 0, said
    finally:
        for worker in workers:
            worker.kill()
    for name in set(names):
        counts = derive_all(root)[name].event_counts
        assert counts["gate_bypassed"] == 25 * names.count(name)
        assert_caches_kept(root, name)
