from __future__ import annotations

import dataclasses
import json
import os
import shlex
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from keepsail.core.events import Actor, Event
from keepsail.core.scope_match import covered_by_scope as _covered_by_scope
from keepsail.core.ulid import new_event_id
from keepsail.engineering.verification_config import (
    CheckSpec,
    Defaults,
    Execution,
    Layers,
    VerificationConfig,
)
from keepsail.sensors import Activity, WorkspaceContext
from keepsail.sensors.registry import get_builtin, list_builtins
from keepsail.sensors.verification_runner import (
    BASELINE_CHECK_IDS,
    CheckResult,
    CheckTask,
    VerificationRunner,
    _all_pass_must,
    _baseline_lifecycle_ordering,
    _baseline_scope_vs_plan,
    baseline_check_tasks,
    build_variables,
    collect_checks,
    collectable_check_ids,
    make_verification_event,
    run_check,
    run_checks,
    verify_data_block,
    write_summary_json,
)
from keepsail.store import changes
from keepsail.store.verification_results import RunArchive

# subprocess.run(env=...) REPLACES the environment, so any command resolved via
# PATH (sleep, ls, python …) needs PATH present. See run_check docstring.
# (`true`/`false` are shell builtins and need no PATH, but we keep PATH for the
# rest.)
_ENV: dict[str, str] = {"PATH": os.environ["PATH"]}


def test_progress_follows_real_parallel_execution(tmp_path: Path) -> None:
    started = threading.Event()
    release = threading.Event()
    notices: list[tuple[str, str]] = []

    def first() -> CheckResult:
        started.set()
        assert release.wait(5)
        return CheckResult("first", "fail", 1, 12, True, "first", None)

    def second() -> CheckResult:
        return run_check(
            _spec(check_id="second", command=[sys.executable, "-c", "import time; time.sleep(5)"],
                  timeout_seconds=1, capture="none"),
            workdir=tmp_path, env=dict(os.environ),
            archive_dir=RunArchive(tmp_path / "archive"), variables={},
        )

    def progress(task: CheckTask, result: CheckResult | None) -> None:
        notices.append((task.id, "started" if result is None else result.status))

    tasks = [CheckTask("first", True, first), CheckTask("second", True, second)]
    thread = threading.Thread(target=lambda: run_checks(
        tasks, mode="parallel", max_workers=1, fail_fast=False, progress=progress,
    ))
    thread.start()
    try:
        assert started.wait(5)
        assert notices == [("first", "started")]
    finally:
        release.set()
        thread.join(15)
    assert not thread.is_alive()
    assert notices == [("first", "started"), ("first", "fail"),
                       ("second", "started"), ("second", "timeout")]


def _spec(
    *,
    command: str | list[str],
    check_id: str = "c",
    must_pass: bool = True,
    timeout_seconds: int = 30,
    capture: str = "both",
    workdir: str = ".",
    env: dict[str, str] | None = None,
) -> CheckSpec:
    shell = "sh" if isinstance(command, str) else None
    return CheckSpec(
        id=check_id,
        command=command,
        must_pass=must_pass,
        timeout_seconds=timeout_seconds,
        capture=capture,
        workdir=workdir,
        env=env if env is not None else {},
        shell=shell,
    )


def test_pass_zero_exit(tmp_path: Path) -> None:
    res = run_check(
        _spec(command="true", capture="none"),
        workdir=tmp_path,
        env=_ENV,
        archive_dir=RunArchive(tmp_path / "arch"),
        variables={},
    )
    assert res.status == "pass"
    assert res.exit_code == 0
    assert res.must_pass is True


def test_fail_nonzero_exit(tmp_path: Path) -> None:
    res = run_check(
        _spec(command="false", capture="none", must_pass=False),
        workdir=tmp_path,
        env=_ENV,
        archive_dir=RunArchive(tmp_path / "arch"),
        variables={},
    )
    assert res.status == "fail"
    assert res.exit_code == 1
    assert res.must_pass is False


def test_timeout(tmp_path: Path) -> None:
    res = run_check(
        _spec(command="sleep 5", timeout_seconds=1, capture="both"),
        workdir=tmp_path,
        env=_ENV,
        archive_dir=RunArchive(tmp_path / "arch"),
        variables={},
    )
    assert res.status == "timeout"
    assert res.exit_code == -1
    assert res.must_pass is True
    # command is still populated on timeout; output_path is None (nothing archived).
    assert res.command == "sleep 5"
    assert res.output_path is None
    # No archive files written on timeout.
    assert not (tmp_path / "arch" / "c.stdout").exists()
    assert not (tmp_path / "arch" / "c.stderr").exists()


