"""What a command says and leaves behind when an event cannot be written.

The store says what a failed write means (`NotWritten`, `AppendUncertain`), and the common
layer of the command line reports it for every command. A refused event leaves nothing
behind for a Change that had nothing. The commands that hints name are run here as printed.
"""
from __future__ import annotations

import json
import re
import shlex
import subprocess
import sys
import textwrap
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import Any
from unittest import mock

import click
import pytest
from click.testing import CliRunner, Result

from keepsail.cli import main
from keepsail.engineering.gh import GhError
from keepsail.sensors.verification_runner import VerificationRunner
from keepsail.store import _layout, _writer, changes
from tests.change_logs import derive_all, event_line, seed, value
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


def _fault(name: str) -> AbstractContextManager[Any]:
    if name == "lock":
        return mock.patch.object(_writer, "exclusive_file_lock",
                                 side_effect=PermissionError("the lock is denied"))
    error = _writer._NothingWritten if name == "nothing" else OSError
    return mock.patch.object(_writer, "_write_all", side_effect=error("the disk went away"))


FAULTS = ("lock", "nothing", "uncertain")


def _clean(result: Result, exit_code: int) -> str:
    """The error output of a command that ended with EXIT_CODE and without a traceback."""
    assert isinstance(result.exception, SystemExit), repr(result.exception)
    assert result.exit_code == exit_code, result.output
    assert "Traceback" not in result.output
    return result.output


def _says(output: str, fault: str) -> None:
    if fault == "uncertain":
        assert "is not known" in output and "nothing was written" not in output, output
    else:
        assert "nothing was written to the log" in output, output


def _fails_clearly(root: Path, change: str, run: Callable[[], Result], *,
                   exit_code: int = 1) -> None:
    """RUN says what happened under each fault, and writes no event."""
    for fault in FAULTS:
        before = value(root, change).content
        with _fault(fault):
            output = _clean(run(), exit_code)
        _says(output, fault)
        assert repr(change) in output
        if exit_code == 1:
            assert output.count("  Hint: ") == 1
            assert ("event log" in output) is (fault == "uncertain")
        assert value(root, change).content == before


# --- Every command that writes an event --------------------------------------------------

def test_the_commands_of_a_delivery(tmp_path: Path) -> None:
    policy, change = v1_policy(), "delivery"
    repo = PolicyRepo(tmp_path / "repo", policy)

    def step(*args: str, data: Any = None, exit_code: int = 1) -> None:
        _fails_clearly(repo.root, change, lambda: repo.cli(*args, data=data),
                       exit_code=exit_code)
        repo.ok(*args, data=data)

    def reviewed(kind: str, subject: str) -> None:
        step("review", "import", change, "--evidence", "-",
             data=repo.evidence(change, kind, subject, OLD_PROCESS, policy,
                                evidence_id=f"{kind}-{subject}"))

    commitment = ("--commitment", "goal=Deliver the approved change")
    step("change", "start", change, "--framework", "plain")
    step("plan", "ready", change, "--plan", "plan.md", "--scope", "[plan.md]", *commitment)
    reviewed("plan", repo.state(change).pending_revision["subject"]["subject_id"])
    step("plan", "redeclare", change, "--reason", "revise", "--plan", "plan.md", *commitment)
    revision = repo.state(change).pending_revision["subject"]["subject_id"]
    step("plan", "withdraw", change, "--candidate", revision, "--reason", "not adopted")
    step("implementation", "start", change)
    (repo.root / "product.txt").write_text("delivery\n", encoding="utf-8")
    repo.commit("implement")

    def implemented() -> None:
        step("implementation", "record", change, "--assessment", "-", data={
            "affected_commitments": ["goal"], "conclusion": "within_approval",
            "reasons": ["Implement the approved change."], "references": ["product.txt"]})
        step("done", change, exit_code=2)  # it handles system errors itself

    implemented()
    step("implementation", "reopen", change, "--reason", "more work")
    implemented()
    step("verify", change, "--rerun")
    reviewed("code", repo.state(change).current_code_subject["subject_id"])
    with (mock.patch("keepsail.sensors.pr_decorator.view_pr", return_value={"body": ""}),
          mock.patch("keepsail.sensors.pr_decorator.edit_pr_body")):
        step("pr", "emit-opened", "--pr", "1", "--change", change)
    step("attest", "write", change, "--disclose-gate-bypass", "the hook was broken")
    step("on-merge", "--commit", repo.commit("merge"), "--change", change)
    assert repo.state(change).current_state == "ARCHIVED"


