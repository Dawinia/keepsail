"""Session start shows the rule of every applicable record within the hook's size limit.

Plan docs/plans/2026-12-27-session-start-rules.md. The size is taken from what the command
prints as a program, which is what a session-start hook delivers.
"""
from __future__ import annotations

import json
import re
import shlex
from pathlib import Path
from types import SimpleNamespace

import pytest

from keepsail.cli.resume_renderer import first_paragraph
from keepsail.store import changes
from tests.change_logs import append_raw, event_line, seed
from tests.integration.lifecycle.test_knowledge_gate import on_main
from tests.legacy_locale import run
from tests.unit.core.test_knowledge import Workspace, git, version, write_record

LIMIT = 10_000
REST = "A later paragraph with an exception."
BODY = f"Keep one store.\nOn two lines.\n\n{REST}\n\n```review\nThe reviewed claim.\n```"
RULE = "Keep one store.\nOn two lines."


@pytest.fixture
def w(from_template) -> Workspace:
    return from_template("session-start", lambda root: Workspace(root))


def add(w: Workspace, *records: dict) -> None:
    on_main(w, "recognize records",
            lambda: [write_record(w.root, record, change=None) for record in records])


def printed(w: Workspace, *args: str, change: str | None = None) -> str:
    """The standard output of the command, run as its own program, newlines included."""
    env = {"KEEPSAIL_CHANGE_ID": change} if change else {}
    done = run("utf-8", "--workspace", str(w.root), *args, **env)
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout.decode("utf-8")


def session_start(w: Workspace, change: str | None = None) -> str:
    out = printed(w, "change", "resume", change=change)
    assert len(out) <= LIMIT
    return out.replace("\r\n", "\n")


def shown_ids(out: str) -> list[str]:
    return re.findall(r"^### (\S+) \((?:constraint|guidance)\)", out, re.MULTILINE)


def follow(w: Workspace, out: str, record: str = "") -> str:
    """Run the commands the output names for what it left out."""
    commands = sorted(set(re.findall(r"See `keepsail ([^`]+)`", out)))
    assert commands
    return "".join(printed(w, *shlex.split(command.replace("<id>", record)))
                   for command in commands).replace("\r\n", "\n")


def abandon(w: Workspace) -> None:
    w.cli("change", "abandon", "change-a")


# --- RULE ------------------------------------------------------------------------------

@pytest.mark.parametrize("situation", ["named", "active", "none", "unknown"])
def test_each_record_is_shown_by_its_rule_in_every_form(w: Workspace, situation: str) -> None:
    add(w, version(knowledge_id="one-store", body=BODY),
        version(knowledge_id="a-hint", body="Prefer small files.", authority="guidance"))
    if situation == "none":
        abandon(w)
    if situation == "unknown":
        append_raw(w.root, "broken", "not an event\n")
    out = (printed(w, "change", "resume", "change-a").replace("\r\n", "\n")
           if situation == "named" else session_start(w))
    assert f"### one-store (constraint)\n\n{RULE}\n" in out
    assert "### a-hint (guidance)\n\nPrefer small files." in out
    assert REST not in out and "The reviewed claim." not in out
    assert "Records that apply: 2." in out and "`keepsail knowledge show <id>`" in out
    assert "not shown" not in out.lower()
    assert ("the active Change is unknown" in out) == (situation == "unknown")
    assert ("# change change-a" in out) == (situation in ("named", "active"))
    assert REST in printed(w, "knowledge", "show", "one-store")


@pytest.mark.parametrize(("body", "rule"), [
    ("One line", "One line"),
    ("# Title\n\nThe rule.\n\nMore.", "The rule."),
    ("## Title\nThe rule.\nStill it.", "The rule.\nStill it."),
    ("```check\n! grep x src\n\n# not a heading\n```\nThe rule.\n```review\nclaim\n```",
     "The rule."),
    ("The rule.\n```check\ntrue\n```", "The rule."),
    ("The rule.\r\n\r\nMore.", "The rule."),
    ("Title\n=====\n\nThe rule.", "The rule."),
    ("Title\n---\nThe rule.", "The rule."),
    ("---\n\nThe rule.\n\nMore.", "The rule."),
    ("~~~review\nexample\n~~~\n\nThe rule.", "The rule."),
    ("  ```review\nexample\n  ```\nThe rule.", "The rule."),
    ("````text\n```\nstill inside\n````\nThe rule.", "The rule."),
    ("  # Title\nThe rule.", "The rule."),
    ("***\n\nThe rule.", "The rule."),
    ("___\n\nThe rule.", "The rule."),
    ("The rule.\n***\nMore.", "The rule."),
    ("<!-- a comment -->\n\nThe rule.", "The rule."),
    ("    indented code\n\nThe rule.", "The rule."),
    ("- The rule.\n- More.", "- The rule."),
    ("The rule - with - dashes\nand = signs.", "The rule - with - dashes\nand = signs."),
    ("# Only a title", "# Only a title"),
])
def test_the_rule_is_the_first_paragraph(body: str, rule: str) -> None:
    assert first_paragraph(body) == rule


# --- LIMIT -----------------------------------------------------------------------------

def big_change(root: Path) -> str:
    """An unfinished Change `big` with 1,000 files in scope; returns the last of them."""
    files = [f"src/package/module_{n:04}.py" for n in range(1000)]
    append_raw(root, "big", event_line("big", "intent_declared")
               + event_line("big", "plan_ready", payload={"scope": {"files": files}}))
    return files[-1]