def _wait_for(path: Path, timeout: float = 3.0) -> bool:
    """Poll until `path` exists (bounded); return whether it appeared."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            return True
        time.sleep(0.02)
    return path.exists()


@pytest.mark.skipif(os.name != "posix", reason="process-group kill is POSIX-only")
def test_timeout_kills_process_group(tmp_path: Path) -> None:
    # The backgrounded grandchild touches `spawned` immediately (handshake: it
    # really started, so the test can't pass vacuously), then would touch
    # `killed` after 2s. It inherits the stdout pipe; on timeout run_check kills
    # the WHOLE group (via run_shell), so the grandchild dies before its 2s
    # touch (> the 1s timeout).
    spawned = tmp_path / "spawned"
    killed = tmp_path / "killed"
    sq, kq = shlex.quote(str(spawned)), shlex.quote(str(killed))
    cmd = f"(touch {sq}; sleep 2; touch {kq}) & echo started"
    t0 = time.monotonic()
    res = run_check(
        _spec(command=cmd, timeout_seconds=1),
        workdir=tmp_path,
        env=_ENV,
        archive_dir=RunArchive(tmp_path / "arch"),
        variables={},
    )
    assert time.monotonic() - t0 < 10  # bounded return, external clock
    assert res.status == "timeout"
    assert res.exit_code == -1
    assert res.output_path is None  # timeout stays the no-archive case
    assert _wait_for(spawned), "grandchild never started — test would be vacuous"
    time.sleep(2.3)  # wait past the grandchild's would-be second touch
    assert not killed.exists()


def test_spawn_failure_maps_to_spawn_error_not_crash(tmp_path: Path) -> None:
    # A bad workdir makes the shell fail to launch. This must map to a `fail`
    # result (not propagate OSError and crash `verify`), and flow through the
    # NORMAL capture matrix — only timeout is the no-archive exception.
    archive = tmp_path / "arch"
    res = run_check(
        _spec(command="true", capture="both"),
        workdir=tmp_path / "missing",
        env=_ENV,
        archive_dir=RunArchive(archive),
        variables={},
    )
    assert res.status == "spawn_error"
    assert res.exit_code == -1
    assert res.output_path == str(archive)  # capture="both" → archive dir
    assert (archive / "c.stdout").read_text(encoding="utf-8") == ""
    assert "could not run: " in (archive / "c.stderr").read_text(encoding="utf-8")


def test_invalid_utf8_output_is_replaced_not_raised(tmp_path: Path) -> None:
    archive = tmp_path / "arch"
    # octal escape: POSIX-portable (dash's printf prints `\xff` literally).
    res = run_check(
        _spec(command=r"printf '\377'", capture="stdout"),
        workdir=tmp_path,
        env=_ENV,
        archive_dir=RunArchive(archive),
        variables={},
    )
    assert res.status == "pass"
    assert "�" in (archive / "c.stdout").read_text(encoding="utf-8")


def test_capture_stdout_only(tmp_path: Path) -> None:
    archive = tmp_path / "arch"
    res = run_check(
        _spec(command="echo hello", capture="stdout"),
        workdir=tmp_path,
        env=_ENV,
        archive_dir=RunArchive(archive),
        variables={},
    )
    assert res.status == "pass"
    assert (archive / "c.stdout").read_text(encoding="utf-8") == "hello\n"
    assert not (archive / "c.stderr").exists()
    assert res.output_path == str(archive / "c.stdout")


def test_capture_stderr_only(tmp_path: Path) -> None:
    archive = tmp_path / "arch"
    res = run_check(
        _spec(command="echo oops 1>&2", capture="stderr"),
        workdir=tmp_path,
        env=_ENV,
        archive_dir=RunArchive(archive),
        variables={},
    )
    assert (archive / "c.stderr").read_text(encoding="utf-8") == "oops\n"
    assert not (archive / "c.stdout").exists()
    assert res.output_path == str(archive / "c.stderr")


def test_capture_both(tmp_path: Path) -> None:
    archive = tmp_path / "arch"
    res = run_check(
        _spec(command="echo out; echo err 1>&2", capture="both"),
        workdir=tmp_path,
        env=_ENV,
        archive_dir=RunArchive(archive),
        variables={},
    )
    assert (archive / "c.stdout").read_text(encoding="utf-8") == "out\n"
    assert (archive / "c.stderr").read_text(encoding="utf-8") == "err\n"
    assert res.output_path == str(archive)


def test_capture_none(tmp_path: Path) -> None:
    archive = tmp_path / "arch"
    res = run_check(
        _spec(command="echo hello", capture="none"),
        workdir=tmp_path,
        env=_ENV,
        archive_dir=RunArchive(archive),
        variables={},
    )
    assert res.status == "pass"
    assert not (archive / "c.stdout").exists()
    assert not (archive / "c.stderr").exists()
    assert res.output_path is None


def test_interpolation_applied(tmp_path: Path) -> None:
    archive = tmp_path / "arch"
    res = run_check(
        _spec(command="echo ${SLUG}", capture="stdout"),
        workdir=tmp_path,
        env=_ENV,
        archive_dir=RunArchive(archive),
        variables={"SLUG": "x"},
    )
    assert (archive / "c.stdout").read_text(encoding="utf-8") == "x\n"
    # command field holds the INTERPOLATED string actually run.
    assert res.command == "echo x"


def test_duration_ms_is_nonneg_int(tmp_path: Path) -> None:
    res = run_check(
        _spec(command="true", capture="none"),
        workdir=tmp_path,
        env=_ENV,
        archive_dir=RunArchive(tmp_path / "arch"),
        variables={},
    )
    assert isinstance(res.duration_ms, int)
    assert res.duration_ms >= 0


def test_command_field_holds_interpolated(tmp_path: Path) -> None:
    res = run_check(
        _spec(command="echo ${CHANGE_ID}", capture="none"),
        workdir=tmp_path,
        env=_ENV,
        archive_dir=RunArchive(tmp_path / "arch"),
        variables={"CHANGE_ID": "abc-123"},
    )
    assert res.command == "echo abc-123"


def test_workdir_is_used(tmp_path: Path) -> None:
    archive = tmp_path / "arch"
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "marker.txt").write_text("here", encoding="utf-8")
    res = run_check(
        _spec(command="ls", capture="stdout"),
        workdir=sub,
        env=_ENV,
        archive_dir=RunArchive(archive),
        variables={},
    )
    assert "marker.txt" in (archive / "c.stdout").read_text(encoding="utf-8")
    assert res.status == "pass"


def test_archive_dir_created_when_missing(tmp_path: Path) -> None:
    archive = tmp_path / "nested" / "deep" / "arch"
    assert not archive.exists()
    run_check(
        _spec(command="echo hi", capture="stdout"),
        workdir=tmp_path,
        env=_ENV,
        archive_dir=RunArchive(archive),
        variables={},
    )
    assert (archive / "c.stdout").exists()


def test_run_check_env_replaces_not_layers(tmp_path: Path) -> None:
    # ENV-REPLACEMENT contract: subprocess.run(env=...) REPLACES the child
    # environment, it does NOT layer on top of os.environ. A sentinel var that
    # lives in os.environ but is ABSENT from the passed `env` must be invisible
    # to the child. (We keep PATH in `env` so `echo` still resolves.)
    archive = tmp_path / "arch"
    sentinel = "KEEPSAIL_ENV_REPLACE_SENTINEL"
    os.environ[sentinel] = "leaked"
    try:
        # The f-string `${sentinel}` is a PYTHON field → expands to a bare,
        # UNBRACED `$KEEPSAIL_...` shell var. interpolate() only touches
        # BRACED `${NAME}` placeholders, so it leaves this untouched and the
        # SHELL expands it — which is exactly what we want to probe. printf %s
        # emits the value verbatim with no trailing newline (and, unlike
        # `echo -n`, behaves consistently across /bin/sh variants).
        res = run_check(
            _spec(command=f'printf "%s" "${sentinel}"', capture="stdout"),
            workdir=tmp_path,
            env={"PATH": os.environ["PATH"]},  # sentinel deliberately omitted
            archive_dir=RunArchive(archive),
            variables={},
        )
    finally:
        del os.environ[sentinel]
    assert res.status == "pass"
    # The sentinel expands to empty in the child → archived output is empty.
    assert (archive / "c.stdout").read_text(encoding="utf-8") == ""


def test_check_result_is_frozen() -> None:
    res = CheckResult(
        id="c",
        status="pass",
        exit_code=0,
        duration_ms=1,
        must_pass=True,
        command="echo hi",
        output_path=None,
    )
    with pytest.raises(dataclasses.FrozenInstanceError):
        res.status = "fail"  # type: ignore[misc]


# --------------------------------------------------------------------------- #
# Task 8.4 — runner / sensor
# --------------------------------------------------------------------------- #


def _config(
    *,
    checks: list[CheckSpec] | None = None,
    adapter_provided: list[CheckSpec] | None = None,
    layers: Layers | None = None,
    execution: Execution | None = None,
    defaults: Defaults | None = None,
) -> VerificationConfig:
    return VerificationConfig(
        layers=layers if layers is not None else Layers(),
        defaults=defaults if defaults is not None else Defaults(),
        execution=execution if execution is not None else Execution(),
        checks=checks if checks is not None else [],
        adapter_provided=adapter_provided if adapter_provided is not None else [],
    )


def _ctx(root: Path) -> WorkspaceContext:
    return WorkspaceContext(workspace_root=root, active_change_id=None)


def _result(check_id: str, status: str, *, must_pass: bool = True) -> CheckResult:
    return CheckResult(
        id=check_id,
        status=status,  # type: ignore[arg-type]
        exit_code=0 if status == "pass" else 1,
        duration_ms=1,
        must_pass=must_pass,
        command=f"echo {check_id}",
        output_path=None,
    )


# --- build_variables --------------------------------------------------------


def test_build_variables_aliases_and_empty_paths(tmp_path: Path) -> None:
    # No framework on the context → spec/plan paths empty (the None branch).
    v = build_variables("my-change", _ctx(tmp_path))
    assert v == {
        "SLUG": "my-change",
        "CHANGE_ID": "my-change",
        "SPEC_PATH": "",
        "PLAN_PATH": "",
    }


def test_build_variables_resolves_openspec_paths(tmp_path: Path) -> None:
    # HG-01: framework on context → ${SPEC_PATH}/${PLAN_PATH} resolve to real paths.
    ctx = WorkspaceContext(workspace_root=tmp_path, framework="openspec")
    v = build_variables("2026-06-02-x", ctx)
    base = tmp_path / "openspec" / "changes" / "2026-06-02-x"
    assert v["SPEC_PATH"] == str(base / "proposal.md")
    assert v["PLAN_PATH"] == str(base / "tasks.md")


def test_build_variables_empty_for_unknown_framework(tmp_path: Path) -> None:
    # Unknown framework name → no adapter → empty paths, no crash.
    ctx = WorkspaceContext(workspace_root=tmp_path, framework="nope-fw")
    v = build_variables("x", ctx)
    assert v["SPEC_PATH"] == "" and v["PLAN_PATH"] == ""


# --- collect_checks ---------------------------------------------------------


def test_collect_checks_baseline_layer_yields_two_baselines(tmp_path: Path) -> None:
    # Task 8.5: the baseline layer ships 2 in-process checks in fixed order.
    cfg = _config(layers=Layers(baseline=True, framework_adapter=False, user_checks=False))
    tasks = collect_checks(
        cfg,
        context=_ctx(tmp_path),
        archive=RunArchive(tmp_path / "a"),
        variables={"CHANGE_ID": "ch", "SLUG": "ch"},
        layer="baseline",
    )
    assert [t.id for t in tasks] == [
        "lifecycle-ordering",
        "scope-vs-plan-final",
    ]
    # No Change log → clean stream / no scope → all pass.
    by_id = {t.id: t for t in tasks}
    assert by_id["lifecycle-ordering"].must_pass is True
    assert by_id["scope-vs-plan-final"].must_pass is False


def test_collect_checks_includes_adapter_and_user_in_order(tmp_path: Path) -> None:
    # Baseline disabled here to isolate the adapter→user ordering of config checks.
    cfg = _config(
        layers=Layers(baseline=False),
        adapter_provided=[_spec(check_id="adapter-c", command="true")],
        checks=[_spec(check_id="user-c", command="true")],
    )
    tasks = collect_checks(
        cfg, context=_ctx(tmp_path), archive=RunArchive(tmp_path / "a"), variables={}
    )
    # adapter → user (baseline disabled).
    assert [t.id for t in tasks] == ["adapter-c", "user-c"]


def test_collect_checks_layer_filter_restricts_to_one_layer(tmp_path: Path) -> None:
    cfg = _config(
        adapter_provided=[_spec(check_id="adapter-c", command="true")],
        checks=[_spec(check_id="user-c", command="true")],
    )
    only_user = collect_checks(
        cfg, context=_ctx(tmp_path), archive=RunArchive(tmp_path / "a"), variables={}, layer="user"
    )
    assert [t.id for t in only_user] == ["user-c"]
    only_adapter = collect_checks(
        cfg, context=_ctx(tmp_path), archive=RunArchive(tmp_path / "a"), variables={},
        layer="adapter",
    )
    assert [t.id for t in only_adapter] == ["adapter-c"]


def test_collect_checks_enabled_flag_gates_layer(tmp_path: Path) -> None:
    # Baseline disabled so this focuses on the framework_adapter enable flag.
    cfg = _config(
        layers=Layers(baseline=False, framework_adapter=False, user_checks=True),
        adapter_provided=[_spec(check_id="adapter-c", command="true")],
        checks=[_spec(check_id="user-c", command="true")],
    )
    tasks = collect_checks(
        cfg, context=_ctx(tmp_path), archive=RunArchive(tmp_path / "a"), variables={}
    )
    # framework_adapter disabled → adapter check dropped; user check kept.
    assert [t.id for t in tasks] == ["user-c"]


def test_collect_checks_disabled_layer_named_explicitly_still_empty(tmp_path: Path) -> None:
    # `layer="adapter"` selects the adapter layer, but its enable flag is off.
    cfg = _config(
        layers=Layers(framework_adapter=False),
        adapter_provided=[_spec(check_id="adapter-c", command="true")],
    )
    tasks = collect_checks(
        cfg, context=_ctx(tmp_path), archive=RunArchive(tmp_path / "a"), variables={},
        layer="adapter",
    )
    assert tasks == []


def test_collect_checks_only_ids_filters_across_layers(tmp_path: Path) -> None:
    cfg = _config(
        adapter_provided=[_spec(check_id="a1", command="true")],
        checks=[
            _spec(check_id="u1", command="true"),
            _spec(check_id="u2", command="true"),
        ],
    )
    tasks = collect_checks(
        cfg,
        context=_ctx(tmp_path),
        archive=RunArchive(tmp_path / "a"),
        variables={},
        only_ids=["a1", "u2"],
    )
    assert [t.id for t in tasks] == ["a1", "u2"]


# --- collectable_check_ids (FIX 2) ------------------------------------------


def test_baseline_check_ids_is_the_two_baselines() -> None:
    assert set(BASELINE_CHECK_IDS) == {
        "lifecycle-ordering",
        "scope-vs-plan-final",
    }


def test_collectable_check_ids_all_layers() -> None:
    cfg = _config(
        adapter_provided=[_spec(check_id="a1", command="true")],
        checks=[_spec(check_id="u1", command="true")],
    )
    # baseline (2) + adapter (a1) + user (u1), all enabled.
    assert collectable_check_ids(cfg) == set(BASELINE_CHECK_IDS) | {"a1", "u1"}


def test_collectable_check_ids_respects_enable_flags() -> None:
    cfg = _config(
        layers=Layers(baseline=False, framework_adapter=False, user_checks=True),
        adapter_provided=[_spec(check_id="a1", command="true")],
        checks=[_spec(check_id="u1", command="true")],
    )
    # baseline + adapter disabled → only the user layer's ids are collectable.
    assert collectable_check_ids(cfg) == {"u1"}


def test_collectable_check_ids_layer_aware() -> None:
    cfg = _config(
        adapter_provided=[_spec(check_id="a1", command="true")],
        checks=[_spec(check_id="u1", command="true")],
    )
    # A baseline id is NOT collectable under --layer user.
    assert collectable_check_ids(cfg, layer="user") == {"u1"}
    assert "lifecycle-ordering" not in collectable_check_ids(cfg, layer="user")
    assert collectable_check_ids(cfg, layer="baseline") == set(BASELINE_CHECK_IDS)


def test_collect_checks_late_binding_closures_are_per_spec(tmp_path: Path) -> None:
    # Each task must run ITS OWN spec, not the loop's last one (late-binding trap).
    # Baseline disabled so the collected tasks are exactly the two config checks.
    archive = tmp_path / "arch"
    cfg = _config(
        layers=Layers(baseline=False),
        checks=[
            _spec(check_id="first", command="echo first", capture="stdout"),
            _spec(check_id="second", command="echo second", capture="stdout"),
        ],
        defaults=Defaults(env={}),
    )
    # The merged env (incl. PATH from os.environ) is built inside each task.
    tasks = collect_checks(
        cfg, context=_ctx(tmp_path), archive=RunArchive(archive), variables={}
    )
    results = {t.id: t.run() for t in tasks}
    assert (archive / "first.stdout").read_text(encoding="utf-8") == "first\n"
    assert (archive / "second.stdout").read_text(encoding="utf-8") == "second\n"
    assert results["first"].command == "echo first"
    assert results["second"].command == "echo second"


def test_collect_checks_merges_env_with_os_environ(tmp_path: Path) -> None:
    archive = tmp_path / "arch"
    # Per-check env layered over defaults.env over os.environ; PATH (from
    # os.environ) must survive the merge so `echo` resolves. Baseline disabled so
    # `tasks[0]` is the config check under test.
    cfg = _config(
        layers=Layers(baseline=False),
        checks=[
            _spec(
                check_id="envc",
                command="echo $FOO-$BAR",
                capture="stdout",
                env={"BAR": "fromcheck"},
            )
        ],
        defaults=Defaults(env={"FOO": "fromdefault"}),
    )
    tasks = collect_checks(cfg, context=_ctx(tmp_path), archive=RunArchive(archive), variables={})
    tasks[0].run()
    assert (archive / "envc.stdout").read_text(encoding="utf-8") == "fromdefault-fromcheck\n"


def test_collect_checks_scrubs_ambient_harness_env_but_keeps_declared(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Ambient KEEPSAIL_CHANGE_ID must NOT reach the check subprocess (it
    # would poison e2e hooks). A KEEPSAIL_* var DECLARED in defaults.env is
    # a deliberate config layer and MUST survive. Baseline disabled so tasks[0]
    # is the check under test.
    monkeypatch.setenv("KEEPSAIL_CHANGE_ID", "leaked")
    archive = tmp_path / "arch"
    cfg = _config(
        layers=Layers(baseline=False),
        checks=[
            _spec(
                check_id="envc",
                command="echo [$KEEPSAIL_CHANGE_ID][$KEEPSAIL_KEEP]",
                capture="stdout",
            )
        ],
        defaults=Defaults(env={"KEEPSAIL_KEEP": "declared"}),
    )
    tasks = collect_checks(cfg, context=_ctx(tmp_path), archive=RunArchive(archive), variables={})
    tasks[0].run()
    assert (archive / "envc.stdout").read_text(encoding="utf-8") == "[][declared]\n"


# --- run_checks -------------------------------------------------------------


def _task(check_id: str, *, status: str, must_pass: bool = True) -> CheckTask:
    return CheckTask(
        id=check_id,
        must_pass=must_pass,
        run=lambda check_id=check_id, status=status, must_pass=must_pass: _result(
            check_id, status, must_pass=must_pass
        ),
    )


def test_run_checks_empty_returns_empty() -> None:
    assert run_checks([], mode="parallel", max_workers=4, fail_fast=False) == []


def test_run_checks_sequential_runs_all_in_order() -> None:
    tasks = [_task("a", status="pass"), _task("b", status="fail"), _task("c", status="pass")]
    results = run_checks(tasks, mode="sequential", max_workers=4, fail_fast=False)
    assert [r.id for r in results] == ["a", "b", "c"]


def test_run_checks_parallel_runs_all() -> None:
    tasks = [_task("a", status="pass"), _task("b", status="pass")]
    results = run_checks(tasks, mode="parallel", max_workers=4, fail_fast=False)
    assert {r.id for r in results} == {"a", "b"}


def test_run_checks_fail_fast_sequential_aborts_remaining() -> None:
    ran: list[str] = []

    def make(check_id: str, status: str, must_pass: bool = True) -> CheckTask:
        def _run(check_id: str = check_id, status: str = status) -> CheckResult:
            ran.append(check_id)
            return _result(check_id, status, must_pass=must_pass)

        return CheckTask(id=check_id, must_pass=must_pass, run=_run)

    tasks = [make("a", "pass"), make("b", "fail"), make("c", "pass")]
    results = run_checks(tasks, mode="sequential", max_workers=4, fail_fast=True)
    # `c` never runs — the loop breaks after the must_pass failure of `b`.
    assert ran == ["a", "b"]
    assert [r.id for r in results] == ["a", "b"]


def test_run_checks_fail_fast_ignores_advisory_failures() -> None:
    # An advisory (must_pass=False) failure must NOT abort the run.
    tasks = [
        _task("a", status="fail", must_pass=False),
        _task("b", status="pass"),
    ]
    results = run_checks(tasks, mode="sequential", max_workers=4, fail_fast=True)
    assert [r.id for r in results] == ["a", "b"]


def test_run_checks_fail_fast_parallel_drops_remaining_results() -> None:
    tasks = [_task("a", status="fail"), _task("b", status="pass"), _task("c", status="pass")]
    results = run_checks(tasks, mode="parallel", max_workers=1, fail_fast=True)
    # With max_workers=1 the futures resolve in submission order; `a` fails
    # (must_pass), so b/c results are dropped (cancelled / not collected).
    assert [r.id for r in results] == ["a"]


def test_run_checks_fail_fast_parallel_verdict_safety_with_real_concurrency() -> None:
    # VERDICT-SAFETY invariant: with REAL concurrency (max_workers >= 4) and an
    # early must_pass FAILURE, the best-effort/nondeterministic cancellation must
    # never flip the verdict. The failing must_pass check must always be present
    # in the collected results so `all_pass_must` stays False. We do NOT assert
    # an exact `checks_run` — how many of the others slip through is timing-
    # dependent BY DESIGN (see run_checks' best-effort note).
    tasks = [
        _task("fails-early", status="fail"),  # must_pass failure, submitted first
        _task("b", status="pass"),
        _task("c", status="pass"),
        _task("d", status="pass"),
        _task("e", status="pass"),
        _task("f", status="pass"),
    ]
    results = run_checks(tasks, mode="parallel", max_workers=4, fail_fast=True)

    # The failing must_pass check is always collected (it is what triggers abort).
    ids = {r.id for r in results}
    assert "fails-early" in ids
    # Verdict is driven solely by must_pass results → must be `failed`.
    assert _all_pass_must(results) is False
    must_pass_failed = [r for r in results if r.must_pass and r.status != "pass"]
    verdict = "passed" if not must_pass_failed else "failed"
    assert verdict == "failed"


# --- verify_data_block (FROZEN keys) ---------------------------------------


def test_verify_data_block_exact_keys(tmp_path: Path) -> None:
    archive = tmp_path / "arch"
    results = [
        CheckResult("a", "pass", 0, 5, True, "echo a", str(archive / "a.stdout")),
        CheckResult("b", "fail", 1, 7, False, "echo b", None),
    ]
    block = verify_data_block("ch", results, RunArchive(archive), tmp_path)
    assert set(block.keys()) == {
        "change_id",
        "all_pass_must",
        "checks_run",
        "results",
        "summary_path",
    }
    assert block["change_id"] == "ch"
    assert block["all_pass_must"] is True  # the only failure is advisory
    assert block["checks_run"] == 2
    # FIX 3: summary_path + output_path are REPO-RELATIVE to workspace_root (no
    # leading slash), matching the frozen cli-surface §3.4 schema example.
    assert block["summary_path"] == "arch/summary.json"
    assert block["results"][0]["output_path"] == "arch/a.stdout"
    assert block["results"][1]["output_path"] is None  # None passes through
    assert set(block["results"][0].keys()) == {
        "id",
        "status",
        "exit_code",
        "duration_ms",
        "must_pass",
        "output_path",
    }


def test_verify_data_block_all_pass_must_false_when_must_pass_fails(tmp_path: Path) -> None:
    archive = tmp_path / "arch"
    results = [CheckResult("a", "fail", 1, 5, True, "echo a", None)]
    block = verify_data_block("ch", results, RunArchive(archive), tmp_path)
    assert block["all_pass_must"] is False


# --- make_verification_event (EXACT payloads) ------------------------------


def test_make_verification_event_passed_payload(tmp_path: Path) -> None:
    results = [
        _result("a", "pass"),
        _result("b", "pass", must_pass=False),
    ]
    ev = make_verification_event("verification_passed", "ch", results, RunArchive(tmp_path))
    assert ev.type == "verification_passed"
    assert ev.change_id == "ch"
    assert ev.framework == "plain"
    assert ev.payload == {"checks_run": 2, "all_pass_must": True}
    # event_id / timestamp left blank for the dispatcher to stamp.
    assert ev.event_id == ""
    assert ev.timestamp == ""


def test_make_verification_event_failed_payload(tmp_path: Path) -> None:
    results = [
        _result("ok", "pass"),
        CheckResult("bad", "fail", 2, 3, True, "echo bad", "/tmp/bad.stdout"),
        # advisory failure must NOT appear in failed_checks
        CheckResult("adv", "fail", 1, 3, False, "echo adv", None),
    ]
    ev = make_verification_event("verification_failed", "ch", results, RunArchive(tmp_path))
    assert ev.type == "verification_failed"
    assert set(ev.payload.keys()) == {"failed_checks", "suggested_fix"}
    assert ev.payload["failed_checks"] == [
        {
            "id": "bad",
            "command": "echo bad",
            "exit_code": 2,
            "output_path": "/tmp/bad.stdout",
            "status": "fail",
        }
    ]
    assert isinstance(ev.payload["suggested_fix"], str)


def test_make_verification_event_keeps_the_runner_status_of_each_failure(
    tmp_path: Path,
) -> None:
    """A timeout and a launch failure stay distinguishable from a failing check."""
    results = [
        CheckResult("slow", "timeout", -1, 2_700_000, True, "pytest", None),
        CheckResult("gone", "spawn_error", -1, 5, True, "nope", "/tmp/gone"),
        CheckResult("bad", "fail", 1, 3, True, "echo bad", None),
    ]
    ev = make_verification_event("verification_failed", "ch", results, RunArchive(tmp_path))
    assert [(row["id"], row["status"]) for row in ev.payload["failed_checks"]] == [
        ("slow", "timeout"), ("gone", "spawn_error"), ("bad", "fail"),
    ]


# --- write_summary_json -----------------------------------------------------


def test_write_summary_json_writes_only_summary(tmp_path: Path) -> None:
    archive = tmp_path / "results"
    results = [_result("a", "pass")]
    write_summary_json(RunArchive(archive), results, "passed")
    summary = archive / "summary.json"
    assert summary.exists()
    assert not (archive / "verdict.json").exists()
    data = json.loads(summary.read_text(encoding="utf-8"))
    assert data["verdict"] == "passed"
    assert data["checks_run"] == 1
    assert data["results"][0]["id"] == "a"


# --- VerificationRunner.check() end-to-end ---------------------------------


# Baseline layer DISABLED in this fixture so these config-check end-to-end tests
# keep their exact `checks_run` counts. The baseline layer (2 in-process checks)
# is exercised separately by `test_runner_check_baselines_*` below.
_VERIFY_YAML = """\
layers:
  baseline: {{ enabled: false }}
  framework_adapter: {{ enabled: true }}
  user_checks: {{ enabled: true }}
