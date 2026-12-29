"""The edit gate and the commands about the current work read the Changes by one rule.

Every state a Change's files can be in, with its caches complete or not and named or not:
what a command finds is what the gate finds, and completing the caches changes no later
answer of the gate.
"""
from __future__ import annotations

import builtins
import io
import itertools
import json
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest

from keepsail.store import _index, _layout, changes, governing, history
from tests.change_logs import seed

LOG = ["whole", "empty", "cut-off", "damaged", "unopenable", "shared", "gone", "foreign"]
SUMMARY = ["current", "stale", "missing"]
LISTED = [True, False]
NAMED = [None, "x", "live", "old"]


@pytest.fixture
def unopenable(monkeypatch: pytest.MonkeyPatch) -> set[str]:
    """Logs that are there, with their size, and cannot be opened."""
    refused: set[str] = set()

    def refusing(real: Callable) -> Callable:
        def call(path, *args, **kwargs):  # type: ignore[no-untyped-def]
            if str(path) in refused:
                raise PermissionError(13, "Permission denied", str(path))
            return real(path, *args, **kwargs)

        return call

    for owner in (builtins, io, Path):
        monkeypatch.setattr(owner, "open", refusing(owner.open))
    return refused


def _workspace(root: Path, state: str, log: str, summary: str, listed: bool,
               unopenable: set[str]) -> Path:
    """`x` is in the state asked for, next to one unfinished and one finished Change."""
    (root / ".harness").mkdir(parents=True)
    seed(root, "live", "PLAN_APPROVED", at="2026-07-02T00:00:00Z")
    seed(root, "old", "ARCHIVED")
    path = seed(root, "x", state, at="2026-07-03T00:00:00Z")
    history.load_summaries(root)
    stored = _layout.change_summary(root, "x")
    if summary == "missing":
        stored.unlink()
    elif summary == "stale":
        stored.write_text(json.dumps(
            {**json.loads(stored.read_text(encoding="utf-8")), "log_size": 1}), encoding="utf-8")
    if not listed:
        _layout.finished_changes(root).unlink()
    if log == "empty":
        path.write_bytes(b"")
    elif log == "cut-off":
        path.write_bytes(path.read_bytes().split(b"\n")[0][:-9])
    elif log == "damaged":
        path.write_bytes(path.read_bytes() + bytes([255, 10]))
    elif log == "shared":
        path.write_bytes(path.read_bytes() + _layout.change_log(root, "live").read_bytes())
    elif log == "foreign":
        path.write_bytes(_layout.change_log(root, "live").read_bytes())
    elif log == "gone":
        path.unlink()
    elif log == "unopenable":
        unopenable.add(str(path))
    return root


def _gate(root: Path) -> tuple[str, str | None]:
    try:
        state = governing.governing_change(root)
    except governing.NotEstablished as exc:
        return "not established", exc.change_id
    return "governs", state and state.change_id


@pytest.mark.parametrize("state", ["IMPLEMENTATION_IN_PROGRESS", "READY_TO_MERGE", "ARCHIVED"])
@pytest.mark.parametrize("log", LOG)
def test_commands_find_what_the_gate_finds(
        tmp_path: Path, state: str, log: str, unopenable: set[str],
        monkeypatch: pytest.MonkeyPatch) -> None:
    for summary, listed, named in itertools.product(SUMMARY, LISTED, NAMED):
        case = f"{summary}, listed: {listed}, named: {named}"
        root = _workspace(tmp_path / "w", state, log, summary, listed, unopenable)
        monkeypatch.delenv("KEEPSAIL_CHANGE_ID", raising=False)
        if named is not None:
            monkeypatch.setenv("KEEPSAIL_CHANGE_ID", named)
        known = {"x", "old"} if listed and state == "ARCHIVED" else {"old"} if listed else set()
        readings = {name: governing.read_change(root, name)
                    for name in {"x", "live", "old"} - known}
        gate = _gate(root)

        # What a command says for each Change is what the gate reads for it.
        unfinished, unreadable = changes.load_unfinished(root)
        assert set(unreadable) == {n for n, r in readings.items() if r.error is not None}, case
        assert ({n for n, s in unfinished.items() if s["state"] is not None}
                == {n for n, r in readings.items() if r.state is not None and not r.finished}), case
        for name in unfinished.keys() - {"old"}:
            assert unfinished[name] == _index.fold(changes.read(root, name)), case
        # Only what was read as finished is listed, and the gate's answer stays.
        done = {n for n, r in readings.items() if r.finished}
        assert set(json.loads(_layout.finished_changes(root).read_text(encoding="utf-8"))
                   ["changes"]) == known | done, case
        assert _gate(root) == gate, case

        shutil.rmtree(root)
        unopenable.clear()
        root = _workspace(root, state, log, summary, listed, unopenable)
        try:
            asked: tuple[str, str | None] = "governs", getattr(
                changes.governing_change(root), "change_id", None)
        except governing.NotEstablished as exc:
            asked = "not established", exc.change_id
        assert asked == gate == _gate(root), case
        # A named Change is the only one looked at just while it settles the question.
        alone = named in readings and readings[named].settles
        if not alone:
            assert (changes.load_unfinished(root)[0].keys() == unfinished.keys()), case
            assert set(json.loads(_layout.finished_changes(root).read_text(encoding="utf-8"))
                       ["changes"]) == known | done, case
        shutil.rmtree(root)
        unopenable.clear()
