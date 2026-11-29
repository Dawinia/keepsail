"""Tests for the reference ClaudeCodeAdapter (adapter-architecture §3.5).

Covers the concrete Claude Code adapter contract:
- `detect` — feature-file check (`.claude/` is a dir).
- `install_hooks` — resolves BOTH the `keepsail-hook` (PreToolUse) and
  `keepsail` (SessionStart) binaries via `shutil.which`, registers a
  PreToolUse + a SessionStart hook into `.claude/settings.local.json` (merge,
  no `.sh`), raises on a missing binary BEFORE any write, idempotent, and rolls
  back the settings.local.json snapshot if a merge fails mid-install.
- `inject_context` — delegates to `keepsail change resume <id>`, returns
  stdout, tolerates empty / non-zero results without crashing.
- `agents_md_subsection` — returns a marker-wrapped static markdown block.

`install_hooks` tests use real file I/O via `tmp_path` and monkeypatch only the
PATH-resolution (`shutil.which`) seam; `inject_context` monkeypatches
`subprocess.run` so the test never shells out to a real CLI.
"""

from __future__ import annotations

import glob
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from keepsail.adapters.agent.claude_code import ClaudeCodeAdapter
from tests.conftest import hook_argv

# These tests use POSIX-style fake executable paths; the Windows `.exe` rule and
# transport are covered in tests/unit/adapters/test_hook_invocation.py and below.
pytestmark = pytest.mark.usefixtures("posix_hook_target")

_RESOLVED = "/abs/bin/keepsail-hook"
_EXPECTED_COMMAND = f"{_RESOLVED} --agent claude-code"
_MATCHER = "Edit|Write|MultiEdit|NotebookEdit"

# `keepsail` (the CLI binary) resolves to a distinct abs path; the
# SessionStart hook invokes `<abs keepsail> change resume` (no slug).
_RESOLVED_CLI = "/abs/bin/keepsail"
_EXPECTED_SESSION_COMMAND = f"{_RESOLVED_CLI} change resume"


def test_context_opt_in_is_one_transaction_and_survives_reinstall(tmp_path):
    from keepsail.adapters.agent._settings_merge import apply_settings_merge_plan

    path = tmp_path / ".claude/settings.local.json"
    path.parent.mkdir()
    original = {"custom": "preserve", "hooks": {
        "SessionStart": [{"hooks": [{"type": "command", "command": "user-start"}]},
                         {"hooks": [{"type": "command", "command": "old-keepsail change resume"}]}],
        "PostToolUse": [{"matcher": "Bash", "hooks": [
            {"type": "command", "command": "user-after"},
        ]}],
    }}
    path.write_text(json.dumps(original), encoding="utf-8")
    adapter = ClaudeCodeAdapter()
    adapter.knowledge_context = True
    plan = adapter.plan_hook_install(tmp_path, hook_executable="/env space/keepsail-hook",
                                     cli_executable="/env space/keepsail")
    desired = json.loads(plan.desired_bytes)
    assert desired["custom"] == "preserve"
    commands = _session_commands(desired)
    assert "user-start" in commands
    assert sum("--event session-start" in command for command in commands) == 1
    # `old-keepsail` is not a keepsail executable, so its hook is the user's and stays;
    # keepsail's own `change resume` handler is replaced by the context handler.
    assert [c for c in commands if "change resume" in c] == ["old-keepsail change resume"]
    assert "UserPromptSubmit" in desired["hooks"]
    assert len(desired["hooks"]["PostToolUse"]) == 2
    apply_settings_merge_plan(plan)
    repeated = ClaudeCodeAdapter().plan_hook_install(
        tmp_path, hook_executable="/env space/keepsail-hook", cli_executable="/env space/keepsail",
    )
    assert not repeated.changed
    current = json.loads(path.read_text(encoding="utf-8"))
    current["user_added_later"] = {"preserve": True}
    path.write_text(json.dumps(current), encoding="utf-8")
    adapter.on_uninstall(tmp_path)
    assert json.loads(path.read_text(encoding="utf-8"))["user_added_later"] == {"preserve": True}
    adapter.knowledge_context = False
    disabled = adapter.plan_hook_install(tmp_path, hook_executable="/env space/keepsail-hook",
                                         cli_executable="/env space/keepsail")
    restored = json.loads(disabled.desired_bytes)
    assert restored["hooks"]["PostToolUse"] == original["hooks"]["PostToolUse"]
    assert "UserPromptSubmit" not in restored["hooks"]