defaults:
  timeout_seconds: 30
  must_pass: true
  capture: none
  workdir: .
execution:
  mode: {mode}
  max_parallelism: 4
  fail_fast: false
checks:
  - id: passing
    command: "true"
    shell: sh
  - id: failing
    command: "false"
    shell: sh
    must_pass: {failing_must_pass}
"""


def _write_workspace(tmp_path: Path, *, mode: str = "sequential",
                     failing_must_pass: str = "true") -> Path:
    harness = tmp_path / ".harness"
    harness.mkdir()
    (harness / "verification.yaml").write_text(
        _VERIFY_YAML.format(mode=mode, failing_must_pass=failing_must_pass),
        encoding="utf-8",
    )
    return tmp_path


def test_runner_check_end_to_end_failed(tmp_path: Path) -> None:
    root = _write_workspace(tmp_path, failing_must_pass="true")
    runner = VerificationRunner()
    trigger = Activity(type="cli_verify", change_id="my-change", payload={})
    res = runner.check(trigger, WorkspaceContext(workspace_root=root))

    assert res.status == "fail"
    assert "failed" in res.summary
    assert res.details is not None
    assert res.details["change_id"] == "my-change"
    assert res.details["checks_run"] == 2
    assert res.details["all_pass_must"] is False
    # Exactly one emitted event, of the failed type.
    assert len(res.emit_events) == 1
    ev = res.emit_events[0]
    assert ev.type == "verification_failed"
    assert ev.change_id == "my-change"
    assert [fc["id"] for fc in ev.payload["failed_checks"]] == ["failing"]
    # summary.json written under the archive dir referenced by details. The
    # details path is now REPO-RELATIVE (FIX 3) so it resolves against root.
    rel_summary = res.details["summary_path"]
    assert rel_summary.startswith(".harness/verification-results/")
    summary_path = root / rel_summary
    assert summary_path.exists()
    assert json.loads(summary_path.read_text(encoding="utf-8"))["verdict"] == "failed"


def test_runner_archive_timestamp_is_portable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _write_workspace(tmp_path, failing_must_pass="false")
    monkeypatch.setattr(
        "keepsail.store.verification_results.utc_now_iso",
        lambda: "2026-08-20T18:12:20.247060Z",
    )

    res = VerificationRunner().check(
        Activity(type="cli_verify", change_id="windows-done", payload={}),
        WorkspaceContext(workspace_root=root),
    )

    assert res.details is not None
    summary_path = Path(res.details["summary_path"])
    assert summary_path.parts[-2] == "2026-08-20T18-12-20.247060Z"
    assert (root / summary_path).exists()


def test_runner_check_end_to_end_passed(tmp_path: Path) -> None:
    # Make the failing check advisory so the run passes overall.
    root = _write_workspace(tmp_path, failing_must_pass="false")
    runner = VerificationRunner()
    trigger = Activity(type="cli_verify", change_id="ch", payload={})
    res = runner.check(trigger, WorkspaceContext(workspace_root=root))

    assert res.status == "pass"
    assert "passed" in res.summary
    assert res.emit_events[0].type == "verification_passed"
    assert res.emit_events[0].payload == {"checks_run": 2, "all_pass_must": True}


def test_runner_check_parallel_mode(tmp_path: Path) -> None:
    root = _write_workspace(tmp_path, mode="parallel", failing_must_pass="false")
    runner = VerificationRunner()
    trigger = Activity(type="cli_verify", change_id="ch", payload={})
    res = runner.check(trigger, WorkspaceContext(workspace_root=root))
    assert res.status == "pass"
    assert res.details is not None
    assert res.details["checks_run"] == 2


def test_runner_check_layer_filter_via_payload(tmp_path: Path) -> None:
    root = _write_workspace(tmp_path, failing_must_pass="true")
    runner = VerificationRunner()
    # Restrict to the baseline layer, which this fixture DISABLES → 0 checks →
    # passes vacuously (the enable flag gates the layer even when named).
    trigger = Activity(type="cli_verify", change_id="ch", payload={"layer": "baseline"})
    res = runner.check(trigger, WorkspaceContext(workspace_root=root))
    assert res.details is not None
    assert res.details["checks_run"] == 0
    assert res.status == "pass"


def test_runner_check_only_ids_via_payload(tmp_path: Path) -> None:
    root = _write_workspace(tmp_path, failing_must_pass="true")
    runner = VerificationRunner()
    trigger = Activity(
        type="cli_verify", change_id="ch", payload={"checks": ["passing"]}
    )
    res = runner.check(trigger, WorkspaceContext(workspace_root=root))
    assert res.details is not None
    assert res.details["checks_run"] == 1
    assert res.status == "pass"


_TRUSTED_TWO = """\
layers:
  baseline: { enabled: false }
  framework_adapter: { enabled: false }
  user_checks: { enabled: true }