def test_abandoning_a_change(tmp_path: Path) -> None:
    seed(tmp_path, "one", "PLAN_APPROVED")
    _fails_clearly(tmp_path, "one", lambda: _run(tmp_path, "change", "abandon", "one"))


def test_scanning_a_framework(tmp_path: Path) -> None:
    (tmp_path / ".harness").mkdir()
    proposal = tmp_path / "openspec/changes/one/proposal.md"
    proposal.parent.mkdir(parents=True)
    proposal.write_text("# One\n", encoding="utf-8")
    _fails_clearly(tmp_path, "one", lambda: _run(tmp_path, "adapter", "scan-once", "openspec"))


def test_commands_with_a_handling_of_their_own(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, context_workspace: Any) -> None:
    """They keep their exit code; what the store says is in their message."""
    repo, _ = PolicyRepo.approved(tmp_path / "policy", v1_policy(), "switch", OLD_PROCESS,
                                  risk_boundary="Stop requiring code review")
    repo.write_policy(v2_policy(plan=OWNER_PROCESS, code_review="off"))
    repo.commit("propose the policy")
    _fails_clearly(repo.root, "switch", lambda: repo.cli("policy", "accept", "switch"),
                   exit_code=2)
    checked, head = delivered(tmp_path)
    fake_github(monkeypatch, head, "success")
    _fails_clearly(checked.root, "feature", lambda: checked.cli("checks", "import", "feature"),
                   exit_code=2)
    root = context_workspace.root
    for fault in FAULTS:
        with _fault(fault):
            _says(_clean(_run(root, "knowledge", "close-out", "change-a", "--none", "x"), 1),
                  fault)


# --- A completion of two events ----------------------------------------------------------

def _implemented(tmp_path: Path) -> PolicyRepo:
    repo, _ = PolicyRepo.approved(tmp_path / "repo", v2_policy(), "delivery", OWNER_PROCESS)
    (repo.root / "product.txt").write_text("delivery\n", encoding="utf-8")
    repo.commit("implement")
    repo.record("delivery", ["product.txt"])
    repo.ok("verify", "delivery")
    return repo


def test_a_completion_that_stops_before_its_journal_wrote_nothing(tmp_path: Path) -> None:
    repo = _implemented(tmp_path)
    with mock.patch.object(_writer.tempfile, "NamedTemporaryFile",
                           side_effect=OSError("the disk went away")):
        output = _clean(repo.cli("done", "delivery"), 2)
    _says(output, "nothing")
    assert "not needed" in repo.ok("change", "recover-completion", "delivery").output


def test_a_completion_that_stops_after_its_journal_can_be_recovered(tmp_path: Path) -> None:
    repo = _implemented(tmp_path)
    for error in (OSError, _writer._NothingWritten):  # the journal stays in both cases
        with (mock.patch.object(_writer, "_write_all", side_effect=error("the disk went away")),
              pytest.raises(changes.AppendUncertain) as caught):
            _complete(repo)
        assert caught.value.pending
        with mock.patch.object(_writer, "_write_all", side_effect=OSError("still away")):
            output = _clean(repo.cli("change", "recover-completion", "delivery"), 2)
        _says(output, "uncertain")
        _layout.completion_journal(repo.root, "delivery").unlink()
    with mock.patch.object(_writer, "_write_all", side_effect=OSError("the disk went away")):
        output = _clean(repo.cli("done", "delivery"), 2)
    _says(output, "uncertain")
    assert "recover-completion delivery" in output
    repo.ok("change", "recover-completion", "delivery")
    assert repo.state("delivery").current_state == "READY_TO_MERGE"


