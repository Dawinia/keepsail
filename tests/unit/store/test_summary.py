"""Strict decoding of the Change records' caches (`keepsail.store._summary`)."""
from __future__ import annotations

import json
from dataclasses import fields
from pathlib import Path
from typing import Literal, get_args, get_origin, get_type_hints

import pytest

from keepsail.core.state import TERMINAL_STATES, ChangeState
from keepsail.store import _layout, _summary, changes
from tests.change_logs import EVENTS_TO, seed, value


def test_every_field_of_a_state_has_a_check() -> None:
    """A field added to ChangeState without one here would make every summary unusable."""
    assert set(_summary.STATE_FIELDS) == {f.name for f in fields(ChangeState)}
    assert set(_summary.SUMMARY_FIELDS) <= set(_summary.STATE_FIELDS)


def test_a_field_with_listed_values_accepts_only_those() -> None:
    listed = {name: get_args(kind) for name, kind in get_type_hints(ChangeState).items()
              if get_origin(kind) is Literal}
    assert listed
    for name, values in listed.items():
        check = _summary.STATE_FIELDS[name]
        assert all(check(v) for v in values) and not check("WAT")


@pytest.mark.parametrize("state", EVENTS_TO)
def test_a_written_summary_is_read_back_as_the_fold(tmp_path: Path, state: str) -> None:
    from keepsail.core.reducer import derive_state

    seed(tmp_path, "c1", state, plan_artifacts=["docs/plans/c.md"])
    changes.refresh(tmp_path)
    stored = _summary.read_summary(tmp_path, "c1")
    assert stored is not None
    found = _summary.decode_state("c1", stored["state"])
    folded = derive_state(value(tmp_path, "c1"))["c1"]
    assert found is not None
    if state in TERMINAL_STATES:  # only the slim fields are kept
        assert all(getattr(found, name) == getattr(folded, name)
                   for name in _summary.SUMMARY_FIELDS)
    else:
        assert found == folded


@pytest.mark.parametrize("name", _summary.STATE_FIELDS)
def test_a_value_of_the_wrong_type_is_refused(tmp_path: Path, name: str) -> None:
    seed(tmp_path, "c1", "IMPLEMENTATION_IN_PROGRESS")
    changes.refresh(tmp_path)
    record = json.loads(_layout.change_summary(tmp_path, "c1").read_text())["state"]
    assert _summary.decode_state("c1", record) is not None
    assert _summary.decode_state("c1", {**record, name: 1.5}) is None
    assert _summary.decode_state("c1", {k: v for k, v in record.items() if k != name}) is None


@pytest.mark.parametrize("field, bad", [
    ("report", {}), ("report", None), ("checks", []), ("checks", {"tree": {"event_id": 1}}),
    ("log_size", "12"), ("version", None)])
def test_a_summary_with_another_malformed_part_is_refused(
        tmp_path: Path, field: str, bad: object) -> None:
    seed(tmp_path, "c1", "IMPLEMENTATION_IN_PROGRESS")
    changes.refresh(tmp_path)
    path = _layout.change_summary(tmp_path, "c1")
    data = json.loads(path.read_text())
    path.write_text(json.dumps({**data, field: bad}))
    assert _summary.read_summary(tmp_path, "c1") is None
    changes.refresh(tmp_path, "c1")  # and replaced by the next refresh
    assert json.loads(path.read_text()) == data


_EVENT = {"id": "e", "type": "gate_bypassed", "ts": "t", "actor": ["human", "x"], "payload": {}}


@pytest.mark.parametrize("part, bad", [
    ("events", [{}]), ("events", [{**_EVENT, "actor": ["human"]}]),
    ("events", [{**_EVENT, "payload": None}]), ("events", [{**_EVENT, "more": "x"}]),
    ("other_ts", [1]), ("other_ts", [["c2"]]),
    ("acceptance", {}), ("acceptance", {"event_id": "e", "actor": "x", "ts": "t",
                                        "payload": {}})])
def test_malformed_report_facts_are_refused(tmp_path: Path, part: str, bad: object) -> None:
    seed(tmp_path, "c1", "IMPLEMENTATION_IN_PROGRESS")
    changes.refresh(tmp_path)
    path = _layout.change_summary(tmp_path, "c1")
    data = json.loads(path.read_text())
    path.write_text(json.dumps({**data, "report": {**data["report"], "events": [_EVENT]}}))
    assert _summary.read_summary(tmp_path, "c1") is not None
    path.write_text(json.dumps({**data, "report": {**data["report"], part: bad}}))
    assert _summary.read_summary(tmp_path, "c1") is None


@pytest.mark.parametrize("conclusions", [{}, {"records": None}, {"records": [{}]}])
def test_conclusions_status_could_not_show_are_folded_again(
        tmp_path: Path, conclusions: dict) -> None:
    seed(tmp_path, "c1", "IMPLEMENTATION_IN_PROGRESS")
    changes.refresh(tmp_path)
    path = _layout.change_summary(tmp_path, "c1")
    data = json.loads(path.read_text())
    path.write_text(json.dumps({**data, "checks": {
        "tree": {"event_id": "e", "check_conclusions": conclusions}}}))
    assert changes.load_summaries(tmp_path)["c1"] == data
    assert json.loads(path.read_text()) == data
