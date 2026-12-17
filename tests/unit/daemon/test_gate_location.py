"""Files that are not in this repository: one table of cases through every entry point
of the edit gate (#145)."""
from __future__ import annotations

import io
import json
import os
import shutil
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

from keepsail.cli import main
from keepsail.core.state import STATES, TERMINAL_STATES
from keepsail.gates.decisions import LOCATION_DECISIONS, PRE_TOOL_USE_DECISIONS
from tests.change_logs import EVENTS_TO, event_line, log
from tests.unit.core.test_location import git, link, repository

PLAIN = ["check", "positional", "claude"]
SESSION = ["claude-context", "check-session", "codex-edit", "codex-patch", "check-codex"]
PROTECTED = [".harness/gate-disabled", ".harness/state.yaml", ".claude/settings.local.json",
             ".codex/hooks.json"]


def patch(*files: str) -> str:
    return "\n".join(["*** Begin Patch",
                      *(line for f in files for line in (f"*** Add File: {f}", "+x")),
                      "*** End Patch"]) + "\n"


@dataclass
class World:
    entry: str
    root: Path  # the workspace
    around: Path  # what lies beside it
    call: Callable[..., tuple[bool, str]]

    def decide(self, file: str | Path, **kwargs: Any) -> tuple[bool, str]:
        """(blocked, everything the caller is told)."""
        return self.call(str(file), **kwargs)

    def put_in(self, state: str) -> None:
        """Make STATE the state of the one Change here, whatever it was."""
        path = log(self.root, "change-a")
        path.write_text("".join(event_line("change-a", event) for event in EVENTS_TO[state]),
                        encoding="utf-8", newline="")
        (path.parent / "summary.json").unlink(missing_ok=True)

    @property
    def states(self) -> list[str]:
        """The states a Change that governs this entry point can be in."""
        return [s for s in STATES if self.entry in SESSION or s not in TERMINAL_STATES]

    @property
    def some_states(self) -> list[str]:
        """The same, but only two with a session, whose every call is slow."""
        return ["INTENT_DECLARED", "IMPLEMENTATION_IN_PROGRESS"] if self.entry in SESSION \
            else self.states