@pytest.mark.parametrize("failing", ["lock", "release", "journal", "log", "write"])
def test_a_recovery_that_fails_leaves_open_what_happened(tmp_path: Path, failing: str) -> None:
    repo = _implemented(tmp_path)
    with mock.patch.object(_writer, "_write_all", side_effect=OSError("the disk went away")):
        _clean(repo.cli("done", "delivery"), 2)
    denied = PermissionError("access is denied")
    if failing in ("lock", "release"):
        real_lock = _writer.exclusive_file_lock

        @contextmanager
        def lock(path: Path) -> Iterator[None]:
            if failing == "release":  # the events are written by then
                with real_lock(path):
                    yield
            raise denied

        fault: Any = mock.patch.object(_writer, "exclusive_file_lock", lock)
    elif failing == "write":
        fault = mock.patch.object(_writer, "_write_all", side_effect=denied)
    else:
        real_read = Path.read_bytes
        target = (_layout.completion_journal if failing == "journal" else _layout.change_log)(
            repo.root, "delivery")

        def read(path: Path) -> bytes:
            if path.name == target.name and path.parent.name == target.parent.name:
                raise denied
            return real_read(path)

        fault = mock.patch.object(Path, "read_bytes", read)
    with fault:
        output = _clean(repo.cli("change", "recover-completion", "delivery"), 2)
    _says(output, "uncertain")
    assert "access is denied" in output
    assert output.count("  Hint: ") == 1
    assert _follow(output).exit_code == 0  # the command of the hint
    assert repo.state("delivery").current_state == "READY_TO_MERGE"


def test_a_journal_that_does_not_fit_is_refused_as_before(tmp_path: Path) -> None:
    repo = _implemented(tmp_path)
    with mock.patch.object(_writer, "_write_all", side_effect=OSError("the disk went away")):
        _clean(repo.cli("done", "delivery"), 2)
    _layout.completion_journal(repo.root, "delivery").write_text("not JSON", encoding="utf-8")
    output = _clean(repo.cli("change", "recover-completion", "delivery"), 2)
    assert "pending completion cannot be recovered: cannot read JSON record" in output
    assert "is not known" not in output


def test_a_completion_whose_journal_is_not_synced_can_be_recovered(tmp_path: Path) -> None:
    repo = _implemented(tmp_path)
    journal = _layout.completion_journal(repo.root, "delivery")

    def failing(folder: Path) -> None:
        if journal.is_file():
            raise OSError("the disk went away")

    with mock.patch.object(_writer, "_sync_directory", failing):
        _says(_clean(repo.cli("done", "delivery"), 2), "uncertain")
    assert journal.is_file()
    repo.ok("change", "recover-completion", "delivery")
    assert repo.state("delivery").current_state == "READY_TO_MERGE"


def _complete(repo: PolicyRepo) -> None:
    """The append of `done`, called without the command's own handling."""
    real = changes.append

    def direct(*args: Any, **kwargs: Any) -> Any:
        try:
            return real(*args, **kwargs)
        except changes.AppendUncertain as exc:
            raised.append(exc)
            raise

    raised: list[changes.AppendUncertain] = []
    with mock.patch.object(changes, "append", direct):
        repo.cli("done", "delivery")
    raise raised[-1]


# --- Disclosing a gate bypass --------------------------------------------------------------

DISCLOSE = ("--disclose-gate-bypass", "the hook was broken")


