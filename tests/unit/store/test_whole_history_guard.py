"""Guard: only commands that are asked about past Changes read the whole history.

The functions in WHOLE_HISTORY take time in proportion to every Change ever made. A
command about the current work uses `changes.governing_change` or
`changes.load_unfinished`, one about a named Change `changes.read` or
`changes.load_summary`. ALLOWED names every use there is; a new one fails here until
someone decides that its question really is about the past Changes.

The scan recognizes a call by the called name or the last name of its attribute. `refresh`
counts unless the call plainly is about one Change: a Change id is given and `full` is not.
A function reached under another name, or passed on without being called, is left to review.
"""
from __future__ import annotations

import ast
from collections import Counter
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[3] / "src" / "keepsail"

WHOLE_HISTORY = frozenset({
    "change_ids", "load_change_index", "load_index", "load_summaries", "read_all"})

#: (file, function) -> (the number of calls, the question asked).
ALLOWED: dict[tuple[str, str], tuple[int, str]] = {
    ("cli/change.py", "load_change_index"): (1, "`change list` that shows finished Changes"),
    ("cli/event.py", "read_all"): (1, "print the events of every Change"),
    ("cli/report.py", "load_index"): (1, "report on a period of past work"),
    ("cli/state.py", "change_ids"): (1, "how many Changes `state rebuild` covered"),
    ("cli/state.py", "read_all"): (2, "`state rebuild --dry-run` and `state verify`"),
    ("cli/state.py", "refresh"): (1, "`state rebuild`"),
    ("cli/status.py", "load_summaries"): (1, "`status --all`"),
}


def _refreshes_everything(call: ast.Call) -> bool:
    given = {kw.arg: kw.value for kw in call.keywords}
    change_id = call.args[1] if len(call.args) > 1 else given.get("change_id")
    unclear = None in given or any(isinstance(arg, ast.Starred) for arg in call.args)
    return (unclear or "full" in given or change_id is None
            or (isinstance(change_id, ast.Constant) and change_id.value is None))


def scan(source: str) -> list[str]:
    """The whole-history functions called in SOURCE, once per call."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        name = (node.func.id if isinstance(node.func, ast.Name)
                else node.func.attr if isinstance(node.func, ast.Attribute) else None)
        if name in WHOLE_HISTORY or (name == "refresh" and _refreshes_everything(node)):
            found.append(str(name))
    return found


def _uses() -> Counter[tuple[str, str]]:
    """Every use outside the store, whose own parts are built on one another."""
    return Counter(
        (path.relative_to(SRC).as_posix(), name)
        for path in sorted(SRC.rglob("*.py")) if path.parent != SRC / "store"
        for name in scan(path.read_text(encoding="utf-8")))


def test_only_the_named_commands_read_the_whole_history() -> None:
    assert dict(_uses()) == {use: count for use, (count, _) in ALLOWED.items()}


@pytest.mark.parametrize("snippet", [
    "changes.load_summaries(root)",
    "load_index(root)",
    "for cid in changes.change_ids(root): ...",
    "store.changes.read_all(root)",
    "changes.load_change_index(root)",
    "changes.refresh(root)",
    "changes.refresh(root, full=True)",
    "changes.refresh(root=root)",
    "changes.refresh(root, slug, full=True)",
    "changes.refresh(root, change_id=slug, full=full)",
    "changes.refresh(root, None)",
    "changes.refresh(root, change_id=None, after=log)",
    "changes.refresh(*args)",
    "changes.refresh(root, **options)",
    "changes.load_summaries(root=root)",
])
def test_counterexample_is_caught(snippet: str) -> None:
    assert len(scan(snippet)) == 1


@pytest.mark.parametrize("snippet", [
    "changes.load_unfinished(root)",
    "changes.load_summary(root, slug)",
    "changes.governing_change(root)",
    "changes.refresh(root, slug, after=log)",
    "changes.refresh(root, change_id=slug)",
    "changes.refresh(root=root, change_id=slug, after=log)",
])
def test_reading_what_was_asked_for_passes(snippet: str) -> None:
    assert scan(snippet) == []
