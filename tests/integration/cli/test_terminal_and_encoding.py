"""The commands with NUL as input, in legacy locales, and with undecodable program output."""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from keepsail.adapters.agent import claude_code, codex
from keepsail.engineering import gh
from tests.change_logs import event_line
from tests.legacy_locale import ENTRY, LEGACY, SAMPLE, plain_env, run

REPOSITORY = Path(__file__).resolve().parents[3]
CHANGE = "2026-01-01-x"
REPLACED = "\N{REPLACEMENT CHARACTER}"


def ok(*args: str, encoding: str = "utf-8", **options: str) -> subprocess.CompletedProcess[bytes]:
    done = run(encoding, *args, **options)
    assert done.returncode == 0, done.stdout + done.stderr
    return done


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    root = tmp_path / "ws"
    root.mkdir()
    ok("--workspace", str(root), "init", "--no-agent", CI="1")
    for args in (["init", "-q", "-b", "main"], ["config", "user.email", "t@example.invalid"],
                 ["config", "user.name", "t"], ["add", "-A"], ["commit", "-qm", "base"]):
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)
    return root


def new_record(workspace: Path, name: str, text: str, encoding: str = "utf-8") -> None:
    ok("--workspace", str(workspace), "knowledge", "new", name, "--text", text, "--authority",
       "constraint", "--global", "--source", "test", encoding=encoding)


# --- NUL as standard input -----------------------------------------------------------

def test_init_with_null_input_completes_without_asking(tmp_path: Path) -> None:
    done = ok("--workspace", str(tmp_path), "init", "--no-agent")
    assert (tmp_path / ".harness").is_dir()
    assert b"?" not in done.stdout and b"Abort" not in done.stderr


@pytest.mark.parametrize("given", ["null", "open pipe", "y", "blank line"])
def test_init_without_a_terminal_keeps_existing_github_files(tmp_path: Path, given: str) -> None:
    github = tmp_path / ".github"
    (github / "workflows").mkdir(parents=True)
    kept = {github / "workflows/keepsail.yml": "mine\n",
            github / "pull_request_template.md": "## Mine\n"}
    for path, text in kept.items():
        path.write_text(text, encoding="utf-8")
    program = (
        "import keepsail.cli.init as m; "
        "m.check_gh = m.enable_repo_merge_settings = lambda *a, **k: None; "
        "from keepsail.cli import main; main()")
    out, err = tmp_path / "out", tmp_path / "err"
    with out.open("wb") as stdout, err.open("wb") as stderr:
        process = subprocess.Popen(
            [sys.executable, "-c", program, "--workspace", str(tmp_path), "init", "--no-agent",
             "--setup-github"], stdout=stdout, stderr=stderr, env=plain_env(),
            stdin=subprocess.DEVNULL if given == "null" else subprocess.PIPE)
        try:
            if process.stdin is not None and given != "open pipe":
                process.stdin.write({"y": b"y\ny\n", "blank line": b"\n\n"}[given])
                process.stdin.flush()
            code = process.wait(timeout=120)  # the pipe stays open meanwhile
        finally:
            process.kill()
            if process.stdin is not None:
                process.stdin.close()
    assert code == 0, out.read_bytes() + err.read_bytes()
    assert {path: path.read_text(encoding="utf-8") for path in kept} == kept
    assert err.read_bytes().count(b"(non-interactive)") == 2
    assert b"?" not in out.read_bytes()


def _tree(root: Path) -> dict[str, bytes]:
    return {path.relative_to(root).as_posix(): path.read_bytes()
            for path in root.rglob("*") if path.is_file() and path.name != ".state.lock"}


@pytest.mark.parametrize("null_output", [False, True])
@pytest.mark.parametrize("command", ["recognize", "switch"])
def test_commands_needing_a_person_refuse_the_null_device(
        workspace: Path, command: str, null_output: bool) -> None:
    if command == "recognize":
        new_record(workspace, "d-one", "One rule.")
        shutil.copy(REPOSITORY / ".harness/knowledge-recognition.yaml", workspace / ".harness")
        for git in (["add", "-A"], ["commit", "-qm", "adopt the recognition policy"]):
            subprocess.run(["git", *git], cwd=workspace, check=True, capture_output=True)
        args = ["knowledge", "recognize", "d-one", "--decision", "ratify", "--by",
                "keepsail-product-owner", "--process", "keepsail-owner-knowledge", "--change",
                CHANGE]
        ok("--workspace", str(workspace), "change", "start", CHANGE)
        expected = b"interactive terminal"
    else:
        shutil.rmtree(workspace / ".harness/changes", ignore_errors=True)
        (workspace / ".harness/events.jsonl").write_text(
            event_line("open", "intent_declared"), encoding="utf-8")
        args = ["state", "switch", "--abandon-open"]
        expected = b"needs the owner at a terminal"
    before = _tree(workspace)
    done = subprocess.run(
        [sys.executable, "-c", "from keepsail.cli import main; main()", "--workspace",
         str(workspace), *args], stdin=subprocess.DEVNULL, env=plain_env(), timeout=120,
        stdout=subprocess.DEVNULL if null_output else subprocess.PIPE, stderr=subprocess.PIPE)
    assert done.returncode == 2, (done.stdout, done.stderr)
    assert expected in done.stderr
    assert _tree(workspace) == before


# --- output in legacy locales ----------------------------------------------------------