def test_permission_prose_does_not_opt_in_to_context(tmp_path):
    path = tmp_path / ".claude/settings.local.json"
    path.parent.mkdir()
    path.write_text(json.dumps({
        "permissions": {"allow": [
            "Bash(keepsail-hook --agent claude-code --event session-start *)",
        ]},
        "hooks": {"SessionStart": [{"hooks": [
            {"type": "command", "command": 'echo "user-owned'},
        ]}]},
    }), encoding="utf-8")
    planned = ClaudeCodeAdapter().plan_hook_install(
        tmp_path, hook_executable="/env/keepsail-hook", cli_executable="/env/keepsail",
    )
    settings = json.loads(planned.desired_bytes)
    assert _commands(settings) == ["/env/keepsail-hook --agent claude-code"]
    assert "PostToolUse" not in settings["hooks"]


def _which_both(name: str) -> str | None:
    """Resolve both binaries install_hooks needs (PreToolUse + SessionStart)."""
    return {
        "keepsail-hook": _RESOLVED,
        "keepsail": _RESOLVED_CLI,
    }.get(name)


def _session_commands(settings: dict[str, object]) -> list[str]:
    hooks = settings["hooks"]
    assert isinstance(hooks, dict)
    entries = hooks["SessionStart"]
    assert isinstance(entries, list)
    out: list[str] = []
    for entry in entries:
        for hook in entry.get("hooks", []):  # type: ignore[union-attr]
            out.append(hook_argv(hook))
    return out


_CANONICAL_CAPABILITY_KEYS = {
    "pre_tool_use_hook",
    "post_tool_use_hook",
    "session_start_hook",
    "session_end_hook",
    "pre_commit_hook",
    "rules_file_injection",
    "mcp_server",
    "subprocess_execution",
    "turn_end_feedback_hook",
}


def _commands(settings: dict[str, object]) -> list[str]:
    hooks = settings["hooks"]
    assert isinstance(hooks, dict)
    entries = hooks["PreToolUse"]
    assert isinstance(entries, list)
    out: list[str] = []
    for entry in entries:
        for hook in entry.get("hooks", []):  # type: ignore[union-attr]
            out.append(hook_argv(hook))
    return out


def test_name_and_version() -> None:
    adapter = ClaudeCodeAdapter()
    assert adapter.name == "claude-code"
    assert adapter.version == "0.1.0"


def test_capabilities_match_spec() -> None:
    adapter = ClaudeCodeAdapter()
    assert set(adapter.capabilities) == _CANONICAL_CAPABILITY_KEYS
    assert adapter.capabilities == {
        "pre_tool_use_hook": True,
        "post_tool_use_hook": True,
        "session_start_hook": True,
        "session_end_hook": False,
        "pre_commit_hook": False,
        "rules_file_injection": True,
        "mcp_server": True,
        "subprocess_execution": True,
        "turn_end_feedback_hook": True,
    }


def test_detect_false_without_claude_dir(tmp_path: Path) -> None:
    assert ClaudeCodeAdapter().detect(tmp_path) is False


def test_detect_true_with_claude_dir(tmp_path: Path) -> None:
    (tmp_path / ".claude").mkdir()
    assert ClaudeCodeAdapter().detect(tmp_path) is True


def test_install_hooks_writes_settings_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "keepsail.adapters.agent.claude_code.shutil.which",
        _which_both,
    )
    ClaudeCodeAdapter().install_hooks(tmp_path)

    settings_path = tmp_path / ".claude" / "settings.local.json"
    assert settings_path.exists()
    settings = json.loads(settings_path.read_text())
    cmds = _commands(settings)
    assert cmds == [_EXPECTED_COMMAND]
    # SessionStart IS wired (Task 8): `<abs keepsail> change resume`.
    assert _session_commands(settings) == [_EXPECTED_SESSION_COMMAND]
    # SessionStart entry carries no tool matcher (fires on all session sources).
    assert "matcher" not in settings["hooks"]["SessionStart"][0]
    # The PreToolUse matcher comes from the merge util's canonical set.
    assert settings["hooks"]["PreToolUse"][0]["matcher"] == _MATCHER
    # No `.sh` script is written anywhere.
    assert glob.glob(str(tmp_path / "**" / "*.sh"), recursive=True) == []