checks:
  - id: first
    command: [python, -c, pass]
  - id: second
    command: [python, -c, pass]
  - id: from-ci
    source: {ci: {workflow: .github/workflows/test.yml, jobs: [pytest]}}
"""


def _approved_runner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, events: list | None = None,
    trusted: str = _TRUSTED_TWO, heads: list[str] | None = None, tree: str = "sha256:tree",
    dirty: bool = False,
) -> list[str]:
    """Patch the new-contract runner's Git and log reads; return the executed check ids."""
    from types import SimpleNamespace

    from keepsail.sensors import verification_runner as module

    (tmp_path / ".harness").mkdir(exist_ok=True)
    (tmp_path / ".harness/verification.yaml").write_text(
        trusted.replace("first", "ghost"), encoding="utf-8")
    state = SimpleNamespace(effective_approval={"approval_id": "approval:one"},
                            scope={"files": []}, framework="plain")
    monkeypatch.setattr(module, "derive_state", lambda path: {"ch": state})
    monkeypatch.setattr(module, "resolve_contract_base", lambda path, **_: "a" * 40)
    monkeypatch.setattr(module, "regular_blob_text", lambda root, base, path: (
        trusted if path.endswith("verification.yaml")
        else "version: review-recognition/v1\nenabled: true\n"))
    sequence = list(heads or ["c" * 40, "c" * 40])
    monkeypatch.setattr(module, "resolve_commit",
                        lambda root: sequence.pop(0) if len(sequence) > 1 else sequence[0])
    monkeypatch.setattr(module, "product_tree", lambda root, commit: tree)

    def clean(root: Path) -> None:
        if dirty:
            from keepsail.core.canonical_record import ApprovalError

            raise ApprovalError("the worktree has uncommitted product changes (x.py)")

    monkeypatch.setattr(module, "require_clean_worktree", clean)
    monkeypatch.setattr(module, "read_change_events", lambda path, change: events or [])
    executed: list[str] = []

    def run(tasks: list, **kw: object) -> list:
        executed.extend(task.id for task in tasks)
        return [CheckResult(task.id, "pass", 0, 1, task.must_pass, task.id, None)
                for task in tasks]

    monkeypatch.setattr(module, "run_checks", run)
    return executed