@pytest.fixture
def ready(tmp_path: Path) -> PolicyRepo:
    """A Change whose delivery can be recorded."""
    def build(root: Path) -> tuple[PolicyRepo]:
        policy = v1_policy()
        repo, _ = PolicyRepo.approved(root, policy, "delivery", OLD_PROCESS)
        (repo.root / "product.txt").write_text("delivery\n", encoding="utf-8")
        repo.commit("implement")
        repo.record("delivery", ["product.txt"])
        repo.ok("done", "delivery")
        repo.code_review("delivery", OLD_PROCESS, policy)
        repo.ok("verify", "delivery")
        return (repo,)

    return PolicyRepo.prepared(tmp_path / "repo", "failed-writes-ready", build)[0]


def _disclosures(root: Path) -> int:
    return value(root, "delivery").content.count(b"gate_bypass_disclosed")


@pytest.mark.parametrize("change", ["no-such-change", "Bad Slug", "a/b"])
def test_disclosing_for_no_change_is_refused_like_writing_the_record(
        tmp_path: Path, change: str) -> None:
    (tmp_path / ".harness").mkdir()
    plain = _clean(_run(tmp_path, "attest", "write", change), 1)
    assert _clean(_run(tmp_path, "attest", "write", change, *DISCLOSE), 1) == plain
    assert "  Hint: " in plain
    assert _changes_here(tmp_path) == []


def test_disclosing_for_an_unfinished_change_writes_no_event(tmp_path: Path) -> None:
    repo, _ = PolicyRepo.approved(tmp_path / "repo", v1_policy(), "delivery", OLD_PROCESS)
    before = value(repo.root, "delivery").content
    plain = _clean(repo.cli("attest", "write", "delivery"), 1)
    assert "requires a completed Change" in plain
    for _ in range(3):
        assert _clean(repo.cli("attest", "write", "delivery", *DISCLOSE), 1) == plain
    assert value(repo.root, "delivery").content == before


def test_disclosing_for_an_unreadable_log(tmp_path: Path) -> None:
    _layout.change_log(tmp_path, "delivery").mkdir(parents=True)
    for args, code in (((), 1), (DISCLOSE, 2)):
        output = _clean(_run(tmp_path, "attest", "write", "delivery", *args), code)
        assert "cannot be read" in output and "  Hint: " in output


def test_disclosing_in_a_damaged_log(ready: PolicyRepo) -> None:
    path = _layout.change_log(ready.root, "delivery")
    whole = path.read_bytes()
    for damage, code in ((b'{"cut off', 1), (b"\xff\xfe\n", 2)):
        path.write_bytes(whole + damage)
        output = _clean(ready.cli("attest", "write", "delivery", *DISCLOSE), code)
        assert "  Hint: " in output
        assert path.read_bytes() == whole + damage


def test_disclosing_while_the_log_changes_is_refused(ready: PolicyRepo) -> None:
    from keepsail.cli import attest

    real = attest.build_attestation

    def meanwhile(root: Path, change: str, **kwargs: Any) -> Any:
        record = real(root, change, **kwargs)
        with _layout.change_log(root, change).open("ab") as log:
            log.write(event_line(change, "gate_bypassed").encode())
        return record

    with mock.patch.object(attest, "build_attestation", meanwhile):
        output = _clean(ready.cli("attest", "write", "delivery", *DISCLOSE), 1)
    assert "changed after it was read" in output and "Run the command again." in output
    assert _disclosures(ready.root) == 0
    assert not (ready.harness / "attestations/v4/delivery.jsonl").exists()
    ready.ok("attest", "write", "delivery", *DISCLOSE)
    assert _disclosures(ready.root) == 1


def test_a_disclosure_whose_record_is_not_written_is_reported_as_recorded(
        ready: PolicyRepo) -> None:
    from keepsail.cli import attest

    with mock.patch.object(attest, "write_attestation", side_effect=OSError("no space left")):
        output = _clean(ready.cli("attest", "write", "delivery", *DISCLOSE), 1)
    assert "the disclosure is recorded" in output and "no space left" in output
    assert _disclosures(ready.root) == 1
    assert _follow(output).exit_code == 0  # the command of the hint, without the disclosure
    assert _disclosures(ready.root) == 1
    record = (ready.harness / "attestations/v4/delivery.jsonl").read_text(encoding="utf-8")
    assert "the hook was broken" in record