def test_install_hooks_missing_hook_binary_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "keepsail.adapters.agent.claude_code.shutil.which",
        lambda _name: None,
    )
    with pytest.raises(RuntimeError, match="keepsail-hook"):
        ClaudeCodeAdapter().install_hooks(tmp_path)
    # Nothing written before the abort.
    assert not (tmp_path / ".claude" / "settings.local.json").exists()


def test_install_hooks_missing_cli_binary_raises_before_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`keepsail-hook` resolves but `keepsail` (CLI) does not → abort
    BEFORE writing either hook (both binaries resolved up front)."""
    monkeypatch.setattr(
        "keepsail.adapters.agent.claude_code.shutil.which",
        lambda name: _RESOLVED if name == "keepsail-hook" else None,
    )
    with pytest.raises(RuntimeError, match="keepsail"):
        ClaudeCodeAdapter().install_hooks(tmp_path)
    assert not (tmp_path / ".claude" / "settings.local.json").exists()


def test_install_hooks_idempotent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "keepsail.adapters.agent.claude_code.shutil.which",
        _which_both,
    )
    adapter = ClaudeCodeAdapter()
    adapter.install_hooks(tmp_path)
    adapter.install_hooks(tmp_path)

    settings = json.loads((tmp_path / ".claude" / "settings.local.json").read_text())
    assert _commands(settings).count(_EXPECTED_COMMAND) == 1
    assert _session_commands(settings).count(_EXPECTED_SESSION_COMMAND) == 1


def test_install_hooks_preserves_existing_file_when_atomic_apply_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If the SECOND merge raises mid-install, settings.local.json is restored to
    its exact pre-install state (snapshot rollback), not left half-written.

    Both binaries resolve (so we get past the up-front check). We force the
    SessionStart merge to raise; the PreToolUse merge has already mutated the
    file by then. Rollback must rewrite the original pre-install bytes.
    """
    settings_path = tmp_path / ".claude" / "settings.local.json"
    settings_path.parent.mkdir(parents=True)
    pristine = json.dumps({"model": "claude-opus", "hooks": {}}, indent=2) + "\n"
    settings_path.write_text(pristine)

    monkeypatch.setattr(
        "keepsail.adapters.agent.claude_code.shutil.which",
        _which_both,
    )

    def boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("simulated atomic apply failure")

    monkeypatch.setattr(
        "keepsail.adapters.agent.claude_code.apply_settings_merge_plan",
        boom,
    )

    with pytest.raises(RuntimeError, match="simulated atomic apply"):
        ClaudeCodeAdapter().install_hooks(tmp_path)

    # Snapshot restored: byte-identical to the pre-install file.
    assert settings_path.read_text() == pristine


