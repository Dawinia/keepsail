"""Strict decoding of the Change records' caches (`keepsail.store._summary`)."""
from __future__ import annotations

import json
from dataclasses import fields
from pathlib import Path

import pytest

from keepsail.core.state import TERMINAL_STATES, ChangeState
from keepsail.store import _layout, _summary, changes
from tests.change_logs import EVENTS_TO, seed, value


def test_every_field_of_a_state_has_a_check() -> None:
    """A field added to ChangeState without one here would make every summary unusable."""
    assert set(_summary.STATE_FIELDS) == {f.name for f in fields(ChangeState)}
    assert set(_summary.SUMMARY_FIELDS) <= set(_summary.STATE_FIELDS)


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