def build(entry: str, workspace: Any, root: Path, around: Path,
          monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> World:
    codex = "codex" in entry
    workspace.root = root
    monkeypatch.chdir(root)
    identity = {"session_id": "s", "cwd": str(root), "turn_id": "root"}
    if entry in SESSION:
        monkeypatch.setenv("KEEPSAIL_CHANGE_ID", "change-a")
        started = {**identity, "hook_event_name": "SessionStart", "source": "startup"}
        if codex:
            from keepsail.daemon.codex_context_hook import record_prompt, start_session

            start = start_session(root, started, cli_executable="/tools/keepsail")
            record_prompt(root, {**identity, "hook_event_name": "UserPromptSubmit"})
            workspace.cli("change", "context", "change-a", "--bind-startup", start["startup_id"])
        else:
            from keepsail.daemon.context_hook import start_session as start_claude

            start_claude(root, started, cli_executable="/tools/keepsail", change="change-a")
    else:
        monkeypatch.delenv("KEEPSAIL_CHANGE_ID", raising=False)

    def check(file: str, text: str, session: str, turn: str) -> tuple[bool, str]:
        args = ["--workspace", str(root), "--json", "gate", "check", "pre-tool-use"]
        if entry == "check-codex":
            around.joinpath("a.patch").write_text(text, encoding="utf-8")
            args += ["--agent", "codex", "--session-id", session, "--turn-id", turn,
                     "--patch-file", str(around / "a.patch")]
        else:
            args += ["--tool", "Edit", "--file", file]
            args += ["--session-id", session] if entry == "check-session" else []
        if entry in SESSION:
            args += ["--change-id", os.environ["KEEPSAIL_CHANGE_ID"]]
        result = CliRunner().invoke(main, args)
        data = json.loads(result.stdout)["data"]
        return data["decision"] == "block", f"{data['reason']} {data['notice'] or ''}"

    def call(file: str, *, text: str | None = None, session: str = "s", turn: str = "root",
             **extra: Any) -> tuple[bool, str]:
        from keepsail.daemon import hook_entry

        text = patch(file) if text is None else text
        capsys.readouterr()
        if entry.startswith("check"):
            return check(file, text, session, turn)
        argv = ["keepsail-hook"]
        payload: dict[str, Any] = {}
        if entry == "positional":
            argv += ["Edit", file]
        else:
            tool = "apply_patch" if entry == "codex-patch" else "Edit"
            payload = {**identity, "session_id": session, "turn_id": turn, "tool_name": tool,
                       "hook_event_name": "PreToolUse", **extra,
                       "tool_input": ({"command": text} if entry == "codex-patch"
                                      else {"file_path": file})}
            argv += ["--agent", "codex" if codex else "claude-code"]
            argv += ["--context"] if entry in SESSION else []
        monkeypatch.setattr("sys.argv", argv)
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
        code = 0
        try:
            hook_entry.main()
        except SystemExit as exc:
            code = int(exc.code or 0)
        out, err = capsys.readouterr()
        if codex:
            said = json.loads(out) if out else {}
            return said.get("hookSpecificOutput", {}).get("permissionDecision") == "deny", out
        return code != 0, out + err

    return World(entry, root, around, call)


@pytest.fixture(scope="module")
def _world_template(_approved_context_template: Any,
                    tmp_path_factory: pytest.TempPathFactory) -> Path:
    """`here`, a linked work tree of `around/main`, and what lies beside it (built once)."""
    template = tmp_path_factory.mktemp("world-template")
    here, around = template / "here", template / "around"
    shutil.copytree(_approved_context_template.root, here)
    main_checkout = around / "main"
    main_checkout.mkdir(parents=True)
    shutil.move(str(here / ".git"), str(main_checkout / ".git"))
    git(main_checkout, "add", "-A")
    git(main_checkout, "reset", "-q", "--hard", "HEAD")
    for name in ("here", "sibling", "old"):
        git(main_checkout, "worktree", "add", "-q", "--detach", str(around / name))
    shutil.rmtree(around / "old/.harness")
    shutil.move(str(around / "here/.git"), str(here / ".git"))
    shutil.rmtree(around / "here")
    repository(around / "governed")
    repository(around / "unrelated", harness=False)
    (around / "odd").mkdir()
    (around / "odd/.git").write_text("not a pointer", encoding="utf-8")
    return template


@pytest.fixture(params=PLAIN + SESSION)
def world(request: pytest.FixtureRequest, tmp_path: Path, context_workspace: Any,
          _world_template: Path, tmp_path_factory: pytest.TempPathFactory,
          monkeypatch: pytest.MonkeyPatch,
          capsys: pytest.CaptureFixture[str]) -> Iterator[World]:
    """This test's own copy: the workspace is a linked work tree of `around/main`."""
    around = tmp_path_factory.mktemp("around")
    shutil.copytree(_world_template / "around", around, dirs_exist_ok=True)
    shutil.rmtree(tmp_path / ".git", onerror=_writable)
    shutil.copy2(_world_template / "here/.git", tmp_path / ".git")
    # Work trees and repository name each other by absolute path: point them at the copies.
    git(around / "main", "worktree", "repair",
        *map(str, (tmp_path, around / "sibling", around / "old")))
    yield build(request.param, context_workspace, tmp_path, around, monkeypatch, capsys)


def _writable(function: Callable[[str], object], path: str, _error: object) -> None:
    """Windows refuses to delete Git's read-only object files."""
    os.chmod(path, 0o700)
    function(path)


CASES = {
    "sibling/plan.md": "governed_elsewhere",
    "sibling/not/there/yet.py": "governed_elsewhere",
    "old/plan.md": "governed_elsewhere",
    "main/plan.md": "governed_elsewhere",
    "main/.git/hooks/pre-commit": "governed_elsewhere",
    "governed/src/a.py": "governed_elsewhere",
    "odd/note.md": "unresolvable",
    "unrelated/src/a.py": "outside",
    "note.md": "outside",
    "not/there/yet.md": "outside",
}


FEW = ("old/plan.md", "note.md")


def test_the_one_table() -> None:
    assert {name: decision for name, (decision, _) in LOCATION_DECISIONS.items()} == {
        "governed_elsewhere": "block", "unresolvable": "block", "outside": "allow"}


def _expect(world: World, label: str, cases: Iterable[str] = CASES) -> None:
    for name in cases:
        location = CASES[name]
        decision, reason = LOCATION_DECISIONS[location]
        blocked, said = world.decide(world.around / name)
        assert blocked == (decision == "block"), (label, name, said)
        assert reason in said, (label, name, said)
        if not blocked:
            assert str(world.around) not in said and world.around.name not in said
    blocked, said = world.decide("a\0b")
    assert blocked, (label, said)


def test_the_location_decides_in_every_state(world: World) -> None:
    for state in world.states:
        world.put_in(state)
        _expect(world, state, CASES if state in world.some_states else FEW)


def test_the_location_decides_when_the_state_cannot_be_established(
        world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    real = Path.read_bytes

    def denied(self: Path) -> bytes:
        if self.name == "events.jsonl" and self.parent.name == "change-a":
            raise PermissionError("access denied")
        return real(self)

    world.put_in("IMPLEMENTATION_IN_PROGRESS")
    monkeypatch.setattr(Path, "read_bytes", denied)
    assert world.decide("src/a.py")[0]
    _expect(world, "unreadable")


def test_files_in_the_repository_keep_their_verdicts(world: World) -> None:
    """Without a session the table decides; these sessions have not retrieved their
    context, so only their own scratch area and plan document are writable."""
    nested = world.root / ".claude/worktrees/x"
    git(world.root, "worktree", "add", "-q", "--detach", str(nested))
    for state in world.some_states:
        world.put_in(state)
        table = PRE_TOOL_USE_DECISIONS[state][0] == "block"
        for file in ("src/a.py", world.root / "src/a.py", nested / "plan.md", ".git"):
            assert world.decide(file)[0] == (table or world.entry in SESSION), (state, file)
        assert not world.decide(".harness/scratch/change-a/notes.md")[0], state
        if state == "INTENT_DECLARED":
            assert not world.decide("docs/plans/change-a.md")[0]


def test_the_protected_files_are_on_no_allowance(world: World) -> None:
    for state in world.some_states:
        if PRE_TOOL_USE_DECISIONS[state][0] == "allow":
            continue
        world.put_in(state)
        for file in PROTECTED:
            for spelled in (file, world.root / file, f".harness/scratch/change-a/../../../{file}",
                            world.around / ".." / world.around.name
                            / os.path.relpath(world.root / file, world.around)):
                assert world.decide(spelled)[0], (state, spelled)


def test_links(world: World) -> None:
    (world.around / "notes").mkdir()
    out = link(world.root / "out", world.around / "notes") / "note.md"
    side = link(world.root / "side", world.around / "sibling")
    back = link(world.around / "back", world.root)
    for state in world.some_states:
        world.put_in(state)
        assert not world.decide(out)[0], state
        assert world.decide(side / "plan.md")[0], state
        for file in ("src/a.py", ".harness/scratch/change-a/notes.md", *PROTECTED):
            assert world.decide(back / file)[0] == world.decide(file)[0], (state, file)


def test_a_loop_of_links_and_a_link_to_a_file(world: World) -> None:
    (world.around / "note.md").write_text("n", encoding="utf-8")
    out = link(world.root / "out.md", world.around / "note.md")
    loop = link(world.root / "one", world.root / "two")
    link(world.root / "two", world.root / "one")
    for state in world.some_states:
        world.put_in(state)
        assert not world.decide(out)[0], state
        assert world.decide(loop)[0], state


@pytest.mark.parametrize("world", PLAIN, indirect=True)
def test_nothing_changes_while_no_unfinished_change_governs(world: World) -> None:
    world.put_in("ARCHIVED")
    for file in (*CASES, "a\0b"):
        blocked, said = world.decide(file if "\0" in file else world.around / file)
        assert not blocked, (file, said)
        assert not any(reason in said for _, reason in LOCATION_DECISIONS.values())


@pytest.mark.parametrize("world", SESSION, indirect=True)
def test_an_identity_that_does_not_fit_still_blocks_outside_files(
        world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    note = world.around / "note.md"
    assert not world.decide(note)[0]
    if world.entry not in ("codex-edit", "codex-patch"):  # that hook is told no Change
        with monkeypatch.context() as patched:
            patched.setenv("KEEPSAIL_CHANGE_ID", "change-b")
            assert world.decide(note)[0]
    with monkeypatch.context() as patched:
        from keepsail.store import context

        def denied(*args: object, **kwargs: object) -> None:
            raise PermissionError("access denied")

        patched.setattr(context, "bound_change", denied)
        patched.setattr(context, "session_entry", denied)
        assert world.decide(note)[0]
    if "codex" in world.entry:
        assert world.decide(note, turn="another")[0]
        assert world.decide(note, session="never-started")[0]
    if not world.entry.startswith("check"):
        assert world.decide(note, agent_id="sub")[0]
        assert world.decide(note, cwd=str(world.around))[0]


@pytest.mark.parametrize("world", ["claude-context", "check-session"], indirect=True)
def test_a_claude_session_bound_to_no_change(world: World) -> None:
    assert not world.decide(world.around / "note.md", session="never-started")[0]
    assert world.decide(world.around / "sibling/plan.md", session="never-started")[0]
    assert world.decide("src/a.py", session="never-started")[0]


@pytest.mark.parametrize("world", ["codex-patch", "check-codex"], indirect=True)
def test_one_blocked_path_blocks_the_patch(world: World) -> None:
    note, sibling = str(world.around / "note.md"), str(world.around / "sibling/plan.md")
    scratch = ".harness/scratch/change-a/notes.md"
    decide = world.decide
    assert not decide("", text=patch(note, scratch))[0]
    assert "outside every work tree" in decide("", text=patch(note, scratch))[1]
    for files in ((note, sibling), (sibling, scratch), (scratch, note, "src/a.py")):
        assert decide("", text=patch(*files))[0], files
    for source, target in ((note, sibling), (sibling, note)):
        move = (f"*** Begin Patch\n*** Update File: {source}\n*** Move to: {target}\n"
                "@@\n-a\n+b\n*** End Patch\n")
        assert decide("", text=move)[0], (source, target)


@pytest.mark.parametrize("entry", ["check", "claude", "claude-context", "codex-edit"])
def test_around_a_subdirectory_workspace(
        entry: str, tmp_path: Path, context_workspace: Any,
        tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    """Files of the same work tree outside the workspace keep the verdict each entry
    point had: the state table without a session, always blocked with one."""
    around = tmp_path_factory.mktemp("around")
    app = around / "repo/app"
    shutil.copytree(tmp_path, app, ignore=shutil.ignore_patterns(".git"))
    shutil.copytree(tmp_path / ".git", around / "repo/.git")
    # A session can only be bound where the recognition policy is committed at the top of
    # the repository; on disk only the subdirectory is a workspace.
    shutil.copytree(app / ".harness", around / "repo/.harness")
    git(around / "repo", "add", "-A")
    git(around / "repo", "commit", "-qm", "the workspace is a subdirectory")
    git(around / "repo", "branch", "-f", "main")
    shutil.rmtree(around / "repo/.harness")
    world = build(entry, context_workspace, app, around, monkeypatch, capsys)
    for state in world.some_states:
        world.put_in(state)
        for file in ("../src/a.py", "../.git/config"):
            blocked, said = world.decide(file)
            if entry in SESSION:
                assert blocked and ("path unavailable" in said or "outside workspace" in said
                                    or PRE_TOOL_USE_DECISIONS[state][1] in said), (state, said)
            else:
                assert blocked == (PRE_TOOL_USE_DECISIONS[state][0] == "block"), (state, said)
        assert not world.decide(around / "note.md")[0], state


@pytest.mark.parametrize("world", ["claude"], indirect=True)
def test_the_kill_switch_and_calls_without_a_path_are_as_before(world: World) -> None:
    from keepsail.daemon.hook_entry import decide_edit
    from keepsail.gates import GateDecision

    for state in world.states:
        world.put_in(state)
        expected = GateDecision(PRE_TOOL_USE_DECISIONS[state][0])
        for nothing in (None, ""):
            assert decide_edit(world.root, nothing)[0].decision is expected
    (world.root / ".harness/gate-disabled").touch()
    assert not world.decide(world.around / "sibling/plan.md")[0]