def test_install_hooks_preserves_absence_when_atomic_apply_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If settings.local.json did not exist pre-install and a merge fails, rollback
    DELETES the file (restores the 'absent' snapshot)."""
    settings_path = tmp_path / ".claude" / "settings.local.json"
    assert not settings_path.exists()

    monkeypatch.setattr(
        "keepsail.adapters.agent.claude_code.shutil.which",
        _which_both,
    )

    def boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("simulated atomic apply failure")

    monkeypatch.setattr(
        "keepsail.adapters.agent.claude_code.apply_settings_merge_plan",
        boom,
    )

    with pytest.raises(RuntimeError, match="simulated atomic apply"):
        ClaudeCodeAdapter().install_hooks(tmp_path)

    assert not settings_path.exists()


def test_inject_context_returns_stdout(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        captured["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, stdout="# change my-slug\n", stderr="")

    monkeypatch.setattr("keepsail.adapters.agent.claude_code.subprocess.run", fake_run)
    out = ClaudeCodeAdapter().inject_context("my-slug")
    assert out == "# change my-slug\n"
    assert captured["cmd"] == [
        "keepsail",
        "change",
        "resume",
        "my-slug",
    ]


def test_inject_context_empty_result_returns_empty_string(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        # Non-zero exit + empty stdout (e.g. unknown slug) must not crash.
        return subprocess.CompletedProcess(cmd, 2, stdout="", stderr="boom")

    monkeypatch.setattr("keepsail.adapters.agent.claude_code.subprocess.run", fake_run)
    assert ClaudeCodeAdapter().inject_context("nope") == ""


def test_agents_md_subsection_has_markers() -> None:
    block = ClaudeCodeAdapter().agents_md_subsection()
    assert isinstance(block, str)
    assert "<!-- keepsail agent: claude-code -->" in block
    assert "<!-- /keepsail agent: claude-code -->" in block
    # Mentions the gate behaviour + recovery path per spec §3.5.
    assert "PreToolUse" in block
    assert "keepsail status" in block


def test_agents_md_subsection_teaches_compiled_review_contract() -> None:
    block = " ".join(ClaudeCodeAdapter().agents_md_subsection().split()).lower()
    assert "does not start, spawn, or host reviewers" in block
    assert "review import" in block
    assert "outside keepsail" in block
    assert "do not edit while an external review is pending" in block
    assert "a skipped review is disclosure" in block
    assert "approved commitments change or explicit restrictions are relaxed" in block
    assert "never widens the target" in block


def test_agents_md_subsection_has_review_protocol() -> None:
    block = ClaudeCodeAdapter().agents_md_subsection()
    assert ".harness/review-governance.yaml" in block
    assert ".harness/review-profiles.local.yaml" in block
    assert "explicit model" in block
    assert "original evidence" not in block
    assert "copy review transcripts" in block
    assert "repo-relative path" in block
    assert "supporting context" in block


def test_agents_md_subsection_frames_kill_switch_as_human_only() -> None:
    # The agent-facing subsection must NOT teach the kill switch as an escape
    # hatch. It is a human-only emergency override; the agent must stop and
    # surface the block to the human instead of bypassing the gate.
    block = ClaudeCodeAdapter().agents_md_subsection()
    assert "gate-disabled" not in block
    assert "Escape hatch" not in block
    assert "human-only" in block
    assert "surface" in block.lower()


def test_on_uninstall_restores_earliest_pristine_backup(tmp_path: Path) -> None:
    """install_hooks runs THREE merges → THREE backups on a pre-existing file.

    The EARLIEST (lowest ts) backup is the truly pristine file; the later ones
    already contains our PreToolUse entry. Uninstall must restore the earliest
    so BOTH of our hooks are removed — restoring the newest would leave the
    PreToolUse hook behind.
    """
    settings_path = tmp_path / ".claude" / "settings.local.json"
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(json.dumps({"hooks": {"PreToolUse": ["mutated"]}}))
    pristine = {"model": "claude-opus", "hooks": {}}
    # ts=100: pristine (1st merge's backup). ts=200: pristine + our PreToolUse
    # (2nd merge's backup). The earliest (100) must win.
    settings_path.with_name("settings.local.json.keepsail-backup.100").write_text(
        json.dumps(pristine)
    )
    settings_path.with_name("settings.local.json.keepsail-backup.200").write_text(
        json.dumps(
            {
                "model": "claude-opus",
                "hooks": {"PreToolUse": ["ours"]},
            }
        )
    )

    ClaudeCodeAdapter().on_uninstall(tmp_path)

    assert json.loads(settings_path.read_text()) == pristine


def test_install_then_uninstall_round_trip_restores_pristine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End-to-end: install BOTH hooks on a pre-existing file, then uninstall —
    the file is restored to its exact pristine pre-install content."""
    monkeypatch.setattr(
        "keepsail.adapters.agent.claude_code.shutil.which",
        _which_both,
    )
    settings_path = tmp_path / ".claude" / "settings.local.json"
    settings_path.parent.mkdir(parents=True)
    pristine_bytes = b'{ "model": "claude-opus", "permissions": {"allow": ["Bash(ls:*)"]} }\n\n'
    settings_path.write_bytes(pristine_bytes)

    adapter = ClaudeCodeAdapter()
    adapter.install_hooks(tmp_path)
    # Sanity: both hooks present after install.
    settings = json.loads(settings_path.read_text())
    assert _commands(settings) == [_EXPECTED_COMMAND]
    assert _session_commands(settings) == [_EXPECTED_SESSION_COMMAND]

    adapter.on_uninstall(tmp_path)

    assert settings_path.read_bytes() == pristine_bytes