@pytest.mark.parametrize("encoding", LEGACY)
def test_commands_print_utf8_into_a_pipe(workspace: Path, encoding: str) -> None:
    new_record(workspace, "d-sample", SAMPLE, encoding)
    shown = ok("--workspace", str(workspace), "knowledge", "show", "d-sample", encoding=encoding)
    assert SAMPLE in shown.stdout.decode("utf-8")
    missing = run(encoding, "--workspace", str(workspace), "status", "没有✓")
    assert missing.returncode != 0
    assert "没有✓" in missing.stderr.decode("utf-8")


@pytest.mark.parametrize("encoding", LEGACY)
def test_the_hook_block_message_is_utf8(workspace: Path, encoding: str) -> None:
    ok("--workspace", str(workspace), "change", "start", CHANGE, encoding=encoding)
    blocked = run(encoding, "Edit", "src/x.py", target="keepsail.daemon.hook_entry:main",
                  cwd=workspace)
    assert blocked.returncode == 1, blocked.stderr
    assert "Stop and tell the human — run" in blocked.stderr.decode("utf-8")


# --- context handed to an agent ------------------------------------------------------

def _keepsail_program(directory: Path, body: str) -> str:
    """An executable the adapters can start instead of the installed `keepsail`."""
    directory.mkdir()
    script = directory / "entry.py"
    script.write_text(body, encoding="utf-8")
    if os.name == "nt":
        launcher = directory / "keepsail.cmd"
        launcher.write_text(f'@"{sys.executable}" -X utf8=0 "{script}" %*\n', encoding="utf-8")
    else:
        launcher = directory / "keepsail"
        launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" -X utf8=0 "{script}" "$@"\n',
                            encoding="utf-8")
        launcher.chmod(0o755)
    return str(launcher)


ADAPTERS = [(claude_code, claude_code.ClaudeCodeAdapter), (codex, codex.CodexAdapter)]


@pytest.mark.parametrize("encoding", LEGACY)
@pytest.mark.parametrize(("module", "adapter"), ADAPTERS)
def test_injected_context_survives_a_legacy_locale(
        workspace: Path, tmp_path: Path, monkeypatch, module, adapter, encoding: str) -> None:
    ok("--workspace", str(workspace), "change", "start", CHANGE)
    log = workspace / f".harness/changes/{CHANGE}/events.jsonl"
    log.write_text(log.read_text(encoding="utf-8")
                   + event_line(CHANGE, "plan_ready", payload={"scope": {"files": [SAMPLE]}}),
                   encoding="utf-8", newline="\n")
    for name in ("PYTHONIOENCODING", "PYTHONUTF8"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(workspace)
    monkeypatch.setattr(module, "_CLI_BINARY", _keepsail_program(
        tmp_path / "bin",
        f"import sys\nsys.argv[1:1] = [{encoding!r}, 'keepsail.cli:main']\n" + ENTRY))
    context = adapter().inject_context(CHANGE)
    assert SAMPLE in context
    assert context.splitlines() == ok(
        "change", "resume", CHANGE, cwd=workspace).stdout.decode("utf-8").splitlines()


@pytest.mark.parametrize(("module", "adapter"), ADAPTERS)
def test_undecodable_context_does_not_raise(
        tmp_path: Path, monkeypatch, module, adapter) -> None:
    monkeypatch.setattr(module, "_CLI_BINARY", _keepsail_program(
        tmp_path / "bin", "import sys; sys.stdout.buffer.write(b'before \\xff after')"))
    assert adapter().inject_context("x") == f"before {REPLACED} after"


# --- git and gh ------------------------------------------------------------------------

def test_the_pr_body_file_is_utf8(monkeypatch) -> None:
    seen: list[bytes] = []

    def fake(args: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        seen.append(Path(args[args.index("--body-file") + 1]).read_bytes())
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(subprocess, "run", fake)
    gh.edit_pr_body(7, SAMPLE)
    assert seen == [SAMPLE.encode("utf-8")]


def _every_program_prints(monkeypatch, output: bytes) -> None:
    real = subprocess.run
    argv = [sys.executable, "-c", f"import sys; sys.stdout.buffer.write({output!r})"]

    def fake(_args: list[str], **options: object) -> subprocess.CompletedProcess[str]:
        return real(argv, **options)

    monkeypatch.setattr(subprocess, "run", fake)


def test_undecodable_output_takes_each_callers_failure_path(tmp_path: Path, monkeypatch) -> None:
    from keepsail.cli.on_merge import _parse_merge_commit_branch
    from keepsail.core.identity import _git_config_email
    from keepsail.core.scope_match import GitScopeError, file_text_at_commit

    _every_program_prints(monkeypatch, b"\xff\xfe")
    assert _parse_merge_commit_branch(tmp_path, "HEAD") is None
    assert _git_config_email(tmp_path) is None
    with pytest.raises(GitScopeError):
        file_text_at_commit(tmp_path, "HEAD", "x")
    with pytest.raises(gh.GhError, match="non-UTF-8"):
        gh.view_pr(1, fields=["body"])
    with pytest.raises(gh.GhVersionTooOld):
        gh.check_gh()
    with pytest.raises(gh.GhError, match="non-JSON"):
        gh.enable_repo_merge_settings()
    assert gh.create_pr(base="a", head="b", title="t", body="b") == REPLACED * 2


def test_the_claude_version_is_read_from_output_with_undecodable_bytes(monkeypatch) -> None:
    # The suite replaces the probe by default; take the real one from a fresh module.
    spec = importlib.util.find_spec("keepsail.adapters.agent.claude_code")
    assert spec is not None and spec.loader is not None
    fresh = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, fresh)
    spec.loader.exec_module(fresh)
    _every_program_prints(monkeypatch, b"\xff 99.0.0 (Claude Code)")
    assert fresh.probe_claude_code_version(lambda _: "claude") == "99.0.0"
