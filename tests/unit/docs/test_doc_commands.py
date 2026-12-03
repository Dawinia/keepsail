"""Commands the user-facing walkthroughs teach must exist (#166).

The tutorial once taught a removed command group; a reader following it got "no such
command". Every `keepsail <command> [<subcommand>]` these docs show is resolved against
the real CLI.
"""

from __future__ import annotations

import re
from pathlib import Path

import click
import pytest

from keepsail.cli import main

ROOT = Path(__file__).resolve().parents[3]
DOCS = ["docs/getting-started.md", "docs/concepts.md", "docs/knowledge.md"]
_INVOCATION = re.compile(r"\bkeepsail((?:\s+[a-z][a-z-]*)+)")


def invocations(text: str) -> set[tuple[str, ...]]:
    found = set()
    for match in _INVOCATION.finditer(text):
        found.add(tuple(match.group(1).split()[:2]))
    return found


def resolves(words: tuple[str, ...]) -> bool:
    ctx = click.Context(main)
    command = main.get_command(ctx, words[0])
    if command is None:
        return False
    if isinstance(command, click.Group) and len(words) > 1:
        sub = command.get_command(click.Context(command, parent=ctx), words[1])
        # A second word that is not a subcommand may be prose ("keepsail records it").
        return sub is not None or words[1] not in _subcommand_like(command)
    return True


def _subcommand_like(group: click.Group) -> set[str]:
    return {"check", "new", "ratify", "list", "show", "reconcile", "betray", "supersede",
            "retire"} - set(group.list_commands(click.Context(group)))


@pytest.mark.parametrize("doc", DOCS)
def test_every_taught_command_exists(doc: str) -> None:
    text = (ROOT / doc).read_text(encoding="utf-8")
    missing = sorted(" ".join(w) for w in invocations(text)
                     if w[0] in _top_level_like() and not resolves(w))
    assert missing == [], f"{doc} teaches commands the CLI does not have: {missing}"


def _top_level_like() -> set[str]:
    return set(main.list_commands(click.Context(main))) | {"decision"}


def test_the_check_bites_on_the_removed_commands() -> None:
    old = "Run `keepsail decision check` or `keepsail knowledge betray d-x`."
    assert sorted(w for w in invocations(old) if not resolves(w)) == [
        ("decision", "check"), ("knowledge", "betray")]
    assert resolves(("knowledge", "reconcile")) and resolves(("knowledge", "export"))
