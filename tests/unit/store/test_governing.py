"""Which unfinished Change governs, and in what state (`keepsail.store.governing`, #179).

There are three answers, and "it cannot be established" never looks like one of the
others. The answer follows the logs whatever happened to the caches, holds at one
instant however other processes interleave, writes nothing, and opens no file of a
Change known to be finished.
"""
from __future__ import annotations

import builtins
import json
import os
import re
from collections.abc import Callable
from pathlib import Path

import pytest

from keepsail.core.reducer import derive_state
from keepsail.store import _layout, changes, governing, history
from keepsail.store._summary import sealed
from keepsail.store.governing import NotEstablished, governing_change
from tests.change_logs import EVENTS_TO, append_raw, event_line, seed, value
from tests.unit.store.test_index import _track_opens

_OPEN = [state for state in EVENTS_TO if state not in ("ARCHIVED", "ABANDONED")]


@pytest.fixture(autouse=True)
def _nothing_named(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KEEPSAIL_CHANGE_ID", raising=False)


def _id(root: Path, **kwargs: str) -> str | None:
    state = governing_change(root, **kwargs)
    return None if state is None else state.change_id


def _summary(root: Path, change_id: str = "c1") -> dict:
    return json.loads(_layout.change_summary(root, change_id).read_text(encoding="utf-8"))


def _write_summary(root: Path, data: object, change_id: str = "c1") -> None:
    """DATA as keepsail would store it: only its form can give it away, not its checksum."""
    if isinstance(data, dict):
        data = sealed(data)
    _layout.change_summary(root, change_id).write_text(json.dumps(data), encoding="utf-8")


def _deny(monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
    """Opening PATH fails, as for a file another program holds or protects."""
    real_open, real_read = builtins.open, Path.read_bytes

    def opened(file, *args, **kwargs):  # type: ignore[no-untyped-def]
        if isinstance(file, (str, Path)) and Path(file) == path:
            raise PermissionError("access denied")
        return real_open(file, *args, **kwargs)

    def read_bytes(self: Path) -> bytes:
        if self == path:
            raise PermissionError("access denied")
        return real_read(self)

    monkeypatch.setattr(builtins, "open", opened)
    monkeypatch.setattr(Path, "read_bytes", read_bytes)


# --- None: no unfinished Change ----------------------------------------------------------

def test_no_changes(tmp_path: Path) -> None:
    (tmp_path / ".harness").mkdir()
    assert governing_change(tmp_path) is None


@pytest.mark.parametrize("cached", [True, False])
def test_only_finished_changes(tmp_path: Path, cached: bool) -> None:
    seed(tmp_path, "a", "ARCHIVED")
    seed(tmp_path, "b", "ABANDONED")
    if cached:
        history.load_summaries(tmp_path)
    assert governing_change(tmp_path) is None


@pytest.mark.parametrize("cached", [True, False])
@pytest.mark.parametrize("content", [
    None, "", '{"type": "intent_decl', event_line("c1", "intent_declared").rstrip("\n")],
    ids=["no log", "empty", "cut off", "cut off before its newline"])
def test_a_directory_without_a_complete_event_is_not_a_change(
        tmp_path: Path, content: str | None, cached: bool) -> None:
    """A refused command, or a first write that was interrupted."""
    _layout.change_dir(tmp_path, "c1").mkdir(parents=True)
    if content is not None:
        append_raw(tmp_path, "c1", content)
    if cached:
        history.load_summaries(tmp_path)
    assert governing_change(tmp_path) is None
    assert history.load_change_index(tmp_path) == {}
    seed(tmp_path, "c2", "PLAN_REJECTED")
    assert _id(tmp_path) == "c2"


# --- A Change and its state: what its log folds to ---------------------------------------

@pytest.mark.parametrize("cached", [True, False])
@pytest.mark.parametrize("state", _OPEN)
def test_every_unfinished_state(tmp_path: Path, state: str, cached: bool) -> None:
    seed(tmp_path, "c1", state, plan_artifacts=["docs/plans/c.md"])
    if cached:
        history.load_summaries(tmp_path)
    found = governing_change(tmp_path)
    assert found is not None and found.current_state == state
    assert found == derive_state(value(tmp_path, "c1"))["c1"]


def _edit_state(change: Callable[[dict], object]) -> Callable[[Path], None]:
    def apply(root: Path) -> None:
        summary = _summary(root)
        change(summary["state"])
        _write_summary(root, summary)

    return apply


def _edit(change: Callable[[dict], object]) -> Callable[[Path], None]:
    def apply(root: Path) -> None:
        summary = _summary(root)
        change(summary)
        _write_summary(root, summary)

    return apply


# Every fault claims a state other than the log's, so using the summary would show.
def _conclusions(**fields: object) -> dict:
    """The `checks` of a summary with one local check record, FIELDS replaced in it."""
    record = {"version": "check-conclusion/v1", "source": "baseline", "id": "x",
              "origin": "local", "definition_digest": "d", "ci": None, "status": "pass",
              "exit_code": 0, "reused_from": None, "checked_commit": "c",
              "evidence": {"digest": "d", "result": {
                  "id": "x", "status": "pass", "exit_code": 0, "duration_ms": 1,
                  "must_pass": True, "output_digest": None}}, **fields}
    return {"tree": {"event_id": "e", "check_conclusions": {
        "version": "check-conclusions/v1", "checked_commit": "c", "product_tree": "t",
        "trusted_base": "b", "required_checks_digest": "r", "builtin_checks_version": "v",
        "builtin_checks_digest": "g", "records": [record]}}}


_CLAIM = {"current_state": "IMPLEMENTATION_IN_PROGRESS"}
SUMMARY_FAULTS: dict[str, Callable[[Path], object]] = {
    "missing": lambda root: _layout.change_summary(root, "c1").unlink(),
    "truncated": lambda root: _layout.change_summary(root, "c1").write_text('{"version": "ch',
                                                                            encoding="utf-8"),
    "not utf-8": lambda root: _layout.change_summary(root, "c1").write_bytes(b"\xff\xfe{}"),
    "not a mapping": lambda root: _write_summary(root, ["c1"]),
    "deeply nested": lambda root: _layout.change_summary(root, "c1").write_text("[" * 100_000,
                                                                                encoding="utf-8"),
    "a directory": lambda root: (_layout.change_summary(root, "c1").unlink(),
                                 _layout.change_summary(root, "c1").mkdir()),
    "another version": _edit(lambda s: (s["state"].update(_CLAIM),
                                        s.update(version="change-summary/v0"))),
    "behind the log": _edit(lambda s: (s["state"].update(_CLAIM),
                                       s.update(log_size=s["log_size"] - 1))),
    "log_size a bool": _edit(lambda s: (s["state"].update(_CLAIM), s.update(log_size=True))),
    "extra field": _edit_state(lambda s: s.update(_CLAIM, unknown_field=1)),
    "extra outer field": _edit(lambda s: (s["state"].update(_CLAIM), s.update(more=1))),
    "missing field": _edit_state(lambda s: (s.update(_CLAIM), s.pop("scope"))),
    "wrong type": _edit_state(lambda s: s.update(_CLAIM, plan_artifacts="src/x.py")),
    "wrong item type": _edit_state(lambda s: s.update(_CLAIM, plan_artifacts=[1])),
    "unknown state": _edit_state(lambda s: s.update(current_state="WAT")),
    "unknown framework": _edit_state(lambda s: s.update(_CLAIM, framework="WAT")),
    "another Change's": _edit_state(lambda s: s.update(_CLAIM, change_id="c2")),
    "no state": _edit(lambda s: s.update(state=None)),
    "malformed evidence": _edit(lambda s: (s["state"].update(_CLAIM), s.update(
        checks=_conclusions(evidence={"digest": "d", "result": None})))),
    "malformed conclusions": _edit(lambda s: (s["state"].update(_CLAIM), s.update(checks={
        "tree": {"event_id": "e", "check_conclusions": {"records": None}}}))),
    "malformed report": _edit(lambda s: (s["state"].update(_CLAIM), s["report"].update(events=[
        {"id": "e", "type": "gate_bypassed", "ts": "t", "actor": ["WAT", "x"],
         "payload": {}}]))),
}
LIST_FAULTS: dict[str, Callable[[Path], object]] = {
    "intact": lambda root: None,
    "missing": lambda root: _layout.finished_changes(root).unlink(),
    "truncated": lambda root: _layout.finished_changes(root).write_text('{"version": "fin',
                                                                        encoding="utf-8"),
    "another version": lambda root: _layout.finished_changes(root).write_text(
        '{"version": "v0", "changes": ["c1"]}', encoding="utf-8"),
    "wrong item type": lambda root: _layout.finished_changes(root).write_text(
        '{"version": "finished-changes/v1", "changes": ["c1", 1]}', encoding="utf-8"),
}


@pytest.mark.parametrize("listed", LIST_FAULTS)
@pytest.mark.parametrize("fault", SUMMARY_FAULTS)
def test_unusable_caches_change_nothing(tmp_path: Path, fault: str, listed: str) -> None:
    seed(tmp_path, "c1", "PLAN_REJECTED", plan_artifacts=["docs/plans/c.md"])
    seed(tmp_path, "done", "ARCHIVED", at="2026-07-03T00:00:00Z")
    history.load_summaries(tmp_path)
    SUMMARY_FAULTS[fault](tmp_path)
    LIST_FAULTS[listed](tmp_path)
    found = governing_change(tmp_path)
    assert found is not None and (found.change_id, found.current_state) == ("c1", "PLAN_REJECTED")
    assert found.plan_artifacts == ["docs/plans/c.md"]


def test_a_malformed_claim_to_be_finished_does_not_reach_the_list(tmp_path: Path) -> None:
    """The list outlives the summary it was completed from."""
    from keepsail.store._summary import SUMMARY_FIELDS

    seed(tmp_path, "c1", "PLAN_REJECTED")
    history.load_summaries(tmp_path)
    summary = _summary(tmp_path)
    slim = {name: summary["state"][name] for name in SUMMARY_FIELDS}
    _write_summary(tmp_path, {**summary, "state": {
        **slim, "current_state": "ABANDONED", "framework": "WAT"}})
    history.load_summaries(tmp_path)
    assert _id(tmp_path) == "c1"


# --- Interrupted between two steps of one keepsail command --------------------------------

def test_an_event_whose_refresh_never_ran(tmp_path: Path) -> None:
    seed(tmp_path, "c1", "IMPLEMENTATION_IN_PROGRESS")
    history.load_summaries(tmp_path)
    append_raw(tmp_path, "c1", event_line("c1", "implementation_complete"))
    found = governing_change(tmp_path)
    assert found is not None and found.current_state == "AWAITING_CODE_REVIEW"


def test_a_first_write_cut_off_after_any_byte(tmp_path: Path) -> None:
    """It is a Change from the moment its first event is whole, not a byte before."""
    written = event_line("c1", "intent_declared").encode("utf-8")
    log = _layout.change_log(tmp_path, "c1")
    log.parent.mkdir(parents=True)
    for size in range(len(written)):
        log.write_bytes(written[:size])
        assert governing_change(tmp_path) is None, size
    log.write_bytes(written)
    assert _id(tmp_path) == "c1"


def test_a_last_event_that_stopped_half_way(tmp_path: Path) -> None:
    seed(tmp_path, "c1", "IMPLEMENTATION_IN_PROGRESS")
    history.load_summaries(tmp_path)
    append_raw(tmp_path, "c1", event_line("c1", "implementation_complete")[:40])
    found = governing_change(tmp_path)
    assert found is not None and found.current_state == "IMPLEMENTATION_IN_PROGRESS"


@pytest.mark.parametrize("summary_written", [True, False])
def test_a_finishing_event_not_yet_in_the_list(tmp_path: Path, summary_written: bool) -> None:
    seed(tmp_path, "c1", "IMPLEMENTATION_IN_PROGRESS")
    history.load_summaries(tmp_path)
    before = _layout.finished_changes(tmp_path).read_bytes()
    append_raw(tmp_path, "c1", event_line("c1", "intent_abandoned"))
    if summary_written:
        changes.read_and_note(tmp_path, "c1")
        _layout.finished_changes(tmp_path).write_bytes(before)
    assert governing_change(tmp_path) is None


# --- It cannot be established ------------------------------------------------------------

@pytest.mark.parametrize("listed", ["intact", "missing", "truncated"])
@pytest.mark.parametrize("summary", [None, "missing", "truncated"])
def test_an_unreadable_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                           summary: str | None, listed: str) -> None:
    """A current summary does not stand in for a log that cannot be read."""
    log = seed(tmp_path, "c1", "IMPLEMENTATION_IN_PROGRESS")
    history.load_summaries(tmp_path)
    if summary is not None:
        SUMMARY_FAULTS[summary](tmp_path)
    LIST_FAULTS[listed](tmp_path)
    _deny(monkeypatch, log)
    with pytest.raises(NotEstablished) as caught:
        governing_change(tmp_path)
    assert caught.value.change_id == "c1"
    assert ".harness/changes/c1/events.jsonl" in caught.value.message
    assert "access denied" in caught.value.message
    assert "readable again" in caught.value.hint


def test_a_log_that_is_gone_while_its_summary_is_not(tmp_path: Path) -> None:
    log = seed(tmp_path, "c1", "IMPLEMENTATION_IN_PROGRESS")
    history.load_summaries(tmp_path)
    log.unlink()
    with pytest.raises(NotEstablished, match=r"has a summary but its log .* is gone"):
        governing_change(tmp_path)


def test_a_log_that_is_not_a_file(tmp_path: Path) -> None:
    _layout.change_log(tmp_path, "c1").mkdir(parents=True)
    with pytest.raises(NotEstablished) as caught:
        governing_change(tmp_path)
    assert caught.value.change_id == "c1"


@pytest.mark.parametrize("text", ["garbage\n", event_line("c2", "intent_declared")],
                         ids=["garbage", "another Change's event"])
def test_complete_lines_that_give_no_state(tmp_path: Path, text: str) -> None:
    append_raw(tmp_path, "c1", text)
    with pytest.raises(NotEstablished, match="holds complete lines but no event"):
        governing_change(tmp_path)


@pytest.mark.parametrize("cached", [True, False])
def test_a_log_two_changes_share(tmp_path: Path, cached: bool) -> None:
    """`foo` is finished and `Foo` is not; a file system that ignores case gave both one
    directory. The finished one must not hide the other."""
    append_raw(tmp_path, "foo", event_line("Foo", "intent_declared")
               + event_line("foo", "intent_declared") + event_line("foo", "intent_abandoned"))
    if cached:
        history.load_summaries(tmp_path)
        changes.read_and_note(tmp_path, "foo")
    with pytest.raises(NotEstablished, match="also holds events of 'Foo'"):
        governing_change(tmp_path)


def test_a_summary_an_older_release_wrote_for_a_shared_log(tmp_path: Path) -> None:
    """It recorded the state of the Change the directory is named after."""
    from keepsail.store._index import state_record

    append_raw(tmp_path, "foo", event_line("Foo", "intent_declared")
               + event_line("foo", "intent_declared") + event_line("foo", "intent_abandoned"))
    history.load_summaries(tmp_path)
    old = state_record(derive_state(value(tmp_path, "foo"))["foo"])
    assert old["current_state"] == "ABANDONED"
    _write_summary(tmp_path, {**_summary(tmp_path, "foo"), "state": old}, "foo")
    history.load_summaries(tmp_path)
    changes.read_and_note(tmp_path, "foo")
    with pytest.raises(NotEstablished, match="also holds events of 'Foo'"):
        governing_change(tmp_path)


def test_a_completion_cut_off_before_its_line_ended(tmp_path: Path) -> None:
    from keepsail.core.completion_transaction import encode_completion
    from tests.unit.core.test_completion_transaction import pair

    seed(tmp_path, "c1", "IMPLEMENTATION_IN_PROGRESS")
    append_raw(tmp_path, "c1", encode_completion(pair()).decode("utf-8").rstrip("\n"))
    journal = _layout.completion_journal(tmp_path, "c1")
    journal.parent.mkdir()
    journal.write_text("{}", encoding="utf-8")
    with pytest.raises(NotEstablished) as caught:
        governing_change(tmp_path)
    assert "keepsail change recover-completion c1" in caught.value.hint


@pytest.mark.parametrize("evidence", [
    {"digest": "d", "repository": "o/r", "check_runs": None, "workflow_runs": []},
    {"digest": "d", "repository": "o/r", "check_runs": [], "workflow_runs": None}])
def test_retained_ci_runs_that_are_no_lists_make_a_summary_unusable(evidence: dict) -> None:
    from keepsail.store._summary import usable_conclusions

    job = dict.fromkeys(("name", "run_id", "url", "head_sha", "conclusion", "status",
                         "workflow_run_id"))
    ci = {"workflow": "w", "workflow_blob": None, "jobs": [{**job, "name": "lint"}]}

    def usable(evidence: dict) -> bool:
        return usable_conclusions(_conclusions(
            origin="ci", ci=ci, exit_code=None, evidence=evidence)["tree"]["check_conclusions"])

    assert usable_conclusions(_conclusions()["tree"]["check_conclusions"])
    assert usable({**evidence, "check_runs": [], "workflow_runs": []})
    assert not usable(evidence)


def test_change_records_are_never_probed_with_a_test_that_hides_failures() -> None:
    """`exists`, `is_file`, ... report what cannot be looked at as absent (pathlib's from
    Python 3.14 on; os.path's always): the Change records use `core.paths.path_mode`."""
    store = Path(governing.__file__).parent
    hiding = re.compile(r"(?<!entry)\.(lexists|exists|isfile|isdir|is_file|is_dir|is_symlink)\(")
    found = [f"{name}.py:{number}" for name in (
        "governing", "changes", "runtime_area", "_index", "_summary", "_switch", "_writer")
        for number, line in enumerate(
            (store / f"{name}.py").read_text(encoding="utf-8").splitlines(), 1)
        if hiding.search(line)]
    assert found == []


def _leaves(value: object, path: tuple = ()) -> list[tuple]:
    """The path of every value in a summary whose form is fixed. What a payload, a scope
    or a host's check run holds is kept as it was in the log, whatever it is."""
    if path and path[-1] in {"payload", "scope", "check_runs", "workflow_runs"}:
        return [path]
    if isinstance(value, dict) and value:
        return [leaf for key, item in value.items() for leaf in _leaves(item, (*path, key))]
    if isinstance(value, list) and value:
        return [leaf for i, item in enumerate(value) for leaf in _leaves(item, (*path, i))]
    return [] if isinstance(value, dict) else [path]


def test_every_field_of_a_summary_is_decoded(tmp_path: Path) -> None:
    """Whichever one field is malformed, the summary is not used."""
    from copy import deepcopy

    from keepsail.store._summary import read_summary

    seed(tmp_path, "c1", "PLAN_REJECTED")
    append_raw(tmp_path, "c1", event_line("c1", "gate_bypassed"))
    history.load_summaries(tmp_path)
    job = {"name": "lint", "run_id": 1, "url": "u", "head_sha": "h", "conclusion": "success",
           "status": "completed", "workflow_run_id": 2}
    ci = _conclusions(
        id="y", origin="ci", exit_code=None, reused_from="e0",
        ci={"workflow": "w", "workflow_blob": "b", "jobs": [job]},
        evidence={"digest": "d", "repository": "o/r", "check_runs": [{}], "workflow_runs": [{}]})
    good = {**_summary(tmp_path), "checks": _conclusions()}
    records = good["checks"]["tree"]["check_conclusions"]["records"]
    records += ci["tree"]["check_conclusions"]["records"]
    good["report"]["acceptance"] = {"event_id": "e", "ts": "t", "payload": {},
                                    "actor": {"type": "human", "identifier": "x"}}
    assert good["report"]["events"], "a reported event is covered too"
    _write_summary(tmp_path, good)
    assert read_summary(tmp_path, "c1") == sealed(good)

    accepted = []
    for path in _leaves({name: part for name, part in good.items() if name != "checksum"}):
        bad = deepcopy(good)
        target = bad
        for step in path[:-1]:
            target = target[step]
        target[path[-1]] = [{"not": "this"}, 1.5]
        _write_summary(tmp_path, bad)
        if read_summary(tmp_path, "c1") is not None:
            accepted.append(path)
    assert accepted == []


def _cannot_stat(monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
    real = os.stat

    def denied(target: object, *args: object, **kwargs: object) -> object:
        if str(target) == str(path):
            raise PermissionError("access denied")
        return real(target, *args, **kwargs)  # type: ignore[call-overload]

    monkeypatch.setattr(os, "stat", denied)


def test_a_former_log_that_cannot_be_looked_at_is_not_absent(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The switch is decided once, for good: deciding it on a failed look would drop
    the former log's unfinished Change from every later answer."""
    legacy = _layout.legacy_log(tmp_path)
    legacy.parent.mkdir(exist_ok=True)
    legacy.write_text(event_line("old", "intent_declared"), encoding="utf-8")
    with monkeypatch.context() as patched:
        _cannot_stat(patched, legacy)
        with pytest.raises(changes.LogSwitchError, match="access denied"):
            changes.ensure_switched(tmp_path)
    assert not changes.switch_recorded(tmp_path)
    with pytest.raises(NotEstablished):
        governing_change(tmp_path)


def test_a_summary_that_cannot_be_looked_at_is_not_absent(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seed(tmp_path, "c1", "PLAN_REJECTED")
    history.load_summaries(tmp_path)
    _layout.change_log(tmp_path, "c1").unlink()
    _cannot_stat(monkeypatch, _layout.change_summary(tmp_path, "c1"))
    with pytest.raises(NotEstablished, match="access denied"):
        governing_change(tmp_path)


def test_a_log_that_does_not_fold(tmp_path: Path) -> None:
    """The reducer refuses this event outside its completion transaction."""
    seed(tmp_path, "c1", "AWAITING_CODE_REVIEW")
    append_raw(tmp_path, "c1", event_line("c1", "code_review_not_required"))
    with pytest.raises(NotEstablished, match="requires a completion transaction") as caught:
        governing_change(tmp_path)
    assert caught.value.change_id == "c1"


def test_changes_that_cannot_be_listed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seed(tmp_path, "c1", "IMPLEMENTATION_IN_PROGRESS")

    def denied(_path: object) -> None:
        raise PermissionError("access denied")

    monkeypatch.setattr(governing.os, "scandir", denied)
    with pytest.raises(NotEstablished, match="cannot be listed"):
        governing_change(tmp_path)


def test_one_unreadable_change_makes_the_whole_answer_unknown(tmp_path: Path) -> None:
    """It may be the one that governs, also when the readable one was active later."""
    seed(tmp_path, "fine", "IMPLEMENTATION_IN_PROGRESS", at="2026-07-09T00:00:00Z")
    append_raw(tmp_path, "broken", "garbage\n")
    with pytest.raises(NotEstablished) as caught:
        governing_change(tmp_path)
    assert caught.value.change_id == "broken"


def test_a_finished_change_is_not_needed_any_more(tmp_path: Path,
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    """Once in the list, what becomes of its files does not matter."""
    log = seed(tmp_path, "done", "ARCHIVED")
    seed(tmp_path, "c1", "PLAN_REJECTED")
    history.load_summaries(tmp_path)
    _deny(monkeypatch, log)
    assert _id(tmp_path) == "c1"


# --- The former single log ----------------------------------------------------------------

def _former(root: Path, *event_types: str) -> Path:
    path = _layout.legacy_log(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(event_line("old", t) for t in event_types), encoding="utf-8")
    return path


@pytest.mark.parametrize("events", [("intent_declared",), ("intent_declared", "intent_abandoned")])
def test_a_former_log_nobody_decided_about(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                           events: tuple[str, ...]) -> None:
    """Whatever it holds: the query does not read it, so it cannot tell."""
    path = _former(tmp_path, *events)
    seed(tmp_path, "c1", "IMPLEMENTATION_IN_PROGRESS")
    _deny(monkeypatch, path)
    with pytest.raises(NotEstablished) as caught:
        governing_change(tmp_path)
    assert caught.value.change_id is None
    assert "keepsail state switch" in caught.value.hint


def test_a_former_log_that_is_switched_from(tmp_path: Path) -> None:
    _former(tmp_path, "intent_declared", "intent_abandoned")
    changes.ensure_switched(tmp_path)
    assert governing_change(tmp_path) is None
    seed(tmp_path, "c1", "PLAN_REJECTED")
    assert _id(tmp_path) == "c1"


def test_a_former_log_whose_open_changes_were_left_behind(tmp_path: Path) -> None:
    _former(tmp_path, "intent_declared")
    changes.switch_abandoning(tmp_path, confirmed=["old"], confirmation="interactive 'abandon 1'")
    assert governing_change(tmp_path) is None


def test_the_empty_former_log_init_creates(tmp_path: Path) -> None:
    changes.init_runtime_area(tmp_path)
    assert governing_change(tmp_path) is None


# --- Which one ----------------------------------------------------------------------------

def _three(root: Path) -> None:
    seed(root, "early", "READY_TO_MERGE", at="2026-07-01T00:00:00Z")
    seed(root, "late", "IMPLEMENTATION_IN_PROGRESS", at="2026-07-02T00:00:00Z")
    seed(root, "done", "ARCHIVED", at="2026-07-03T00:00:00Z")


@pytest.mark.parametrize("named, expected", [
    (None, "late"), ("early", "early"), ("late", "late"), ("done", "late"), ("nope", "late"),
    ("", "late"), ("../../outside", "late")])
@pytest.mark.parametrize("cached", [True, False])
def test_the_named_one_while_unfinished_else_the_most_recently_active(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, named: str | None, expected: str,
        cached: bool) -> None:
    _three(tmp_path)
    if cached:
        history.load_summaries(tmp_path)
    if named is not None:
        assert _id(tmp_path, designated=named) == expected
        monkeypatch.setenv("KEEPSAIL_CHANGE_ID", named)
    assert _id(tmp_path) == expected


def test_one_named_on_the_command_line_wins(tmp_path: Path,
                                            monkeypatch: pytest.MonkeyPatch) -> None:
    _three(tmp_path)
    monkeypatch.setenv("KEEPSAIL_CHANGE_ID", "late")
    assert _id(tmp_path, designated="early") == "early"


def test_only_the_named_change_is_looked_at(tmp_path: Path) -> None:
    seed(tmp_path, "fine", "IMPLEMENTATION_IN_PROGRESS")
    append_raw(tmp_path, "broken", "garbage\n")
    assert _id(tmp_path, designated="fine") == "fine"
    with pytest.raises(NotEstablished):
        governing_change(tmp_path, designated="broken")


# --- Other processes at work during the query ----------------------------------------------

def _while_reading(monkeypatch: pytest.MonkeyPatch, change_id: str,
                   act: Callable[[], object], *, times: int = 1) -> None:
    """Run ACT right after CHANGE_ID was read, the first TIMES times."""
    real = governing.read_change
    done = {"n": 0}

    def reading(root: Path, name: str):  # type: ignore[no-untyped-def]
        found = real(root, name)
        if name == change_id and done["n"] < times:
            done["n"] += 1
            act()
        return found

    monkeypatch.setattr(governing, "read_change", reading)


def _finish(root: Path, change_id: str) -> None:
    append_raw(root, change_id, event_line(change_id, "intent_abandoned"))


def test_another_change_is_created_and_the_one_read_finishes(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """At every instant one of them is unfinished: the answer is never "none"."""
    seed(tmp_path, "a", "IMPLEMENTATION_IN_PROGRESS")
    _while_reading(monkeypatch, "a", lambda: (
        seed(tmp_path, "b", "PLAN_REJECTED"), _finish(tmp_path, "a")))
    assert _id(tmp_path) == "b"


def test_a_directory_seen_empty_gets_its_first_event(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seed(tmp_path, "c", "IMPLEMENTATION_IN_PROGRESS")
    _layout.change_dir(tmp_path, "b").mkdir()
    _while_reading(monkeypatch, "c", lambda: (
        seed(tmp_path, "b", "PLAN_REJECTED"), _finish(tmp_path, "c")))
    assert _id(tmp_path) == "b"


def test_the_one_read_moves_on(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seed(tmp_path, "a", "IMPLEMENTATION_IN_PROGRESS")
    _while_reading(monkeypatch, "a", lambda: append_raw(
        tmp_path, "a", event_line("a", "implementation_complete")))
    found = governing_change(tmp_path)
    assert found is not None and found.current_state == "AWAITING_CODE_REVIEW"


def test_the_log_grows_between_its_size_and_its_content(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The size compared later is that of the content that was folded."""
    seed(tmp_path, "a", "IMPLEMENTATION_IN_PROGRESS")
    real = governing._log_size
    grown = {"n": 0}

    def size(path: Path) -> int | None:
        found = real(path)
        if not grown["n"]:
            grown["n"] = 1
            append_raw(tmp_path, "a", event_line("a", "implementation_complete"))
        return found

    monkeypatch.setattr(governing, "_log_size", size)
    found = governing_change(tmp_path)
    assert found is not None and found.current_state == "AWAITING_CODE_REVIEW"


def test_the_named_change_appears_during_the_query(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seed(tmp_path, "a", "IMPLEMENTATION_IN_PROGRESS", at="2026-07-09T00:00:00Z")
    _while_reading(monkeypatch, "a", lambda: seed(tmp_path, "wanted", "PLAN_REJECTED"))
    assert _id(tmp_path, designated="wanted") == "wanted"


def test_changes_that_never_stand_still(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Bounded, and the end of the bound is not an answer."""
    seed(tmp_path, "a", "IMPLEMENTATION_IN_PROGRESS")
    _while_reading(monkeypatch, "a", lambda: append_raw(
        tmp_path, "a", event_line("a", "verification_passed")), times=1000)
    with pytest.raises(NotEstablished, match="kept changing"):
        governing_change(tmp_path)


def test_answers_while_the_caches_are_rebuilt(tmp_path: Path) -> None:
    """Every replacement of a cache file meets readers that take no lock."""
    from concurrent.futures import ThreadPoolExecutor

    seed(tmp_path, "c1", "PLAN_REJECTED")
    seed(tmp_path, "done", "ARCHIVED", at="2026-07-03T00:00:00Z")
    history.load_summaries(tmp_path)

    def rebuild() -> None:
        for _ in range(20):
            for cid in ("c1", "done"):
                _layout.change_summary(tmp_path, cid).write_text("{", encoding="utf-8")
            history.load_summaries(tmp_path)

    def ask() -> set[tuple[str, str]]:
        answers = set()
        while not rebuilding.done():
            found = governing_change(tmp_path)
            assert found is not None
            answers.add((found.change_id, found.current_state))
        return answers

    with ThreadPoolExecutor(4) as pool:
        rebuilding = pool.submit(rebuild)
        asked = [pool.submit(ask) for _ in range(3)]
        assert all(a.result() <= {("c1", "PLAN_REJECTED")} for a in asked)
        rebuilding.result()


# --- Cost ----------------------------------------------------------------------------------

def _opened(root: Path, monkeypatch: pytest.MonkeyPatch) -> set[str]:
    opened, stop = _track_opens(root, monkeypatch)
    try:
        assert _id(root) == "c1"
    finally:
        stop()  # type: ignore[operator]
    return opened


def test_the_files_opened_do_not_grow_with_finished_changes(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    opened = []
    for count in (1, 1000):
        root = tmp_path / str(count)
        for n in range(count):
            append_raw(root, f"done-{n}", event_line(f"done-{n}", "intent_declared")
                       + event_line(f"done-{n}", "intent_abandoned"))
        seed(root, "c1", "IMPLEMENTATION_IN_PROGRESS")
        history.load_summaries(root)
        opened.append(_opened(root, monkeypatch))
        _layout.finished_changes(root).unlink()
        assert _id(root) == "c1"
    assert opened[0] == opened[1] == {
        ".harness/changes/.finished.json",
        ".harness/changes/c1/events.jsonl",
        ".harness/changes/c1/summary.json",
    }


def test_the_query_writes_nothing(tmp_path: Path) -> None:
    seed(tmp_path, "c1", "IMPLEMENTATION_IN_PROGRESS")
    seed(tmp_path, "done", "ARCHIVED")

    def files() -> dict[str, tuple[int, int]]:
        return {p.relative_to(tmp_path).as_posix(): (p.stat().st_size, p.stat().st_mtime_ns)
                for p in tmp_path.rglob("*")}

    before = files()
    assert _id(tmp_path) == "c1"
    assert files() == before  # no cache, no lock file