def test_on_uninstall_no_backup_is_noop(tmp_path: Path) -> None:
    settings_path = tmp_path / ".claude" / "settings.local.json"
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(json.dumps({"model": "keep"}))

    # No backup files present — best-effort uninstall must leave the file as-is.
    ClaudeCodeAdapter().on_uninstall(tmp_path)

    assert json.loads(settings_path.read_text()) == {"model": "keep"}


def test_claude_adapter_install_detail_strings():
    from keepsail.adapters.agent.claude_code import ClaudeCodeAdapter

    a = ClaudeCodeAdapter()
    assert a.local_config_relpath() == ".claude/settings.local.json"
    detail = a.installed_detail()
    assert "PreToolUse" in detail and "Stop" in detail
    assert ".claude/settings.local.json" in detail


def test_agents_md_subsection_does_not_teach_kill_switch():
    sub = ClaudeCodeAdapter().agents_md_subsection()
    assert "gate-disabled" not in sub
    assert "surface" in sub.lower()
    assert "human" in sub.lower()
    # Generalized wording: keep the "don't work around the gate, surface to human"
    # norm without naming/pointing at the override file or a discrete "kill switch".
    assert "override file" not in sub.lower()
    assert "kill switch" not in sub.lower()
    flat = " ".join(sub.split()).lower()  # collapse line-wraps before phrase match
    assert "work around the gate" in flat


# --- authoring-time Stop feedback (2026-07-01) ---


def _stop_verdict():
    from keepsail.core.authoring_check import Verdict, Violation

    return Verdict(
        violations=[
            Violation(
                "d-core-is-base",
                "core is not allowed to import keepsail.sensors",
                "docs/decisions/d-core-is-base.md",
            )
        ]
    )


def test_claude_format_stop_feedback_blocks_with_reason():
    import json

    from keepsail.adapters.agent.claude_code import ClaudeCodeAdapter

    out = ClaudeCodeAdapter().format_stop_feedback(_stop_verdict())
    obj = json.loads(out)
    assert obj["decision"] == "block"
    assert "d-core-is-base" in obj["reason"]
    assert "keepsail.sensors" in obj["reason"]
    assert "docs/decisions/d-core-is-base.md" in obj["reason"]


def test_claude_format_stop_feedback_clean_is_empty():
    from keepsail.adapters.agent.claude_code import ClaudeCodeAdapter
    from keepsail.core.authoring_check import Verdict

    assert ClaudeCodeAdapter().format_stop_feedback(Verdict(violations=[])) == ""


def test_claude_stop_should_check_skips_continuation():
    a = ClaudeCodeAdapter()
    assert a.stop_should_check({"stop_hook_active": True}) is False  # continuation → skip
    assert a.stop_should_check({"stop_hook_active": False}) is True
    assert a.stop_should_check({}) is True


def _install_into(tmp_path, monkeypatch, pre_existing):
    import json

    import keepsail.adapters.agent.claude_code as cc
    from keepsail.adapters.agent.claude_code import ClaudeCodeAdapter

    monkeypatch.setattr(cc.shutil, "which", lambda n: f"/abs/{n}")
    (tmp_path / ".claude").mkdir()
    f = tmp_path / ".claude" / "settings.local.json"
    if pre_existing is not None:
        f.write_text(json.dumps(pre_existing))
    ClaudeCodeAdapter().install_hooks(tmp_path)
    return f


def test_install_registers_stop(tmp_path, monkeypatch):
    import json

    f = _install_into(tmp_path, monkeypatch, pre_existing=None)
    events = json.loads(f.read_text())["hooks"]
    assert "Stop" in events and "PreToolUse" in events
    assert any("--event stop" in hook_argv(h) for e in events["Stop"] for h in e["hooks"])