# --- A refused event leaves nothing behind -------------------------------------------------

def _run(root: Path, *args: str) -> Result:
    return CliRunner().invoke(main, ["--workspace", str(root), *args])


def _changes_here(root: Path) -> list[str]:
    folder = _layout.changes_dir(root)
    return sorted(p.name for p in folder.iterdir() if p.is_dir()) if folder.is_dir() else []


@pytest.mark.parametrize("args", [
    ("attest", "write", "nothing-here", *DISCLOSE),
    ("change", "abandon", "nothing-here"),
    ("change", "recover-completion", "nothing-here"),
    ("plan", "ready", "nothing-here"),
    ("plan", "redeclare", "nothing-here", "--reason", "x"),
    ("plan", "withdraw", "nothing-here", "--candidate", "x", "--reason", "x"),
    ("implementation", "start", "nothing-here"),
    ("implementation", "reopen", "nothing-here", "--reason", "x"),
    ("pr", "emit-opened", "--pr", "1", "--change", "nothing-here"),
    ("on-merge", "--commit", "abc1234", "--change", "nothing-here"),
    ("verify", "nothing-here"),
    ("done", "nothing-here"),
    ("adapter", "scan-once", "openspec"),
], ids=lambda args: "-".join(args[:2]))
def test_a_refused_event_leaves_no_directory(tmp_path: Path, args: tuple[str, ...]) -> None:
    root = PolicyRepo(tmp_path / "repo", None).root
    tasks = root / "openspec/changes/nothing-here/tasks.md"
    tasks.parent.mkdir(parents=True)
    tasks.write_text("- [ ] one\n", encoding="utf-8")
    result = _run(root, *args)
    assert result.exception is None or isinstance(result.exception, SystemExit), result.exception
    assert _changes_here(root) == []


def test_a_refused_event_does_not_occupy_a_name(tmp_path: Path) -> None:
    (tmp_path / ".harness").mkdir()
    assert _run(tmp_path, "plan", "ready", "My-Feature-One").exit_code == 2
    assert _run(tmp_path, "change", "start", "my-feature-one").exit_code == 0


def test_a_first_write_between_the_two_judgements(tmp_path: Path) -> None:
    """The judgement before the directory exists allows an event; the one under the lock sees
    what another process wrote meanwhile, and decides."""
    (tmp_path / ".harness").mkdir()
    real = _writer.ChangeWriter._judge
    judged: list[bytes] = []

    def judge(self: Any, prefix: Any, *args: Any, **kwargs: Any) -> None:
        real(self, prefix, *args, **kwargs)
        judged.append(prefix.content)
        if len(judged) == 1:
            for verb in ("start", "abandon"):
                assert _run(tmp_path, "change", verb, "one").exit_code == 0

    with mock.patch.object(_writer.ChangeWriter, "_judge", judge):
        assert _run(tmp_path, "change", "start", "one").exit_code != 0
    assert judged[0] == b""
    assert [json.loads(line)["type"] for line in value(tmp_path, "one").content.splitlines()] == [
        "intent_declared", "intent_abandoned"]


