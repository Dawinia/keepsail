"""A command about the current work leaves finished Changes closed.

What is checked is the actual file access (opening, listing and `stat`), never the time.
A list of finished Changes that is missing, damaged or incomplete makes such a command
slower once and changes nothing it says; the command then completes the list.
"""
from __future__ import annotations

import builtins
import io
import json
import os
import shutil
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from click.testing import CliRunner

from keepsail.cli import main
from keepsail.core.change_log import ChangeLog
from keepsail.store import _layout, changes, governing, history
from tests.change_logs import event_line, seed

OLD = ("old-0", "old-1", "old-2")
#: Commands that ask about the current work without naming a Change.
CURRENT = [
    ["status"],
    ["--json", "status"],
    ["on-merge"],
    ["--json", "on-merge"],
    ["change", "list", "--active"],
    ["--json", "change", "list", "--active"],
    ["change", "list", "--state", "PLAN_APPROVED"],
]
RESUME = ["change", "resume"]


@pytest.fixture(autouse=True)
def _nothing_named(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KEEPSAIL_CHANGE_ID", raising=False)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """Three finished and two unfinished Changes, every cache complete."""
    (tmp_path / ".harness").mkdir()
    for change, state in zip(OLD, ("ARCHIVED", "ABANDONED", "ARCHIVED"), strict=True):
        seed(tmp_path, change, state)
    seed(tmp_path, "first", "PLAN_APPROVED", at="2026-07-03T00:00:00Z")
    seed(tmp_path, "second", "INTENT_DECLARED", at="2026-07-02T12:00:00Z")
    history.load_summaries(tmp_path)
    assert _listed(tmp_path) == list(OLD)
    return tmp_path


def _listed(root: Path) -> list[str]:
    return json.loads(_layout.finished_changes(root).read_text(encoding="utf-8"))["changes"]


def _missing(root: Path) -> None:
    _layout.finished_changes(root).unlink()


def _damaged(root: Path) -> None:
    _layout.finished_changes(root).write_bytes(b'{"version": "finished-ch')


def _incomplete(root: Path) -> None:
    path = _layout.finished_changes(root)
    data = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**data, "changes": ["old-1"]}), encoding="utf-8")


BROKEN = [_missing, _damaged, _incomplete]


@contextmanager
def _touched(root: Path) -> Iterator[set[str]]:
    """The Changes whose directory, or anything in it, is opened, listed or stat'ed, or
    whose entry in a listing is asked for more than its name."""
    base = os.path.join(os.path.abspath(_layout.changes_dir(root)), "")
    names: set[str] = set()
    changes_there = [name for name in os.listdir(base) if not name.startswith(".")]

    def note(path: object) -> None:
        if isinstance(path, (str, os.PathLike)):
            full = os.path.abspath(os.fspath(path))
            if full.startswith(base):
                names.add(full[len(base):].split(os.sep)[0])

    def watching(real: Callable) -> Callable:
        def call(path=".", *args, **kwargs):  # type: ignore[no-untyped-def]
            note(path)
            return real(path, *args, **kwargs)

        return call

    def globbing(real: Callable) -> Callable:
        def call(path: Path, *args, **kwargs):  # type: ignore[no-untyped-def]
            note(path)
            if base.startswith(os.path.join(os.path.abspath(path), "")):
                names.update(changes_there)  # it may look into any of them
            return real(path, *args, **kwargs)

        return call

    class Entry:
        """An `os.DirEntry`: some systems answer `is_dir` only with a `stat`."""

        def __init__(self, entry: os.DirEntry) -> None:
            self._entry, self.name, self.path = entry, entry.name, entry.path

        def __fspath__(self) -> str:
            return self.path

        def __getattr__(self, asked: str) -> object:
            note(self.path)
            return getattr(self._entry, asked)

    real_scandir = os.scandir

    @contextmanager
    def scandir(path: str | os.PathLike[str] = ".") -> Iterator[Iterator[Entry]]:
        note(path)
        with real_scandir(path) as entries:
            yield (Entry(entry) for entry in entries)

    with pytest.MonkeyPatch.context() as patch:
        # Path's own methods too: Python 3.10 bound the os functions at import.
        for owner, attributes in ((builtins, ["open"]), (io, ["open"]),
                                  (os, ["open", "stat", "lstat", "listdir"]),
                                  (Path, ["open", "stat", "lstat", "iterdir"])):
            for name in attributes:
                patch.setattr(owner, name, watching(getattr(owner, name)))
        patch.setattr(os, "scandir", scandir)
        for name in ("glob", "rglob"):  # bound to os.scandir at import on some versions
            patch.setattr(Path, name, globbing(getattr(Path, name)))
        yield names


def _run(root: Path, argv: list[str]) -> tuple[int, str]:
    result = CliRunner().invoke(main, ["--workspace", str(root), *argv])
    assert result.exception is None or isinstance(result.exception, SystemExit), argv
    return result.exit_code, result.output


def _logs(root: Path) -> dict[str, bytes]:
    return {path.parent.name: path.read_bytes()
            for path in _layout.changes_dir(root).glob("*/events.jsonl")}


def _files(root: Path) -> dict[str, tuple[bytes, int]]:
    return {path.relative_to(root).as_posix(): (path.read_bytes(), path.stat().st_mtime_ns)
            for path in (root / ".harness").rglob("*") if path.is_file()}


def _break_log(root: Path, change: str) -> None:
    with _layout.change_log(root, change).open("ab") as log:
        log.write(bytes([255, 10]))


def _entries(folder: Path) -> list[os.DirEntry]:
    with os.scandir(folder) as entries:
        return list(entries)


def test_the_watcher_sees_every_kind_of_access(root: Path) -> None:
    log = _layout.change_log(root, "old-0")
    # Looked up while watching, as a command does: some versions of Python bind the os
    # functions their own methods call at import.
    for access in (lambda: log.read_bytes(), lambda: log.stat(), lambda: log.exists(),
                   lambda: list(log.parent.glob("*")), lambda: os.stat(log),
                   lambda: open(log, "rb").close(), lambda: list(log.parent.iterdir()),
                   lambda: _entries(log.parent), lambda: os.path.getsize(log)):
        with _touched(root) as names:
            access()
        assert names == {"old-0"}
    with _touched(root) as names:
        list(_layout.changes_dir(root).glob("*/events.jsonl"))
    assert set(OLD) <= names
    with _touched(root) as names:
        listed = _entries(_layout.changes_dir(root))
    assert names <= {""}
    for ask in ("is_dir", "stat"):
        with _touched(root) as names:
            entries = _entries(_layout.changes_dir(root))
            [entry] = [entry for entry in entries if entry.name == "old-0"]
            getattr(entry, ask)()
        assert names - {""} == {"old-0"}
    assert set(OLD) <= {entry.name for entry in listed}


def test_the_watcher_sees_a_command_about_the_history(root: Path) -> None:
    with _touched(root) as names:
        assert _run(root, ["status", "--all"])[0] == 0
    assert set(OLD) <= names


@pytest.mark.parametrize("named", [None, "old-0", "unknown", "no/id"])
@pytest.mark.parametrize("argv", [*CURRENT, RESUME], ids=" ".join)
def test_a_command_about_the_current_work_touches_no_finished_change(
        root: Path, argv: list[str], named: str | None,
        monkeypatch: pytest.MonkeyPatch) -> None:
    """Nor when the environment still names one that has finished since."""
    if named is not None:
        monkeypatch.setenv("KEEPSAIL_CHANGE_ID", named)
    before = _logs(root)
    with _touched(root) as names:
        _run(root, argv)
    assert "first" in names  # it did look at the unfinished ones
    assert not names & set(OLD)
    assert _logs(root) == before


@pytest.mark.parametrize("argv", [*CURRENT, RESUME], ids=" ".join)
@pytest.mark.parametrize("break_list", BROKEN)
def test_a_broken_list_changes_no_answer_and_is_completed(
        root: Path, argv: list[str], break_list: Callable[[Path], None]) -> None:
    expected, logs = _run(root, argv), _logs(root)
    break_list(root)
    assert _run(root, argv) == expected
    assert _listed(root) == list(OLD)
    with _touched(root) as names:
        assert _run(root, argv) == expected
    assert not names & set(OLD)
    assert _logs(root) == logs


@pytest.mark.parametrize("argv", [*CURRENT, RESUME], ids=" ".join)
def test_a_list_that_cannot_be_written_changes_no_answer(
        root: Path, argv: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    from keepsail.store import _index

    def refuse(*_: object) -> None:
        raise PermissionError("read-only")

    expected = _run(root, argv)
    _missing(root)
    monkeypatch.setattr(_index, "replace_bytes", refuse)
    assert _run(root, argv) == _run(root, argv) == expected
    assert not _layout.finished_changes(root).exists()


@pytest.mark.parametrize("argv", [*CURRENT, RESUME], ids=" ".join)
def test_a_lock_that_cannot_be_opened_changes_no_answer(root: Path, argv: list[str]) -> None:
    """As where nothing may be written: the caches are read, and left as they are."""
    expected = _run(root, argv)
    _missing(root)
    _layout.change_summary(root, "second").unlink()
    _layout.state_lock(root).unlink()
    _layout.state_lock(root).mkdir()
    before = _files(root)
    assert _run(root, argv) == expected
    assert _files(root) == before


@pytest.mark.parametrize("argv", [["on-merge"], ["change", "list", "--active"], ["status"]],
                         ids=" ".join)
def test_a_lock_that_cannot_be_opened_does_not_matter_without_any_change(
        tmp_path: Path, argv: list[str]) -> None:
    (tmp_path / ".harness").mkdir()
    expected = _run(tmp_path, argv)
    _layout.state_lock(tmp_path).unlink(missing_ok=True)
    _layout.state_lock(tmp_path).mkdir()
    assert _run(tmp_path, argv) == expected


def test_the_answers_are_right(root: Path) -> None:
    assert _run(root, ["status"])[1].startswith("first: PLAN_APPROVED\n")
    listed = _run(root, ["change", "list", "--active"])[1].splitlines()
    assert [line.split("\t")[:2] for line in listed] == [
        ["first", "PLAN_APPROVED"], ["second", "INTENT_DECLARED"]]
    only = _run(root, ["change", "list", "--state", "INTENT_DECLARED"])[1].splitlines()
    assert [line.split("\t")[0] for line in only] == ["second"]
    everything = _run(root, ["change", "list"])[1].splitlines()
    assert [line.split("\t")[0] for line in everything] == ["first", *OLD, "second"]


def test_a_lost_summary_of_an_unfinished_change_is_stored_again(root: Path) -> None:
    """Else the edit hook, which writes nothing, folds that log on every edit."""
    _layout.change_summary(root, "second").unlink()
    _run(root, RESUME)
    assert _layout.change_summary(root, "second").is_file()


# --- A Change that is removed or started again while a command runs -------------------------

def _just_before_the_caches_are_locked(
        monkeypatch: pytest.MonkeyPatch, happens: Callable[[], object]) -> None:
    from keepsail.store import _index

    lock, waiting = _index.exclusive_file_lock, [happens]

    def late(path: Path) -> object:
        while waiting:
            waiting.pop()()
        return lock(path)

    monkeypatch.setattr(_index, "exclusive_file_lock", late)


def _just_after_the_caches_are_written(
        monkeypatch: pytest.MonkeyPatch, happens: Callable[[], object]) -> None:
    load = changes.load_unfinished

    def then(root: Path, **named: str | None) -> object:
        loaded = load(root, **named)
        happens()
        return loaded

    monkeypatch.setattr(changes, "load_unfinished", then)


MOMENTS = [_just_before_the_caches_are_locked, _just_after_the_caches_are_written]


@pytest.mark.parametrize("moment", MOMENTS)
@pytest.mark.parametrize("gone", ["second", "old-1"])
@pytest.mark.parametrize("argv", [*CURRENT, RESUME], ids=" ".join)
def test_a_change_removed_meanwhile_is_not_brought_back(
        root: Path, argv: list[str], gone: str, moment: Callable[..., None],
        monkeypatch: pytest.MonkeyPatch) -> None:
    """A summary without a log would make the gate block."""
    _missing(root)
    _layout.change_summary(root, gone).unlink()
    folder, removed = _layout.change_dir(root, gone), []

    def remove() -> None:
        shutil.rmtree(folder)
        removed.append(gone)

    moment(monkeypatch, remove)
    _run(root, argv)
    assert removed == [gone]
    assert not folder.exists()
    state = governing.governing_change(root)
    assert state is not None and state.change_id == "first"


def test_a_change_removed_while_its_summary_is_made_is_not_brought_back(
        root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from keepsail.store import _index

    folder, fold = _layout.change_dir(root, "second"), _index.fold

    def slow(log: ChangeLog) -> dict[str, object]:
        if log.change_id == "second":
            shutil.rmtree(folder)
        return fold(log)

    _layout.change_summary(root, "second").unlink()
    monkeypatch.setattr(_index, "fold", slow)
    changes.read_and_note(root, "second")
    assert not folder.exists()


@pytest.mark.parametrize("change", ["second", "old-1"])
@pytest.mark.parametrize("argv", [*CURRENT, RESUME], ids=" ".join)
def test_a_change_started_again_before_the_caches_are_locked_is_the_new_one(
        root: Path, argv: list[str], change: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Also when the new log is exactly as long as the old one."""
    log, at = _layout.change_log(root, change), "2026-07-01T00:00:00Z"
    size = log.stat().st_size

    def start_again() -> None:
        shutil.rmtree(log.parent)
        seed(root, change, "INTENT_DECLARED", at=at)
        assert change != "second" or log.stat().st_size == size

    _missing(root)
    _layout.change_summary(root, change).unlink()
    _just_before_the_caches_are_locked(monkeypatch, start_again)
    _run(root, argv)
    assert _listed(root) == [name for name in OLD if name != change]
    stored = json.loads(_layout.change_summary(root, change).read_text(encoding="utf-8"))
    assert stored["state"]["last_event_at"] == at


@pytest.mark.parametrize("named", ["second", "old-1", "unknown", "no/id"])
def test_a_named_change_does_not_keep_the_list_from_being_completed(
        root: Path, named: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Only while it is unfinished is it the only one looked at."""
    _missing(root)
    monkeypatch.setenv("KEEPSAIL_CHANGE_ID", named)
    assert _run(root, RESUME)[0] == 0
    if named == "second":
        assert not _layout.finished_changes(root).exists()
    else:
        assert _listed(root) == list(OLD)


# --- Logs that broke after their Change was finished ---------------------------------------

@pytest.mark.parametrize("argv", CURRENT, ids=" ".join)
def test_a_finished_change_on_the_list_is_not_checked(root: Path, argv: list[str]) -> None:
    """The change the owner accepted on 2026-12-29; `state verify` checks the logs."""
    expected = _run(root, argv)
    _break_log(root, "old-1")
    assert _run(root, argv) == expected
    result = CliRunner().invoke(main, ["--workspace", str(root), "state", "verify"])
    assert result.exit_code != 0


@pytest.mark.parametrize("lose", [
    lambda log: log.unlink(),
    lambda log: log.write_bytes(
        log.read_bytes() + event_line("other", "intent_declared").encode())],
    ids=["gone", "shared"])
@pytest.mark.parametrize("argv", [*CURRENT, RESUME], ids=" ".join)
def test_a_listed_change_stays_listed_whatever_becomes_of_its_log(
        root: Path, argv: list[str], lose: Callable[[Path], object]) -> None:
    """Only a command about past Changes looks at it again, and then the gate does too."""
    lose(_layout.change_log(root, "old-1"))
    _run(root, argv)
    assert _listed(root) == list(OLD)
    state = governing.governing_change(root)
    assert state is not None and state.change_id == "first"
    _run(root, ["status", "--all"])
    assert _listed(root) == ["old-0", "old-2"]
    with pytest.raises(governing.NotEstablished, match="old-1"):
        governing.governing_change(root)


def test_an_unlisted_change_that_cannot_be_read_is_reported(root: Path) -> None:
    """It may be unfinished: it is never taken for finished, whatever its log was."""
    _break_log(root, "old-1")
    _missing(root)
    code, said = _run(root, ["--json", "on-merge"])
    [row] = json.loads(said)["data"]["changes"]
    assert (code, row["change_id"], row["result"]) == (1, "old-1", "refused")
    assert _listed(root) == ["old-0", "old-2"]
    assert _run(root, ["status"])[0] == 2
    result = CliRunner().invoke(main, ["--workspace", str(root), "change", "list", "--active"])
    assert result.exit_code != 0


# --- The edit gate -------------------------------------------------------------------------

@pytest.mark.parametrize("break_list", BROKEN)
def test_the_gate_writes_nothing(root: Path, break_list: Callable[[Path], None]) -> None:
    break_list(root)
    _layout.change_summary(root, "second").unlink()
    before = _files(root)
    state = governing.governing_change(root)
    assert state is not None and state.change_id == "first"
    assert _files(root) == before


@pytest.mark.parametrize("completed", [True, False])
def test_the_gate_skips_a_finished_change_that_broke_after_it_was_listed(
        root: Path, completed: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    """Which commands complete the list is what changed; how the gate decides is not."""
    from keepsail.daemon.hook_entry import _decide

    _missing(root)
    if completed:
        _run(root, RESUME)
    _break_log(root, "old-1")
    monkeypatch.chdir(root)
    decision = _decide("Edit", str(root / "product.txt")).decision
    assert decision == ("allow" if completed else "block")