def test_uninstall_round_trip_removes_stop(tmp_path, monkeypatch):
    import json

    from keepsail.adapters.agent.claude_code import ClaudeCodeAdapter

    pristine = {"model": "x", "permissions": {}}
    f = _install_into(tmp_path, monkeypatch, pre_existing=pristine)
    assert "Stop" in json.loads(f.read_text())["hooks"]
    ClaudeCodeAdapter().on_uninstall(tmp_path)
    assert json.loads(f.read_text()) == pristine


def test_stop_advisory_has_no_self_authorized_bypass():
    # Regression lock (#51/#52): the advisory must NOT teach the agent a
    # self-authorized bypass; it directs legitimate exceptions to the human.
    import json

    from keepsail.adapters.agent.claude_code import ClaudeCodeAdapter

    reason = json.loads(ClaudeCodeAdapter().format_stop_feedback(_stop_verdict()))["reason"]
    low = reason.lower()
    assert "deliberate, disclosed exception, proceed" not in low
    assert "proceed on your own authority" in low  # explicitly forbidden
    assert "surface it to the human" in low


def test_fresh_install_uninstall_removes_managed_only_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(shutil, "which", lambda name: f"/abs/{name}")
    adapter = ClaudeCodeAdapter()
    adapter.install_hooks(tmp_path)
    path = tmp_path / ".claude" / "settings.local.json"
    assert path.exists()
    adapter.on_uninstall(tmp_path)
    assert not path.exists()


def test_claude_symlinked_config_directory_is_rejected_without_external_mutation(
    tmp_path: Path,
) -> None:
    external = tmp_path / "external-claude"
    external.mkdir()
    settings = external / "settings.local.json"
    original = b'{"theme":"keep"}\n'
    settings.write_bytes(original)
    link = tmp_path / ".claude"
    try:
        link.symlink_to(external, target_is_directory=True)
    except (NotImplementedError, OSError) as error:
        pytest.skip(f"symlinks unavailable: {error}")

    adapter = ClaudeCodeAdapter()
    with pytest.raises(ValueError, match=r"\.claude.*symlink"):
        adapter.plan_hook_install(
            tmp_path,
            hook_executable="/abs/keepsail-hook",
            cli_executable="/abs/keepsail",
        )
    with pytest.raises(ValueError, match=r"\.claude.*symlink"):
        adapter.on_uninstall(tmp_path)

    assert settings.read_bytes() == original
    assert sorted(path.name for path in external.iterdir()) == ["settings.local.json"]


def test_agents_md_subsection_does_not_offer_retired_reviewer_authorization() -> None:
    block = ClaudeCodeAdapter().agents_md_subsection()
    assert "review authorize" not in block
    assert "review begin" not in block
    assert "review import" in block


# --------------------------------------------------------------------------- host preflight
# The autouse conftest seam replaces `probe_claude_code_version`; these tests run the
# real function (bound at import, before any fixture) against faked `claude` runs.
from keepsail.adapters.agent import claude_code as _cc  # noqa: E402

_REAL_PROBE = _cc.probe_claude_code_version


def _fake_claude_run(monkeypatch: pytest.MonkeyPatch, *, stdout: str = "", returncode: int = 0,
                     error: BaseException | None = None) -> list[list[str]]:
    calls: list[list[str]] = []

    def run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        assert kwargs.get("timeout") == 5
        if error is not None:
            raise error
        return subprocess.CompletedProcess(cmd, returncode, stdout=stdout, stderr="")

    monkeypatch.setattr("keepsail.adapters.agent.claude_code.subprocess.run", run)
    return calls


def _lookup(name: str) -> str | None:
    paths = {"claude": "/opt/claude", "keepsail-hook": _RESOLVED, "keepsail": _RESOLVED_CLI}
    return paths.get(name)


@pytest.mark.parametrize("stdout", ["2.1.332 (Claude Code)", "2.2.0 (Claude Code)", "10.0.1"])
def test_probe_accepts_minimum_and_newer(monkeypatch: pytest.MonkeyPatch, stdout: str) -> None:
    calls = _fake_claude_run(monkeypatch, stdout=stdout + "\n")
    assert _REAL_PROBE(_lookup) == stdout.split()[0]
    assert calls == [["/opt/claude", "--version"]]