def test_first_writes_of_two_kinds_at_once(tmp_path: Path) -> None:
    """Processes start and abandon one Change that has no directory yet: what each reports
    is what the log holds, and the log is legal in the order it was written."""
    script = textwrap.dedent("""
        import sys
        from pathlib import Path
        from keepsail.core.events import Actor, Event
        from keepsail.store import changes
        root, kind, name = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
        event = Event(event_id=name, type=kind, change_id="one",
                      timestamp="2026-07-03T00:00:00Z", actor=Actor(type="human", identifier="t"),
                      framework="plain", payload={})
        print("up", flush=True)
        sys.stdin.readline()
        try:
            changes.emit(root, event)
        except changes.EmitPreconditionError:
            print("refused")
        else:
            print("written")
    """)
    (tmp_path / ".harness").mkdir()
    kinds = ["intent_declared", "intent_abandoned"] * 4
    running = [subprocess.Popen([sys.executable, "-c", script, str(tmp_path), kind, f"ev-{n}"],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                encoding="utf-8")
               for n, kind in enumerate(kinds)]
    for process in running:
        assert process.stdout is not None and process.stdout.readline() == "up\n"
    for process in running:
        assert process.stdin is not None
        process.stdin.write("go\n")
        process.stdin.flush()
    said = [process.communicate(timeout=60)[0].strip() for process in running]
    assert set(said) <= {"written", "refused"}, said
    rows = [json.loads(line) for line in value(tmp_path, "one").lines]
    assert sorted(row["event_id"] for row in rows) == sorted(
        f"ev-{n}" for n, answer in enumerate(said) if answer == "written")
    if rows:
        assert rows[0]["type"] == "intent_declared"
        assert derive_all(tmp_path)["one"].event_counts
        abandoned = [n for n, row in enumerate(rows) if row["type"] == "intent_abandoned"]
        assert abandoned in ([], [len(rows) - 1])


# --- The commands that hints name ------------------------------------------------------------

def _named(output: str) -> list[str]:
    """The arguments of the `keepsail` command the hint names first."""
    command = re.search(r"`(keepsail [^`]+)`", output.partition("  Hint: ")[2])
    assert command is not None, output
    return shlex.split(command[1])[1:]


def _follow(output: str) -> Result:
    return CliRunner().invoke(main, _named(output))