def _conclusions_event(records: list[dict], *, tree: str = "sha256:tree",
                       event_id: str = "01PRIOR") -> Event:
    return Event(event_id=event_id, type="verification_passed", change_id="ch",
                 timestamp="2026-12-07T00:00:00Z", actor=Actor("agent", "test"),
                 framework="plain", payload={"check_conclusions": {
                     "version": "check-conclusions/v1", "checked_commit": "c" * 40,
                     "product_tree": tree, "records": records}})


def _trusted_digest(check_id: str, trusted: str = _TRUSTED_TWO) -> str:
    from keepsail.core.verification_config import (
        parse_verification_config,
        required_check_contract,
    )

    contract = required_check_contract(parse_verification_config(trusted))
    return next(row["definition_digest"] for row in contract["checks"] if row["id"] == check_id)


def _local(check_id: str, digest: str, status: str = "pass") -> dict:
    from keepsail.core.check_conclusions import local_record

    return local_record(source="user", check_id=check_id, definition_digest=digest,
                        checked_commit="c" * 40, result={
        "id": check_id, "status": status, "exit_code": 0 if status == "pass" else 1,
        "duration_ms": 1, "must_pass": True, "output_digest": None})


@pytest.mark.parametrize("selected", [["ghost"], ["first", "ghost"]])
def test_approved_verification_rejects_untrusted_check_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, selected: list[str],
) -> None:
    executed = _approved_runner(tmp_path, monkeypatch)
    result = VerificationRunner().check(
        Activity(type="cli_verify", change_id="ch", payload={"checks": selected}),
        WorkspaceContext(workspace_root=tmp_path))
    assert result.status == "fail" and "no such trusted check" in result.summary
    assert not result.emit_events and executed == []