@pytest.mark.parametrize(("fake", "message"), [
    ({"stdout": "2.1.331 (Claude Code)"}, r"reports 2\.1\.331"),
    ({"stdout": "1.9.999"}, r"reports 1\.9\.999"),
    ({"stdout": "Claude Code, version unknown"}, "Could not read a version"),
    ({"stdout": "2.1.400", "returncode": 1}, "Could not read a version"),
    ({"error": subprocess.TimeoutExpired(["claude"], 5)}, "did not answer within 5s"),
    ({"error": OSError("Exec format error")}, "could not run"),
])
def test_probe_refuses_unusable_claude(
    monkeypatch: pytest.MonkeyPatch, fake: dict[str, object], message: str,
) -> None:
    _fake_claude_run(monkeypatch, **fake)  # type: ignore[arg-type]
    with pytest.raises(_cc.ClaudeCodeHostError, match=message) as error:
        _REAL_PROBE(_lookup)
    assert "2.1.332 or newer" in str(error.value)
    assert "--no-agent" in str(error.value)


def test_probe_refuses_missing_claude_without_running_anything(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _fake_claude_run(monkeypatch, stdout="2.1.332")
    with pytest.raises(_cc.ClaudeCodeHostError, match="not found on PATH"):
        _REAL_PROBE(lambda _name: None)
    assert calls == []


@pytest.mark.parametrize("pre_existing", [None, {"model": "keep"}])
def test_install_hooks_with_old_claude_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pre_existing: dict[str, str] | None,
) -> None:
    settings = tmp_path / ".claude" / "settings.local.json"
    if pre_existing is not None:
        settings.parent.mkdir()
        settings.write_text(json.dumps(pre_existing))
    original = settings.read_bytes() if settings.exists() else None
    monkeypatch.setattr(_cc, "probe_claude_code_version", _REAL_PROBE)
    monkeypatch.setattr("keepsail.adapters.agent.claude_code.shutil.which", _lookup)
    _fake_claude_run(monkeypatch, stdout="2.1.100 (Claude Code)")

    applied: list[object] = []
    monkeypatch.setattr(_cc, "apply_settings_merge_plan", applied.append)
    with pytest.raises(_cc.ClaudeCodeHostError, match=r"reports 2\.1\.100"):
        ClaudeCodeAdapter().install_hooks(tmp_path)
    assert applied == []
    assert (settings.read_bytes() if settings.exists() else None) == original
    if settings.parent.exists():
        assert list(settings.parent.glob("*.keepsail-backup.*")) == []


def test_install_hooks_at_minimum_reports_the_verified_cli_and_the_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(_cc, "probe_claude_code_version", _REAL_PROBE)
    monkeypatch.setattr("keepsail.adapters.agent.claude_code.shutil.which", _lookup)
    _fake_claude_run(monkeypatch, stdout="2.1.332 (Claude Code)")
    adapter = ClaudeCodeAdapter()
    adapter.install_hooks(tmp_path)
    assert (tmp_path / ".claude" / "settings.local.json").exists()
    detail = adapter.installed_detail()
    assert "verified Claude Code CLI 2.1.332" in detail
    assert "IDE extension, Desktop, cloud" in detail and "does not verify" in detail


def test_install_hooks_windows_non_exe_refuses_before_preflight_or_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ClaudeCodeAdapter, "target_os", "nt")
    monkeypatch.setattr("keepsail.adapters.agent.claude_code.shutil.which",
                        lambda name: rf"C:\k\{name}.cmd")
    probed: list[object] = []
    monkeypatch.setattr(_cc, "probe_claude_code_version", lambda *a: probed.append(a) or "2.1.332")
    with pytest.raises(RuntimeError, match=r"not a \.exe"):
        ClaudeCodeAdapter().install_hooks(tmp_path)
    assert probed == []
    assert not (tmp_path / ".claude" / "settings.local.json").exists()


def test_uninstall_needs_no_claude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("keepsail.adapters.agent.claude_code.shutil.which", _which_both)
    ClaudeCodeAdapter().install_hooks(tmp_path)

    def no_claude(*_args: object) -> str:
        raise AssertionError("uninstall must not check the Claude Code host")

    monkeypatch.setattr(_cc, "probe_claude_code_version", no_claude)
    ClaudeCodeAdapter().on_uninstall(tmp_path)
    assert not (tmp_path / ".claude" / "settings.local.json").exists()