@pytest.fixture
def away(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A workspace with a space in its path, given as a relative path; `elsewhere` has a
    Change of the same name."""
    seed(tmp_path / "elsewhere", "one", "INTENT_DECLARED")
    seed(tmp_path / "my repo", "one", "PLAN_APPROVED")
    monkeypatch.chdir(tmp_path)
    return Path("my repo")


def _late(*_args: object) -> None:
    time.sleep(2)


@pytest.mark.parametrize("behaviour, kind", [
    (RuntimeError("the root cause"), "sensor_crashed"), (_late, "sensor_timeout_exceeded")])
def test_the_hint_of_verify_shows_the_cause(
        away: Path, monkeypatch: pytest.MonkeyPatch, behaviour: Any, kind: str) -> None:
    (away / ".harness/verification.yaml").write_text("checks: []\n", encoding="utf-8")
    monkeypatch.setattr("keepsail.cli.verify.ONESHOT_DISPATCHER_TIMEOUT_S", 0.1
                        if kind == "sensor_timeout_exceeded" else 60)
    with mock.patch.object(VerificationRunner, "check", side_effect=behaviour):
        output = _run(away, "verify", "one").output
    assert "verification did not complete" in output
    _shows(output, monkeypatch, kind, "the root cause" if kind == "sensor_crashed" else None)


def test_the_hint_of_a_failed_decorator_shows_the_cause(
        away: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with mock.patch("keepsail.sensors.pr_decorator.view_pr",
                    side_effect=GhError("the host is away")):
        result = _run(away, "pr", "emit-opened", "--pr", "42", "--change", "one")
    assert result.exit_code == 4
    _shows(result.output, monkeypatch, "sensor_crashed", "the host is away")


def test_the_hint_of_an_uncertain_write_shows_the_events(
        away: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _fault("uncertain"):
        output = _clean(_run(away, "change", "abandon", "one"), 1)
    _shows(output, monkeypatch, "plan_approved", None)


def _shows(output: str, monkeypatch: pytest.MonkeyPatch, kind: str, reason: str | None) -> None:
    """The command of the hint, run from another workspace, ends with KIND and REASON."""
    monkeypatch.chdir("elsewhere")
    followed = _follow(output)
    assert followed.exit_code == 0, followed.output
    last = json.loads(followed.output)["data"]["events"][-1]
    assert (last["change_id"], last["type"]) == ("one", kind)
    if reason is not None:
        assert last["payload"]["reason"] == reason


def test_a_refused_pr_opened_shows_events_only_where_there_are_some(tmp_path: Path) -> None:
    (tmp_path / ".harness").mkdir()
    args = ("pr", "emit-opened", "--pr", "42", "--change", "one")
    output = _clean(_run(tmp_path, *args), 1)
    assert "it has no log in this workspace" in output and "event log" not in output
    log = seed(tmp_path, "one", "INTENT_DECLARED")
    log.write_bytes(log.read_bytes() + b'{"cut off')
    output = _clean(_run(tmp_path, *args), 1)
    followed = _follow(output)
    assert [e["type"] for e in json.loads(followed.output)["data"]["events"]] == [
        "intent_declared"]


def test_without_a_workspace_option_the_hint_names_none(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seed(tmp_path, "one", "PLAN_APPROVED")
    monkeypatch.chdir(tmp_path)
    with _fault("uncertain"):
        output = _clean(CliRunner().invoke(main, ["change", "abandon", "one"]), 1)
    assert _named(output) == ["--json", "event", "log", "one"]


def _printed_for(root: Path) -> str:
    """The command of a hint, given to a user who named ROOT."""
    from keepsail.cli.errors import events_command

    with click.Context(main, obj={"workspace": str(root)}):
        return events_command("one")


def _shells(line: str) -> list[Any]:
    """The shells people use here, each about to run LINE."""
    if sys.platform != "win32":
        return [["sh", "-c", line]]
    core = subprocess.run(["git", "--exec-path"], capture_output=True, check=True,
                          encoding="utf-8").stdout.strip()
    bash = next(folder / "bin/bash.exe" for folder in Path(core).parents
                if (folder / "bin/bash.exe").is_file())  # not the one of WSL on the PATH
    return [["powershell", "-NoProfile", "-Command", f"& {line}"], f'cmd /d /s /c "{line}"',
            [str(bash), "-c", line]]


@pytest.mark.parametrize("name", ["plain", "my repo", "it's", "a&b (1)", "a;b, [c]=~#@^{d}"])
def test_a_shell_reads_the_printed_command_as_meant(tmp_path: Path, name: str) -> None:
    root = tmp_path / name
    root.mkdir()
    show = tmp_path / "show.py"
    show.write_text("import json, sys\nprint(json.dumps(sys.argv[1:]))\n", encoding="utf-8")
    line = (f'"{Path(sys.executable).as_posix()}" "{show.as_posix()}" '
            + _printed_for(root).removeprefix("keepsail "))
    for shell in _shells(line):
        said = subprocess.run(shell, capture_output=True, check=True, encoding="utf-8")
        assert json.loads(said.stdout) == [
            "--workspace", root.resolve().as_posix(), "--json", "event", "log", "one"], shell


@pytest.mark.parametrize("name", ["my $HOME", "a`b", "%PATH%", "wow!", "“this”"])
def test_a_path_the_shells_read_differently(tmp_path: Path, name: str) -> None:
    """Only sh has a quoting for it. On Windows the hint has words in its place."""
    root = tmp_path / name
    printed = _printed_for(root)
    if sys.platform == "win32":
        assert printed == ("keepsail --workspace <the workspace you gave> "
                           "--json event log one")
    else:
        assert shlex.split(printed)[1:3] == ["--workspace", root.resolve().as_posix()]


def test_only_the_switch_names_the_former_log() -> None:
    """Everything else that tells where events are must name the Change's own log."""
    source = Path(changes.__file__).parents[1]
    naming = {path.relative_to(source).as_posix() for path in source.rglob("*")
              if path.suffix in {".py", ".md", ".yml", ".yaml", ".toml"}
              and ".harness/events.jsonl" in path.read_text(encoding="utf-8")}
    assert naming == {
        "cli/state.py", "store/_layout.py", "store/_legacy_log.py", "store/_switch.py",
        "store/governing.py",  # the switch from the former log
        "core/paths.py",  # what Git ignores
    }