def test_approved_partial_verification_records_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _approved_runner(tmp_path, monkeypatch)
    result = VerificationRunner().check(
        Activity(type="cli_verify", change_id="ch", payload={"checks": ["first"]}),
        WorkspaceContext(workspace_root=tmp_path))
    assert result.status == "pass" and "partial" in result.summary
    assert not result.emit_events


def test_approved_verification_records_local_conclusions_and_skips_ci_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    executed = _approved_runner(tmp_path, monkeypatch)
    result = VerificationRunner().check(Activity(type="cli_verify", change_id="ch", payload={}),
                                        WorkspaceContext(workspace_root=tmp_path))
    assert result.status == "pass", result.summary
    assert executed == ["first", "second"]  # the CI-sourced check never runs locally
    event = result.emit_events[0]
    assert event.type == "verification_passed" and "verification" not in event.payload
    conclusions = event.payload["check_conclusions"]
    assert conclusions["checked_commit"] == "c" * 40
    assert conclusions["product_tree"] == "sha256:tree"
    assert conclusions["trusted_base"] == "a" * 40
    records = {row["id"]: row for row in conclusions["records"]}
    assert set(records) == {"first", "second"}
    assert records["first"]["definition_digest"] == _trusted_digest("first")
    assert records["first"]["evidence"]["result"]["exit_code"] == 0
    assert records["first"]["reused_from"] is None


def test_verification_reuses_a_settled_result_for_the_same_tree_and_definition(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    prior = _conclusions_event([_local("first", _trusted_digest("first"))])
    executed = _approved_runner(tmp_path, monkeypatch, events=[prior])
    result = VerificationRunner().check(Activity(type="cli_verify", change_id="ch", payload={}),
                                        WorkspaceContext(workspace_root=tmp_path))
    assert executed == ["second"]
    records = {row["id"]: row for row in result.emit_events[0].payload["check_conclusions"][
        "records"]}
    assert records["first"]["reused_from"] == "01PRIOR"
    assert "1 reused" in result.summary


@pytest.mark.parametrize("change", ["definition", "tree", "failed", "rerun"])
def test_verification_reruns_when_tree_definition_or_outcome_differs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str,
) -> None:
    digest = "f" * 64 if change == "definition" else _trusted_digest("first")
    prior = _conclusions_event(
        [_local("first", digest, status="fail" if change == "failed" else "pass")],
        tree="sha256:other" if change == "tree" else "sha256:tree")
    executed = _approved_runner(tmp_path, monkeypatch, events=[prior])
    VerificationRunner().check(
        Activity(type="cli_verify", change_id="ch", payload={"rerun": change == "rerun"}),
        WorkspaceContext(workspace_root=tmp_path))
    assert executed == ["first", "second"]


def test_verification_refuses_a_dirty_worktree_before_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    executed = _approved_runner(tmp_path, monkeypatch, dirty=True)
    result = VerificationRunner().check(Activity(type="cli_verify", change_id="ch", payload={}),
                                        WorkspaceContext(workspace_root=tmp_path))
    assert result.status == "fail" and "uncommitted" in result.summary
    assert executed == [] and not result.emit_events


def test_verification_records_nothing_when_head_moves_during_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _approved_runner(tmp_path, monkeypatch, heads=["c" * 40, "d" * 40])
    result = VerificationRunner().check(Activity(type="cli_verify", change_id="ch", payload={}),
                                        WorkspaceContext(workspace_root=tmp_path))
    assert result.status == "fail" and "no conclusion recorded" in result.summary
    assert not result.emit_events


def test_runner_falls_back_to_context_change_id(tmp_path: Path) -> None:
    root = _write_workspace(tmp_path, failing_must_pass="false")
    runner = VerificationRunner()
    # Trigger carries no change_id; context.active_change_id supplies it.
    trigger = Activity(type="cli_verify", change_id=None, payload={})
    res = runner.check(
        trigger,
        WorkspaceContext(workspace_root=root, active_change_id="ctx-change"),
    )
    assert res.details is not None
    assert res.details["change_id"] == "ctx-change"


def test_runner_change_id_none_returns_fail_without_crash(tmp_path: Path) -> None:
    root = _write_workspace(tmp_path)
    runner = VerificationRunner()
    trigger = Activity(type="cli_verify", change_id=None, payload={})
    res = runner.check(trigger, WorkspaceContext(workspace_root=root, active_change_id=None))
    assert res.status == "fail"
    assert "no change_id" in res.summary
    # No crash, no events emitted.
    assert res.emit_events == []


def test_active_recognition_without_approval_does_not_run_candidate_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from keepsail.core import effective_policy
    from keepsail.sensors import verification_runner as module

    state = SimpleNamespace(effective_approval=None)
    monkeypatch.setattr(module, "derive_state", lambda path: {"ch": state})
    monkeypatch.setattr(effective_policy, "recognition_contract_active", lambda root: True)
    monkeypatch.setattr(module, "load_verification_config", lambda path: pytest.fail(
        "unapproved candidate checks must not be loaded"))
    result = VerificationRunner().check(
        Activity(type="cli_verify", change_id="ch", payload={"checks": ["candidate"]}),
        WorkspaceContext(workspace_root=tmp_path),
    )
    assert result.status == "fail"
    assert "effective plan approval" in result.summary
    assert result.emit_events == []


# --- builtin registry -------------------------------------------------------


def test_verification_runner_is_registered_builtin() -> None:
    assert "verification-runner" in list_builtins()
    assert get_builtin("verification-runner") is VerificationRunner


# --------------------------------------------------------------------------- #
# Task 8.5 — baseline checks
# --------------------------------------------------------------------------- #


def _evt(change_id: str, evt_type: str, payload: dict[str, Any] | None = None) -> Event:
    return Event(
        event_id=new_event_id(),
        type=evt_type,
        change_id=change_id,
        timestamp="2026-05-27T10:00:00Z",
        actor=Actor(type="adapter", identifier="test"),
        framework="plain",
        payload=payload or {},
    )


def _seed_events(root: Path, change_id: str, items: list[tuple[str, dict[str, Any]]]) -> None:
    """Append events (bypassing emit-time validation) to the Change's own log."""
    for evt_type, payload in items:
        changes.emit(
            root,
            _evt(change_id, evt_type, payload),
            skip_validation=True,
            historical_replay=True,
        )


def _plan_items(
    *,
    scope_files: list[str] | None = None,
    tier: str | None = None,
) -> list[tuple[str, dict[str, Any]]]:
    """A minimal intent_declared → plan_ready stream carrying scope/tier."""
    plan_payload: dict[str, Any] = {}
    if scope_files is not None:
        plan_payload["scope"] = {"files": scope_files}
    if tier is not None:
        plan_payload["tier_hint"] = tier
    return [
        ("intent_declared", {"description": "x"}),
        ("plan_ready", plan_payload),
    ]


def _harness_root(tmp_path: Path) -> Path:
    (tmp_path / ".harness").mkdir(parents=True, exist_ok=True)
    return tmp_path


# --- lifecycle-ordering -----------------------------------------------------


def test_baseline_lifecycle_clean_passes(tmp_path: Path) -> None:
    root = _harness_root(tmp_path)
    _seed_events(root, "ch", _plan_items(tier="Normal"))
    res = _baseline_lifecycle_ordering(
        "ch", context=_ctx(root), archive=RunArchive(tmp_path / "arch"),
        log=changes.read(root, "ch"),
    )
    assert res.status == "pass"
    assert res.must_pass is True
    assert res.command == "builtin:lifecycle-ordering"
    assert res.output_path is None


def test_baseline_lifecycle_corrupt_fails_with_report(tmp_path: Path) -> None:
    root = _harness_root(tmp_path)
    # plan_ready as a first event (no intent_declared) is an ordering violation.
    _seed_events(root, "ch", [("plan_ready", {})])
    res = _baseline_lifecycle_ordering(
        "ch", context=_ctx(root), archive=RunArchive(tmp_path / "arch"),
        log=changes.read(root, "ch"),
    )
    assert res.status == "fail"
    assert res.must_pass is True
    assert res.output_path is not None
    assert "plan_ready" in Path(res.output_path).read_text(encoding="utf-8")


