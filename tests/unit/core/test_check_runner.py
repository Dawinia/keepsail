import json
import os
import shlex
import subprocess
import sys
import time

import pytest

from keepsail.core import check_runner, shell_runner
from keepsail.core.check_runner import (
    CheckFailure,
    CheckRun,
    bite_test,
    build_sandbox,
    has_runnable_check,
    run_executable_checks,
    run_one_check,
    select_changed,
)
from keepsail.core.decisions import Counterexample, Decision
from tests.git_names import SPECIAL_NAMES, commit_names


def _ratified(did, check):
    return Decision(id=did, status="ratified", check=check,
                    counterexample=Counterexample(path="src/x.py", content="bad"))


def test_select_changed_keeps_only_touched_anchors():
    decisions = [_ratified("d-a", "true"), _ratified("d-b", "true")]
    anchor_map = {"d-a": [("src/a.py", 1)], "d-b": [("src/b.py", 1)]}
    changed = {"src/a.py"}
    ids = {d.id for d in select_changed(decisions, anchor_map, changed)}
    assert ids == {"d-a"}


def test_run_executable_checks_flags_violation(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src/bad.py").write_text("pw = md5(user.password)\n", encoding="utf-8")
    decisions = [_ratified("d-pw", '! grep -rIn "md5(.*password" src/')]
    failures = run_executable_checks(tmp_path, decisions)
    assert [f.id for f in failures] == ["d-pw"]
    assert isinstance(failures[0], CheckFailure)


def test_run_executable_checks_clean_is_empty(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src/ok.py").write_text("clean = True\n", encoding="utf-8")
    decisions = [_ratified("d-pw", '! grep -rIn "md5(.*password" src/')]
    assert run_executable_checks(tmp_path, decisions) == []


def test_run_executable_checks_sorts_failures_by_id(tmp_path):
    (tmp_path / "src").mkdir()
    decisions = [_ratified("d-b", "false"), _ratified("d-a", "false")]  # both fail, reverse order
    failures = run_executable_checks(tmp_path, decisions)
    assert [f.id for f in failures] == ["d-a", "d-b"]


def test_only_ratified_tier1_run(tmp_path):
    proposed = Decision(id="d-p", status="proposed", check="false",
                        counterexample=Counterexample("src/x.py", "b"))
    tier3 = Decision(id="d-c", status="ratified", check=None)
    assert run_executable_checks(tmp_path, [proposed, tier3]) == []


def test_changed_files_none_on_non_git(tmp_path):
    from keepsail.core.check_runner import changed_files
    assert changed_files(tmp_path) is None


def test_zero_exit_is_satisfied(tmp_path):
    r = run_one_check("true", cwd=tmp_path)
    assert isinstance(r, CheckRun)
    assert r.satisfied is True and r.exit_code == 0


def test_nonzero_exit_is_not_satisfied(tmp_path):
    r = run_one_check("false", cwd=tmp_path)
    assert r.satisfied is False and r.exit_code != 0


def test_grep_runs_in_given_cwd(tmp_path):
    (tmp_path / "f.py").write_text("pw = md5(user.password)\n", encoding="utf-8")
    r = run_one_check('! grep -rIn "md5(.*password" .', cwd=tmp_path)
    assert r.satisfied is False


def test_timeout_is_not_satisfied(tmp_path):
    r = run_one_check("sleep 5", cwd=tmp_path, timeout=1)
    assert r.satisfied is False and "timeout" in r.detail.lower()


def test_non_utf8_output_is_not_satisfied(tmp_path):
    # a check emitting invalid UTF-8 must NOT raise -> fail-closed
    r = run_one_check(r"printf '\xff\xfe' >&2; exit 1", cwd=tmp_path)
    assert r.satisfied is False


def test_bad_cwd_is_not_satisfied(tmp_path):
    r = run_one_check("true", cwd=tmp_path / "nope")
    assert r.satisfied is False and r.exit_code == -1


def _wait_for(path, timeout=3.0):
    """Poll until `path` exists (bounded); return whether it appeared."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            return True
        time.sleep(0.02)
    return path.exists()


@pytest.mark.skipif(os.name != "posix", reason="process-group kill is POSIX-only")
def test_timeout_kills_process_group(tmp_path):
    # The backgrounded grandchild touches `spawned` immediately (handshake: it
    # really started, so the test can't pass vacuously), then would touch
    # `killed` after 1s. It inherits the stdout pipe so communicate() blocks
    # past the shell's exit — the exact orphan case. On timeout run_one_check
    # kills the WHOLE group, so the grandchild dies before its 1s `touch`.
    spawned = tmp_path / "spawned"
    killed = tmp_path / "killed"
    sq, kq = shlex.quote(str(spawned)), shlex.quote(str(killed))
    cmd = f"(touch {sq}; sleep 1; touch {kq}) & echo started"
    r = run_one_check(cmd, cwd=tmp_path, timeout=0.4)
    assert r.exit_code == -1
    assert _wait_for(spawned), "grandchild never started — test would be vacuous"
    time.sleep(1.3)  # wait past the grandchild's would-be second touch
    assert not killed.exists()


def test_detail_prefers_stderr_tail(tmp_path):
    r = run_one_check("echo out; echo err1 >&2; echo err2 >&2; exit 1", cwd=tmp_path)
    assert not r.satisfied and r.detail == "err2"


def test_detail_falls_back_to_stdout_tail(tmp_path):
    r = run_one_check("echo o1; echo o2; exit 1", cwd=tmp_path)
    assert r.detail == "o2"


def test_detail_empty_output_reports_exit_code(tmp_path):
    r = run_one_check("exit 7", cwd=tmp_path)
    assert not r.satisfied and r.exit_code == 7 and r.detail == "exited 7"


def test_timeout_message_text(tmp_path):
    r = run_one_check("sleep 5", cwd=tmp_path, timeout=1)
    assert r.detail == "timeout after 1s"


def test_bad_cwd_message_text(tmp_path):
    r = run_one_check("true", cwd=tmp_path / "nope")
    assert r.detail.startswith("could not run: ")


def test_check_env_is_scrubbed_of_harness_knobs(tmp_path, monkeypatch):
    # A check runs against scrubbed_environ() on every path (authoring hook,
    # CI decision check, ratify bite_test), so an exported KEEPSAIL_* knob
    # never leaks in and the authoring-time verdict matches the merge gate.
    monkeypatch.setenv("KEEPSAIL_CHECK_PROBE", "1")
    run = run_one_check('test -z "$KEEPSAIL_CHECK_PROBE"', cwd=tmp_path)
    assert run.satisfied


def test_check_env_prepends_repository_toolchain(tmp_path, monkeypatch):
    toolchain = tmp_path / ".venv" / ("Scripts" if os.name == "nt" else "bin")
    toolchain.mkdir(parents=True)
    monkeypatch.setenv("PATH", "ambient-path")
    captured = {}

    def fake_run_command(command, **kwargs):
        captured["env"] = kwargs["env"]
        return shell_runner.CommandResult(0, "", "", False, 0, None)

    monkeypatch.setattr(check_runner, "run_command", fake_run_command)
    run = run_one_check("true", cwd=tmp_path)

    assert run.satisfied
    assert captured["env"]["PATH"] == f"{toolchain}{os.pathsep}ambient-path"


@pytest.mark.parametrize(
    ("platform", "native_dir"),
    [("nt", "Scripts"), ("posix", "bin")],
)
def test_project_toolchain_prefers_native_directory(tmp_path, monkeypatch, platform, native_dir):
    scripts = tmp_path / ".venv" / "Scripts"
    bin_dir = tmp_path / ".venv" / "bin"
    scripts.mkdir(parents=True)
    bin_dir.mkdir()

    monkeypatch.setattr(check_runner.os, "name", platform)
    expected = tmp_path / ".venv" / native_dir
    assert check_runner._project_toolchain_dir(tmp_path) == expected


def test_missing_check_tool_fails_nonzero(tmp_path):
    run = run_one_check("keepsail_missing_tool_9f5d", cwd=tmp_path)
    assert run.satisfied is False
    assert run.exit_code != 0


def test_missing_grep_dependency_fails_closed(tmp_path, monkeypatch):
    real_which = shell_runner.shutil.which

    def missing_grep(name, path=None):
        if name == "grep":
            return None
        return real_which(name, path=path)

    monkeypatch.setattr(shell_runner.shutil, "which", missing_grep)
    run = run_one_check("! grep -rIn forbidden src/", cwd=tmp_path)
    assert run.satisfied is False
    assert run.exit_code == -1
    assert "grep" in run.detail


def test_has_runnable_check_true_for_ratified_with_check():
    assert has_runnable_check(Decision(id="d-x", status="ratified", check="! grep x src/")) is True


def test_has_runnable_check_false_when_not_ratified():
    assert has_runnable_check(Decision(id="d-x", status="proposed", check="! grep x src/")) is False


def test_has_runnable_check_false_when_no_check():
    assert has_runnable_check(Decision(id="d-x", status="ratified", check=None)) is False


def test_sandbox_copies_inscope_and_injects(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src/app.py").write_text("clean = True\n", encoding="utf-8")
    ce = Counterexample(path="src/auth/legacy.py", content="pw = md5(user.password)")
    with build_sandbox(tmp_path, ce) as sb:
        assert (sb / "src/app.py").read_text(encoding="utf-8") == "clean = True\n"   # copied
        assert (sb / "src/auth/legacy.py").read_text(encoding="utf-8") == (
            "pw = md5(user.password)\n")
    assert not sb.exists()        # cleaned up on context exit


@pytest.mark.skipif(os.name == "nt", reason="creating symlinks needs elevated Windows privileges")
def test_sandbox_skips_symlinks(tmp_path):
    import os
    import subprocess
    (tmp_path / "src").mkdir()
    (tmp_path / "src/app.py").write_text("ok\n", encoding="utf-8")
    (tmp_path / "realdir").mkdir()
    (tmp_path / "realdir/x.py").write_text("y\n", encoding="utf-8")
    os.symlink(tmp_path / "realdir", tmp_path / "src/linkdir")   # symlink-to-dir

    def sh(*a):
        return subprocess.run(["git", *a], cwd=tmp_path, capture_output=True, check=True)
    sh("init")
    sh("config", "user.email", "t@t")
    sh("config", "user.name", "t")
    sh("add", "-A")
    sh("commit", "-m", "x")
    ce = Counterexample(path="src/bad.py", content="bad")
    with build_sandbox(tmp_path, ce) as sb:           # must NOT raise
        assert (sb / "src/app.py").exists()
        assert not (sb / "src/linkdir").exists()      # symlink skipped


def test_sandbox_excludes_dot_dirs(tmp_path):
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv/x.py").write_text("junk\n", encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src/app.py").write_text("ok\n", encoding="utf-8")
    ce = Counterexample(path="src/bad.py", content="bad")
    with build_sandbox(tmp_path, ce) as sb:
        assert not (sb / ".venv").exists()


def test_sandbox_excludes_docs_via_exclude_glob(tmp_path):
    import subprocess

    def sh(*a):
        return subprocess.run(["git", *a], cwd=tmp_path, capture_output=True, check=True)

    (tmp_path / "src").mkdir()
    (tmp_path / "src/app.py").write_text("ok\n", encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/foo.md").write_text("```counterexample\nbad\n```\n", encoding="utf-8")
    sh("init")
    sh("config", "user.email", "t@t")
    sh("config", "user.name", "t")
    sh("add", "-A")
    sh("commit", "-m", "x")
    ce = Counterexample(path="src/bad.py", content="bad")
    with build_sandbox(tmp_path, ce) as sb:
        assert (sb / "src/app.py").exists()          # in-scope copied
        assert not (sb / "docs/foo.md").exists()     # excluded by docs/** glob (the linchpin)


CHECK = '! grep -rIn "md5(.*password" src/'
CE = Counterexample(path="src/auth/legacy.py", content="pw = md5(user.password)")


def _clean_repo(root):
    (root / "src").mkdir()
    (root / "src/app.py").write_text("clean = True\n", encoding="utf-8")


def test_bite_test_accepts_a_real_check(tmp_path):
    _clean_repo(tmp_path)
    v = bite_test(tmp_path, CHECK, CE)
    assert v.ok is True
    assert v.pass_side.satisfied is True      # clean code passes
    assert v.bite_side.satisfied is False     # counterexample makes it fail


def test_bite_test_rejects_hollow_check(tmp_path):
    _clean_repo(tmp_path)
    v = bite_test(tmp_path, "true", CE)       # always-passing -> never bites
    assert v.ok is False and "did not bite" in v.reason


def test_bite_test_rejects_check_failing_on_clean_code(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src/app.py").write_text("ok\n", encoding="utf-8")
    v = bite_test(tmp_path, "false", CE)
    assert v.ok is False and "current code" in v.reason


def test_bite_test_detects_pollution(tmp_path):
    _clean_repo(tmp_path)
    (tmp_path / "docs/knowledge").mkdir(parents=True)
    (tmp_path / "docs/knowledge/d-pw.md").write_text(
        "```counterexample\npw = md5(user.password)\n```\n",
        encoding="utf-8",
    )
    wide = '! grep -rIn "md5(.*password" .'   # scans docs/ too
    v = bite_test(tmp_path, wide, CE)
    assert v.ok is False and "current code" in v.reason   # pass side fails on real tree


def _anchored_repo(root, name, mode, quotepath):
    """A ratified record whose check NAME now violates; MODE says how Git knows the change."""
    from keepsail.core.decisions import compute_body_hash, write_decision

    def git(*args):
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)

    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    if quotepath is not None:
        git("config", "core.quotepath", quotepath)
    (root / ".harness").mkdir()
    (root / "src").mkdir()
    record = _ratified("d-banned", None)
    record.body = ("No banned call.\n\n```check\n! grep -rn 'banned(' src\n```\n\n"
                   "```counterexample path=src/x.py\nbanned(1)\n```")
    record.authority, record.applies_to, record.source = "constraint", {"global": True}, ["t"]
    record.ratified_text_hash = compute_body_hash(record.body)
    record.ratified_by, record.ratified_at = "owner", "2026-12-01T00:00:00Z"
    record.path = root / "docs/knowledge/d-banned.md"
    write_decision(record)
    if mode == "tracked":
        (root / name).write_text("# @knowledge:d-banned\nx = 1\n", encoding="utf-8")
    git("add", "-A")
    git("commit", "-qm", "base")
    (root / name).write_text("# @knowledge:d-banned\nbanned(1)\n", encoding="utf-8")
    if mode == "staged":
        git("add", "-A")


@pytest.mark.parametrize("mode", ["tracked", "staged"])
@pytest.mark.parametrize("name", ["src/plain.py", "src/存储.py", "src/a€.py"])
@pytest.mark.parametrize("quotepath", [None, "false"])
def test_check_changed_reports_what_the_full_check_reports(tmp_path, name, mode, quotepath):
    """In a process of its own without UTF-8 mode: on Windows the system code page then
    decides how text-mode output is read."""
    _anchored_repo(tmp_path, name, mode, quotepath)
    env = {k: v for k, v in os.environ.items() if k != "PYTHONIOENCODING"} | {"PYTHONUTF8": "0"}
    for extra in ([], ["--changed"]):
        done = subprocess.run(
            [sys.executable, "-c", "from keepsail.cli import main; main()", "--workspace",
             str(tmp_path), "--json", "knowledge", "check", *extra],
            cwd=tmp_path, env=env, capture_output=True)
        assert done.returncode == 2, done.stderr.decode("utf-8", errors="replace")
        failures = json.loads(done.stdout)["data"]["check_failures"]
        assert [f["id"] for f in failures] == ["d-banned"], extra


@pytest.mark.parametrize("quotepath", [None, "true", "false"])
def test_changed_files_are_named_exactly(tmp_path, quotepath):
    from keepsail.core.check_runner import changed_files

    names = {"存储.py", "é f.py"}
    if os.name != "nt":
        names |= set(SPECIAL_NAMES)
    _anchored_repo(tmp_path, "src/已有.py", "tracked", quotepath)
    for name in names:
        (tmp_path / name).write_text("x\n", encoding="utf-8")
    assert changed_files(tmp_path) == names | {"src/已有.py"}  # untracked and modified
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True, capture_output=True)
    assert changed_files(tmp_path) == names | {"src/已有.py"}


@pytest.mark.parametrize("quotepath", [None, "false"])
def test_changed_files_names_what_the_file_system_may_not_hold(tmp_path, quotepath):
    """Tracked files missing from the worktree are changes too, so every name can be tested
    on every platform."""
    from keepsail.core.check_runner import changed_files

    _anchored_repo(tmp_path, "src/plain.py", "tracked", quotepath)
    head = commit_names(tmp_path, [name.encode("utf-8") for name in SPECIAL_NAMES])
    for args in (["config", "core.protectNTFS", "false"], ["update-ref", "HEAD", head],
                 ["read-tree", head]):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)
    assert changed_files(tmp_path) == {*SPECIAL_NAMES, "src/plain.py"}


def test_knowledge_check_does_not_pass_over_a_tracked_name_that_is_not_utf8(tmp_path):
    from click.testing import CliRunner

    from keepsail.cli import main

    _anchored_repo(tmp_path, "src/plain.py", "tracked", None)
    (tmp_path / "src/plain.py").write_text("# @knowledge:d-banned\nx = 1\n", encoding="utf-8")
    check = ["--workspace", str(tmp_path), "knowledge", "check"]
    assert CliRunner().invoke(main, check).exit_code == 0
    head = commit_names(tmp_path, [b"bad\xff.txt"])
    for args in (["config", "core.protectNTFS", "false"], ["read-tree", head]):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)
    for command in (check, [*check, "--changed"], [*check[:2], "doc", "refs"]):
        refused = CliRunner().invoke(main, command)
        assert refused.exit_code != 0
        assert isinstance(refused.exception, SystemExit), refused.exception
        assert "bad\\xff.txt" in refused.stderr