def test_events_and_scope_give_way_before_any_rule(w: Workspace) -> None:
    add(w, version(knowledge_id="one-store", body=BODY))
    last = big_change(w.root)
    out = session_start(w, "big")
    assert "# change big" in out and "**State:** AWAITING_PLAN_REVIEW" in out
    assert "Records that apply: 1." in out and RULE in out and "Blocking reasons: 0" in out
    assert "Not shown here: 2 recent events and the scope (1000 entries)." in out
    assert "## Scope" not in out and "## Recent events" not in out
    whole = follow(w, out)
    assert last in whole and "- plan_ready @" in whole


def test_the_totals_stay_without_a_knowledge_policy(tmp_path: Path) -> None:
    assert run("utf-8", "--workspace", str(tmp_path), "init", "--no-agent",
               CI="1").returncode == 0
    for args in (["init", "-q", "-b", "main"], ["config", "user.email", "t@example.invalid"],
                 ["config", "user.name", "t"], ["add", "-A"], ["commit", "-qm", "base"]):
        git(tmp_path, *args)
    last = big_change(tmp_path)
    workspace = SimpleNamespace(root=tmp_path)
    out = session_start(workspace, "big")
    assert "Not shown here: 2 recent events and the scope (1000 entries)." in out
    assert "Records that apply: 0 (no knowledge policy is enabled). Blocking reasons: 0" in out
    assert last in follow(workspace, out)


def test_rule_text_gives_way_before_ids(w: Workspace) -> None:
    text = "The rule of this record says something of ordinary length. " * 3
    add(w, *(version(knowledge_id=f"r-{n:03}", body=f"{text}{n:03}") for n in range(200)))
    out = session_start(w)
    assert shown_ids(out) == [f"r-{n:03}" for n in range(200)]
    assert "# change change-a" in out and "**State:**" in out
    assert "Records that apply: 200." in out
    hidden = int(re.search(r"Rule text not shown for (\d+) of them", out)[1])
    assert hidden == len(re.findall(r"^### .* \*$", out, re.MULTILINE))
    assert out.count(text.strip()) == 200 - hidden
    assert "Not shown here:" in out             # events and scope went first
    assert follow(w, out).count(text.strip()) == 200


@pytest.mark.parametrize("active", [True, False])
def test_ids_that_do_not_fit_are_counted(w: Workspace, active: bool) -> None:
    ids = [f"r-{n:03}-" + "x" * 74 for n in range(200)]
    assert {len(i) for i in ids} == {80}
    add(w, *(version(knowledge_id=i, body=f"Rule {i[2:5]}.") for i in ids))
    if not active:
        abandon(w)
    out = session_start(w)
    shown = shown_ids(out)
    left_out = int(re.search(r"(\d+) more records apply and are not shown", out)[1])
    assert shown == ids[:len(shown)] and shown and len(shown) + left_out == 200
    assert "Records that apply: 200." in out
    assert ("**State:**" in out) == ("Blocking reasons: 0" in out) == active
    whole = follow(w, out, record=ids[0])
    assert all(i in whole for i in ids) and "Rule 000." in whole


def test_one_rule_too_long_does_not_push_out_the_others(w: Workspace) -> None:
    long = "word " * 3000
    add(w, version(knowledge_id="a-long", body=long), version(knowledge_id="b-short", body=BODY))
    out = session_start(w)
    assert "### a-long (constraint) *" in out and "word word" not in out
    assert f"### b-short (constraint)\n\n{RULE}" in out
    assert "Rule text not shown for 1 of them" in out
    assert long.strip() in follow(w, out)


def test_blocking_reasons_that_do_not_fit_are_counted(w: Workspace) -> None:
    # A record bound to a path has no answer for a Change that names no path yet.
    add(w, version(knowledge_id="one-store", body=BODY),
        *(version(knowledge_id=f"p-{n:03}", body="Rule.", selector={"paths": ["src/db"]})
          for n in range(500)))
    seed(w.root, "no-scope", "INTENT_DECLARED")
    out = session_start(w, "no-scope")
    assert "# change no-scope" in out and "**State:** INTENT_DECLARED" in out
    assert "Records that apply: 1." in out and RULE in out
    assert "Blocking reasons: 500" in out
    shown = out.count("- unknown applicability: ")
    hidden = int(re.search(r"(\d+) of them are not shown", out)[1])
    assert shown + hidden == 500
    assert follow(w, out).count("- unknown applicability: ") == 500


def test_an_unknown_change_with_a_long_reason_stays_within_the_limit(w: Workspace) -> None:
    add(w, version(knowledge_id="one-store", body=BODY))
    append_raw(w.root, "broken", json.dumps({"type": "x" * 50_000}) + "\n")
    out = session_start(w)
    assert "the active Change is unknown" in out and "Tell the human." in out
    assert RULE in out


def test_characters_outside_the_basic_plane_count_as_the_host_counts_them(w: Workspace) -> None:
    add(w, *(version(knowledge_id=f"r-{n}", body="\N{SAILBOAT}\N{ROCKET}" * 1200)
             for n in range(4)))
    out = printed(w, "change", "resume")
    assert len(out.encode("utf-16-le")) // 2 <= LIMIT
    assert "Rule text not shown for" in out


# --- KEEP ------------------------------------------------------------------------------

def test_resume_is_read_only_and_json_keeps_the_full_text(w: Workspace) -> None:
    add(w, version(knowledge_id="one-store", body=BODY))
    before = changes.read(w.root, "change-a").content
    session_start(w)
    printed(w, "change", "resume", "change-a")
    data = json.loads(printed(w, "--json", "change", "resume"))["data"]
    assert [c["body"] for c in data["knowledge"]["constraints"]] == [BODY]
    assert data["scope"] == {"files": ["plan.md", "src/db"]}
    assert changes.read(w.root, "change-a").content == before