# --- scope-vs-plan-final ----------------------------------------------------


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True,
                   encoding="utf-8")


def _git_repo_with_main(root: Path) -> None:
    """Initialize a git repo on a `main` branch with one committed file."""
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "Test")
    (root / "seed.txt").write_text("seed\n", encoding="utf-8")
    _git(root, "add", "seed.txt")
    _git(root, "commit", "-m", "seed")


def test_baseline_scope_no_drift_passes(tmp_path: Path) -> None:
    root = _harness_root(tmp_path)
    _git_repo_with_main(root)
    # Declares the exact path, as the merge gate requires: a bare `src/` entry would
    # NOT cover `src/f.py` now that the baseline matches by set membership.
    _seed_events(root, "ch", _plan_items(scope_files=["src/f.py"], tier="Normal"))
    # Change a file WITHIN declared scope on a new branch.
    _git(root, "checkout", "-b", "feature")
    (root / "src").mkdir()
    (root / "src" / "f.py").write_text("x\n", encoding="utf-8")
    _git(root, "add", "src/f.py")
    _git(root, "commit", "-m", "in-scope change")
    res = _baseline_scope_vs_plan(
        "ch", context=_ctx(root), archive=RunArchive(tmp_path / "arch"),
        log=changes.read(root, "ch"),
    )
    assert res.status == "pass"
    assert res.must_pass is False


def test_baseline_scope_out_of_scope_fails(tmp_path: Path) -> None:
    root = _harness_root(tmp_path)
    _git_repo_with_main(root)
    _seed_events(root, "ch", _plan_items(scope_files=["src/"], tier="Normal"))
    _git(root, "checkout", "-b", "feature")
    (root / "rogue.py").write_text("y\n", encoding="utf-8")  # outside declared scope
    _git(root, "add", "rogue.py")
    _git(root, "commit", "-m", "out-of-scope change")
    res = _baseline_scope_vs_plan(
        "ch", context=_ctx(root), archive=RunArchive(tmp_path / "arch"),
        log=changes.read(root, "ch"),
    )
    assert res.status == "fail"
    assert res.must_pass is False  # advisory: never fails verdict
    assert res.output_path is not None
    assert "rogue.py" in Path(res.output_path).read_text(encoding="utf-8")
    explanation = Path(res.output_path).read_text(encoding="utf-8")
    assert "initial scope.files estimate" in explanation
    assert "file additions alone do not require new plan approval" in explanation
    assert "not an approval or attestation verdict" in explanation


def test_baseline_scope_empty_declared_passes(tmp_path: Path) -> None:
    root = _harness_root(tmp_path)
    _git_repo_with_main(root)
    _seed_events(root, "ch", _plan_items(tier="Normal"))  # no scope.files
    res = _baseline_scope_vs_plan(
        "ch", context=_ctx(root), archive=RunArchive(tmp_path / "arch"),
        log=changes.read(root, "ch"),
    )
    assert res.status == "pass"


def test_baseline_scope_git_unavailable_passes_with_note(tmp_path: Path) -> None:
    # No git repo + a `main` that does not exist → CalledProcessError; the check
    # CANNOT assert drift, so it passes with an explanatory note (no crash).
    root = _harness_root(tmp_path)
    _seed_events(root, "ch", _plan_items(scope_files=["src/"], tier="Normal"))
    res = _baseline_scope_vs_plan(
        "ch", context=_ctx(root), archive=RunArchive(tmp_path / "arch"),
        log=changes.read(root, "ch"),
    )
    assert res.status == "pass"
    assert res.must_pass is False
    assert res.output_path is not None
    assert "skipped" in Path(res.output_path).read_text(encoding="utf-8")


def _git_out(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True,
                          text=True, encoding="utf-8").stdout.strip()


def _commit_file(root: Path, name: str) -> None:
    (root / name).parent.mkdir(parents=True, exist_ok=True)
    (root / name).write_text("x\n", encoding="utf-8")
    _git(root, "add", "--", name)
    _git(root, "commit", "-m", "add a file")


def _scope_result(root: Path, archive: Path) -> CheckResult:
    return _baseline_scope_vs_plan(
        "ch", context=_ctx(root), archive=RunArchive(archive), log=changes.read(root, "ch"))


def _report(result: CheckResult) -> str:
    assert result.output_path is not None
    return Path(result.output_path).read_text(encoding="utf-8")


@pytest.mark.parametrize(("default_branch", "origin_head"),
                         [("main", True), ("develop", True), ("main", False)])
def test_baseline_scope_lists_only_the_branchs_own_changes(
    tmp_path: Path, default_branch: str, origin_head: bool,
) -> None:
    """A file merged in from a newer remote default branch is not this branch's change (#151)."""
    root = _harness_root(tmp_path / "work")
    _git_repo_with_main(root)
    _seed_events(root, "ch", _plan_items(scope_files=["mine.txt"]))
    tracking = f"refs/remotes/origin/{default_branch}"
    _git(root, "checkout", "-b", "upstream")
    _commit_file(root, "other.txt")
    _git(root, "update-ref", tracking, "HEAD")  # local `main` stays behind
    if origin_head:
        _git(root, "symbolic-ref", "refs/remotes/origin/HEAD", tracking)
    _git(root, "checkout", "-b", "feature", "main")
    _commit_file(root, "mine.txt")
    _git(root, "merge", "--no-edit", tracking)
    base = _git_out(root, "rev-parse", tracking)

    result = _scope_result(root, tmp_path / "arch")
    assert result.status == "pass"
    compared = f"origin/{default_branch} at {base[:12]}"
    assert compared in _report(result)
    assert result.note is not None and compared in result.note

    _commit_file(root, "rogue.txt")
    result = _scope_result(root, tmp_path / "arch2")
    assert result.status == "fail"
    assert "rogue.txt" in _report(result) and "other.txt" not in _report(result)
    assert compared in _report(result)
    assert result.note is not None and result.note.startswith("warning: ")
    assert compared in result.note and "rogue.txt" in result.note


def test_baseline_scope_names_a_local_base(tmp_path: Path) -> None:
    root = _harness_root(tmp_path / "work")
    _git_repo_with_main(root)
    _seed_events(root, "ch", _plan_items(scope_files=["mine.txt"]))
    base = _git_out(root, "rev-parse", "main")
    _git(root, "checkout", "-b", "feature")
    _commit_file(root, "mine.txt")
    result = _scope_result(root, tmp_path / "arch")
    assert result.status == "pass"
    assert f"main (local branch) at {base[:12]}" in _report(result)


def test_baseline_scope_without_any_base_says_it_did_not_compare(tmp_path: Path) -> None:
    root = _harness_root(tmp_path / "work")
    _git_repo_with_main(root)
    _seed_events(root, "ch", _plan_items(scope_files=["mine.txt"]))
    _git(root, "branch", "-m", "main", "work")
    _commit_file(root, "rogue.txt")
    result = _scope_result(root, tmp_path / "arch")
    assert result.status == "pass"
    assert "skipped" in _report(result) and "rogue.txt" not in _report(result)
    assert result.note is not None and "no comparison was made" in result.note


def test_baseline_scope_with_unrelated_history_says_it_did_not_compare(tmp_path: Path) -> None:
    root = _harness_root(tmp_path / "work")
    _git_repo_with_main(root)
    _seed_events(root, "ch", _plan_items(scope_files=["mine.txt"]))
    _git(root, "checkout", "--orphan", "unrelated")
    _commit_file(root, "rogue.txt")
    result = _scope_result(root, tmp_path / "arch")
    assert result.status == "pass"
    assert "Git could not compare" in _report(result)


_GIT_QUOTED_NAMES = ["中文.txt", "目录/文件 二.txt", "naïve.txt",
                     *([] if sys.platform == "win32" else ['quo"te.txt', "tab\there.txt"])]


@pytest.mark.parametrize("name", _GIT_QUOTED_NAMES)
def test_baseline_scope_reads_names_git_would_quote(tmp_path: Path, name: str) -> None:
    root = _harness_root(tmp_path / "work")
    _git_repo_with_main(root)
    _git(root, "config", "core.quotepath", "true")
    _seed_events(root, "ch", _plan_items(scope_files=[name]))
    _git(root, "checkout", "-b", "feature")
    _commit_file(root, name)
    assert _scope_result(root, tmp_path / "arch").status == "pass"


@pytest.mark.parametrize("name", _GIT_QUOTED_NAMES)
def test_baseline_scope_reports_the_real_name(tmp_path: Path, name: str) -> None:
    root = _harness_root(tmp_path / "work")
    _git_repo_with_main(root)
    _seed_events(root, "ch", _plan_items(scope_files=["mine.txt"]))
    _git(root, "checkout", "-b", "feature")
    _commit_file(root, name)
    result = _scope_result(root, tmp_path / "arch")
    assert result.status == "fail"
    shown = repr(name) if "\t" in name else name  # a control character would break the line
    assert f"  - {shown}\n" in _report(result)
    assert result.note is not None and f"  - {shown}" in result.note


def test_scope_drift_is_shown_as_a_warning_and_recorded_as_fail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The merge gate reads recorded statuses with the target branch's code; it knows `fail`."""
    from keepsail.core.check_conclusions import validate_conclusions
    from keepsail.sensors import verification_runner as module

    trusted = _TRUSTED_TWO.replace("baseline: { enabled: false }", "baseline: { enabled: true }")
    _approved_runner(tmp_path, monkeypatch, trusted=trusted)

    def run(tasks: list, **kw: object) -> list:
        return [CheckResult(task.id, "fail", 1, 1, False, f"builtin:{task.id}", None,
                            note="warning: drift")
                if task.id == "scope-vs-plan-final"
                else CheckResult(task.id, "pass", 0, 1, task.must_pass, task.id, None)
                for task in tasks]

    monkeypatch.setattr(module, "run_checks", run)
    result = VerificationRunner().check(Activity(type="cli_verify", change_id="ch", payload={}),
                                        WorkspaceContext(workspace_root=tmp_path))
    assert result.status == "pass" and result.notes == ("warning: drift",)
    assert result.details is not None
    shown = {row["id"]: row["status"] for row in result.details["results"]}
    assert shown["scope-vs-plan-final"] == "warning"
    archived = json.loads((tmp_path / result.details["summary_path"]).read_text(encoding="utf-8"))
    assert {row["id"]: row["status"] for row in archived["results"]} == shown
    conclusions = validate_conclusions(result.emit_events[0].payload["check_conclusions"])
    recorded = {row["id"]: row for row in conclusions["records"]}
    assert recorded["scope-vs-plan-final"]["status"] == "fail"
    assert recorded["scope-vs-plan-final"]["evidence"]["result"]["status"] == "fail"


def test_a_failing_advisory_project_check_is_still_shown_as_fail(tmp_path: Path) -> None:
    results = [CheckResult("lint", "fail", 1, 1, False, "lint", None)]
    block = verify_data_block("ch", results, RunArchive(tmp_path / "arch"), tmp_path)
    assert block["results"][0]["status"] == "fail"


def test_baseline_scope_directory_entry_no_longer_covers_files_under_it(
    tmp_path: Path,
) -> None:
    """The baseline now matches the merge gate: canonical-path SET MEMBERSHIP.

    A declared `tests/` entry used to cover `tests/unit/x.py` by segment-aware prefix,
    so `verify` reported clean while `attest verify` — which matches by set membership
    (`engineering/attestation.verify_attestations`) — produced one blocker per file.
    The advisory local check now reports exactly what the merge gate will block on.
    """
    root = _harness_root(tmp_path)
    _git_repo_with_main(root)
    _seed_events(root, "ch", _plan_items(scope_files=["tests/"], tier="Normal"))
    _git(root, "checkout", "-b", "feature")
    (root / "tests" / "unit").mkdir(parents=True)
    (root / "tests" / "unit" / "x.py").write_text("x\n", encoding="utf-8")
    _git(root, "add", "tests/unit/x.py")
    _git(root, "commit", "-m", "file under a declared directory entry")
    res = _baseline_scope_vs_plan(
        "ch", context=_ctx(root), archive=RunArchive(tmp_path / "arch"),
        log=changes.read(root, "ch"),
    )
    assert res.status == "fail"
    assert res.must_pass is False  # still advisory
    assert res.output_path is not None
    assert "tests/unit/x.py" in Path(res.output_path).read_text(encoding="utf-8")


def test_covered_by_scope_prefix_is_segment_aware() -> None:
    # Policy and knowledge scopes use prefix matching. The verification baseline
    # uses exact paths.
    # A declared entry `src/foo` (no trailing slash) is treated as a directory:
    # it covers everything UNDER it on a path boundary...
    assert _covered_by_scope("src/foo/x.py", ["src/foo"]) is True
    # ...but NOT a sibling that merely shares the textual prefix (the naive
    # `startswith` false-negative this guards against).
    assert _covered_by_scope("src/foobar.py", ["src/foo"]) is False
    # Exact file-path equality still matches.
    assert _covered_by_scope("src/foo.py", ["src/foo.py"]) is True
    # Trailing-slash directory entry behaves identically on the boundary.
    assert _covered_by_scope("src/foo/x.py", ["src/foo/"]) is True
    assert _covered_by_scope("src/foobar.py", ["src/foo/"]) is False


# --- baseline_check_tasks wiring / only_ids ---------------------------------


def test_baseline_check_tasks_all_two_in_order(tmp_path: Path) -> None:
    root = _harness_root(tmp_path)
    tasks = baseline_check_tasks(
        _config(),
        context=_ctx(root),
        archive=RunArchive(tmp_path / "arch"),
        variables={"CHANGE_ID": "ch", "SLUG": "ch"},
    )
    assert [t.id for t in tasks] == [
        "lifecycle-ordering",
        "scope-vs-plan-final",
    ]


def test_baseline_check_tasks_only_ids_filters(tmp_path: Path) -> None:
    root = _harness_root(tmp_path)
    tasks = baseline_check_tasks(
        _config(),
        context=_ctx(root),
        archive=RunArchive(tmp_path / "arch"),
        variables={"CHANGE_ID": "ch", "SLUG": "ch"},
        only_ids=["lifecycle-ordering"],
    )
    assert [t.id for t in tasks] == ["lifecycle-ordering"]


# --- VerificationRunner.check() exercising baselines end-to-end -------------


_BASELINE_ONLY_YAML = """\
layers:
  baseline: { enabled: true }
  framework_adapter: { enabled: false }
  user_checks: { enabled: false }
defaults:
  timeout_seconds: 30
  must_pass: true
  capture: none
  workdir: .
execution:
  mode: sequential
  max_parallelism: 4
  fail_fast: false
checks: []
"""


def test_runner_check_baselines_pass_end_to_end(tmp_path: Path) -> None:
    root = _harness_root(tmp_path)
    (root / ".harness" / "verification.yaml").write_text(_BASELINE_ONLY_YAML, encoding="utf-8")
    # Clean stream, no scope declared → both baselines pass.
    _seed_events(root, "ch", _plan_items(tier="Normal"))
    runner = VerificationRunner()
    trigger = Activity(type="cli_verify", change_id="ch", payload={})
    res = runner.check(trigger, WorkspaceContext(workspace_root=root))
    assert res.status == "pass"
    assert res.details is not None
    assert res.details["checks_run"] == 2
    assert res.emit_events[0].type == "verification_passed"


def test_runner_check_baselines_lifecycle_failure_fails_verdict(tmp_path: Path) -> None:
    root = _harness_root(tmp_path)
    (root / ".harness" / "verification.yaml").write_text(_BASELINE_ONLY_YAML, encoding="utf-8")
    # Corrupt the stream: plan_ready first → lifecycle-ordering (must_pass) fails.
    _seed_events(root, "ch", [("plan_ready", {})])
    runner = VerificationRunner()
    trigger = Activity(type="cli_verify", change_id="ch", payload={})
    res = runner.check(trigger, WorkspaceContext(workspace_root=root))
    assert res.status == "fail"
    assert res.emit_events[0].type == "verification_failed"
    failed_ids = [fc["id"] for fc in res.emit_events[0].payload["failed_checks"]]
    assert "lifecycle-ordering" in failed_ids
