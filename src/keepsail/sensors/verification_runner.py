"""Verification runner: the `VerificationRunner` sensor + its execution engine.

Phase 8 tasks 8.3 + 8.4 (engineering-integration §2.3 / §3.6, sensor-gate
§3.1.3, cli-command-surface §3.4). Two responsibilities layered bottom-up:

- **Task 8.3 leaf primitive** — `run_check` runs a single `CheckSpec` as a
  subprocess with a timeout + optional output capture, returning a `CheckResult`.
- **Task 8.4 runner** — `VerificationRunner` (a `Sensor`) collects checks from
  `.harness/verification.yaml` across three layers (baseline / framework_adapter
  / user_checks), runs them sequentially or in parallel with optional fail-fast,
  archives a `summary.json`, and emits a `verification_passed` /
  `verification_failed` event.

The three layers are heterogeneous: `adapter_provided` + user `checks` are shell
subprocesses (`run_check`); the `baseline` layer is in-process Python. To keep
`run_checks` agnostic, every layer is reduced to a uniform `CheckTask` (an id, a
`must_pass` flag, and a zero-arg `run` callable producing a `CheckResult`).

**Baseline layer (Task 8.5)** — `baseline_check_tasks` builds 2 in-process
baselines: `lifecycle-ordering` (the change's event stream has no illegal
transitions — an integrity/tamper check; must_pass), and `scope-vs-plan-final` (changed files
fall within the declared plan scope; advisory must_pass=False, mirroring the
`scope_drift_detected` warning nature). `find_ordering_violations` (the
whole-stream validator powering `lifecycle-ordering`) lives in
`core.emit_validation`.

**`shell=True` is intentional** (spec §3.6 #7): `verification.yaml` is
repo-owner-trusted, so check commands run through the shell exactly as written.
No shell-escaping is applied. Variable interpolation is restricted by the
`engineering.verification_config` allowlist (untrusted PR-context names cannot be
referenced), so the only injection surface is the repo owner's own config.

API stability: **experimental** (v0.1).
"""

from __future__ import annotations

import contextvars
import os
import subprocess
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Literal

from keepsail.core.baseline_contract import builtin_check_contract
from keepsail.core.canonical_record import ApprovalError
from keepsail.core.change_log import ChangeLog
from keepsail.core.check_conclusions import (
    local_record,
    make_conclusions,
    product_tree,
    require_clean_worktree,
    reusable_records,
)
from keepsail.core.clock import utc_now_iso
from keepsail.core.emit_validation import find_mixed_policy_ordering_violations
from keepsail.core.events import Actor, Event
from keepsail.core.git_diff import canonical_path
from keepsail.core.git_objects import regular_blob_text
from keepsail.core.git_subject import resolve_contract_base, resolve_contract_base_ref
from keepsail.core.paths import verification_yaml_path
from keepsail.core.reducer import derive_state
from keepsail.core.review_verdict import read_change_events
from keepsail.core.scope_match import GitScopeError, resolve_commit
from keepsail.core.shell_runner import run_command, scrubbed_environ
from keepsail.engineering.verification_config import (
    CheckSpec,
    Command,
    VerificationConfig,
    interpolate,
    load_verification_config,
    parse_verification_config,
    required_check_contract,
)
from keepsail.sensors import (
    Activity,
    ActivityType,
    Determinism,
    Sensor,
    SensorResult,
    WorkspaceContext,
)
from keepsail.store import changes
from keepsail.store.verification_results import RunArchive, new_run

if TYPE_CHECKING:
    from keepsail.sensors import SensorStatus

__all__ = [
    "BASELINE_CHECK_IDS",
    "CheckResult",
    "CheckTask",
    "VerificationRunner",
    "build_variables",
    "collect_checks",
    "collectable_check_ids",
    "make_verification_event",
    "run_check",
    "run_checks",
    "verify_data_block",
    "write_summary_json",
]

CheckStatus = Literal["pass", "fail", "spawn_error", "timeout"]


@dataclass(frozen=True)
class CheckResult:
    """Outcome of running a single verification check.

    The five core fields (`id`, `status`, `exit_code`, `duration_ms`,
    `must_pass`) mirror the runner's per-check result. Two additional fields are
    populated here because `run_check` is the natural place that knows them and
    task 8.4 needs them for its event payload + `--json` output:

    - `command`: the INTERPOLATED command actually run (placeholders such as
      `${SLUG}` already substituted). Direct argv remains an argv tuple; an
      explicit shell command remains a string. This is the value reported as
      the spec's `failed_checks[].command`.
    - `output_path`: where this check's captured output was archived, as a
      string, or `None` when nothing was archived:
        * `capture == "stdout"` → the `<id>.stdout` file path.
        * `capture == "stderr"` → the `<id>.stderr` file path.
        * `capture == "both"`   → the archive directory (both `.stdout` and
          `.stderr` live there; the directory is the addressable handle).
        * `capture == "none"`   → `None` (nothing written).
        * on timeout            → `None` (the process was killed; no output is
          archived — the ONLY no-archive outcome).
        * on spawn failure      → archived per the normal capture matrix above
          (empty stdout + a `could not run:` line on the stderr channel), so a
          failed launch is `status="spawn_error"` rather than a crash.

    Frozen: results are immutable records handed to the runner/event layer.
    """

    id: str
    status: CheckStatus
    exit_code: int
    duration_ms: int
    must_pass: bool
    command: Command
    output_path: str | None
    # The suffixes of the outputs this result archived, in order: the archive's key
    # for its content (`output_path` is display and evidence text only).
    archived: tuple[str, ...] = ()
    # What to tell the person running the command, beyond the status; never recorded.
    note: str | None = None


def run_check(
    check: CheckSpec,
    *,
    workdir: Path,
    env: dict[str, str],
    archive_dir: RunArchive,
    variables: dict[str, str],
) -> CheckResult:
    """Run a single `CheckSpec` as a subprocess and return its `CheckResult`.

    Interpolates `check.command` with `variables` (allowlist-enforced by
    `verification_config.interpolate`), executes its direct argv or explicit
    shell form in `workdir` with `check.timeout_seconds`, and archives
    stdout/stderr under `archive_dir` according to `check.capture`.

    Contracts:
        - **`env` is passed PRE-MERGED.** `run_check` hands `env` straight to
           `run_command(env=...)`, which REPLACES the entire child environment (it
          does NOT layer on top of `os.environ`). Building the
          scrubbed-`os.environ` (ambient minus `KEEPSAIL_*`) +
          `defaults.env` + `check.env` merge is the caller's job (see
          `_config_check_task` / `scrubbed_environ`). In particular, `env` MUST
          include `PATH` or PATH-resolved commands (`ls`, `sleep`, `python`, …)
          will fail to launch.
        - `workdir` is used verbatim as `cwd`; the caller is responsible for
          resolving any relative `check.workdir` to an absolute path.
        - Timeout kills the whole process tree and reaps grandchildren with a
          bounded wait (see `core.shell_runner.run_command`); the verification
          twin no longer orphans a hung workload the way `subprocess.run` did.

    Args:
        check: The check to run. `command` is interpolated; `timeout_seconds`
            and `capture` drive timeout + archiving; `id`/`must_pass` pass
            through to the result.
        workdir: Ready (caller-resolved) working directory for the subprocess.
        env: Pre-merged environment for the subprocess (replaces, not layers).
            Must include `PATH`.
        archive_dir: The run's archive that keeps `<id>.stdout` / `<id>.stderr`.
        variables: Interpolation variables for `check.command`.

    Returns:
        A `CheckResult`. On timeout, `status == "timeout"`, `exit_code == -1`,
        `output_path is None` (the only no-archive outcome). A command that
        fails to launch is `status == "spawn_error"`, `exit_code == -1`, with
        an empty stdout + a `could not run:` line archived per the normal
        capture matrix — never a raised `OSError`. `command` is always the
        interpolated command.

    Raises:
        InterpolationError: `check.command` references a non-allowlisted
            `${NAME}` placeholder (propagated from `interpolate`).
    """
    cmd = interpolate(check.command, variables)
    archive_dir.prepare()

    res = run_command(
        cmd,
        shell=check.shell,
        cwd=workdir,
        timeout=check.timeout_seconds,
        env=env,
    )
    if res.timed_out:
        return CheckResult(
            id=check.id,
            status="timeout",
            exit_code=-1,
            duration_ms=res.duration_ms,
            must_pass=check.must_pass,
            command=cmd,
            output_path=None,
        )

    if res.spawn_error is not None:
        out_text, err_text = "", f"could not run: {res.spawn_error}\n"
        status: CheckStatus = "spawn_error"
        exit_code = -1
    else:
        out_text, err_text = res.stdout, res.stderr
        status = "pass" if res.exit_code == 0 else "fail"
        exit_code = res.exit_code

    output_path: str | None = None
    archived: list[str] = []
    if check.capture in ("stdout", "both"):
        output_path = archive_dir.write_output(check.id, "stdout", out_text)
        archived.append("stdout")
    if check.capture in ("stderr", "both"):
        output_path = archive_dir.write_output(check.id, "stderr", err_text)
        archived.append("stderr")
    if check.capture == "both":
        output_path = archive_dir.text

    return CheckResult(
        id=check.id,
        status=status,
        exit_code=exit_code,
        duration_ms=res.duration_ms,
        must_pass=check.must_pass,
        command=cmd,
        output_path=output_path,
        archived=tuple(archived),
    )


# --------------------------------------------------------------------------- #
# Task 8.4 — the uniform runnable seam + the VerificationRunner sensor
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class CheckTask:
    """A single runnable unit the scheduler executes, agnostic to its source.

    The runner deals only in `CheckTask`s so the three heterogeneous layers
    (shell-subprocess config checks vs in-process baseline checks) share one
    scheduling path:

    - A config check (user `checks` / `adapter_provided`) binds `run` to a
      `run_check(...)` call with its merged env + resolved workdir captured.
    - A baseline check (Task 8.5) binds `run` to an in-process callable.

    `id` / `must_pass` are surfaced here so the scheduler can decide fail-fast
    (does a *must_pass* task's failure abort the rest?) without first invoking
    `run`.
    """

    id: str
    must_pass: bool
    run: Callable[[], CheckResult]
    timeout_seconds: int | None = None
    source: str = "unknown"


def build_variables(change_id: str, context: WorkspaceContext) -> dict[str, str]:
    """Build the `${NAME}` interpolation variables for a verification run.

    `SLUG` and `CHANGE_ID` are aliases of the change id (per the
    `verification_config` allowlist). `SPEC_PATH` / `PLAN_PATH` (HG-01) are resolved
    via the active change's framework adapter `spec_paths` (pure path derivation);
    they stay `""` when the context carries no framework, or the framework is unknown,
    or the framework has no spec/plan concept (e.g. plain).

    Args:
        change_id: The change this run is for (already None-resolved by caller).
        context: The workspace snapshot; `context.framework` drives spec/plan lookup.

    Returns:
        A mapping consumed by `interpolate` for every check `command`.
    """
    spec_path = plan_path = ""
    if context.framework:
        # Lazy import: keeps the adapters registry off the sensors module-import
        # path (the daemon imports sensors). No cycle to break since Cut B —
        # `adapters` no longer imports `sensors`. `spec_paths` is pure → daemon-safe.
        from keepsail.adapters import FrameworkAdapter
        from keepsail.adapters.registry import get_builtin

        cls = get_builtin(context.framework)
        if cls is not None and issubclass(cls, FrameworkAdapter):
            paths = cls().spec_paths(context.workspace_root, change_id)
            spec_path = paths.get("spec", "")
            plan_path = paths.get("plan", "")
    return {
        "SLUG": change_id,
        "CHANGE_ID": change_id,
        "SPEC_PATH": spec_path,
        "PLAN_PATH": plan_path,
    }


# Baseline check ids (Task 8.5). Kept as constants so `only_ids` filtering, the
# CheckTask `id`, and the `command` descriptor never drift out of sync.
_BASELINE_LIFECYCLE = "lifecycle-ordering"
_BASELINE_SCOPE = "scope-vs-plan-final"

# The 2 baseline ids, single-sourced so `baseline_check_tasks` (what runs) and
# `collectable_check_ids` (what `--check` validation reports as collectable)
# can never drift. Ordered (lifecycle → scope) to match build order.
BASELINE_CHECK_IDS: tuple[str, ...] = (
    _BASELINE_LIFECYCLE,
    _BASELINE_SCOPE,
)


def _make_baseline_result(
    check_id: str,
    *,
    passed: bool,
    must_pass: bool,
    t0: float,
    command: str,
    report: str | None,
    archive: RunArchive,
) -> CheckResult:
    """Construct a `CheckResult` for an in-process baseline.

    Exit code is SYNTHETIC (0 pass / 1 fail) — baselines are Python functions,
    not subprocesses. When `report` is non-empty it is archived to
    `archive/<check_id>.txt` and `output_path` points at it; otherwise
    `output_path` is None (nothing to report).
    """
    output_path: str | None = None
    if report:
        output_path = archive.write_output(check_id, "txt", report)
    return CheckResult(
        id=check_id,
        status="pass" if passed else "fail",
        exit_code=0 if passed else 1,
        duration_ms=int((time.perf_counter() - t0) * 1000),
        must_pass=must_pass,
        command=command,
        output_path=output_path,
        archived=("txt",) if report else (),
    )


def _baseline_lifecycle_ordering(
    change_id: str,
    *,
    context: WorkspaceContext,
    archive: RunArchive,
    log: ChangeLog,
    builtin_version: str = "keepsail-baseline/v1",
) -> CheckResult:
    """Baseline: the change's event stream has no illegal transitions.

    Integrity / tamper check — a stream where every event went through the strict
    emit-time gate cannot be out of order, so any `find_ordering_violations`
    result means the stream was hand-edited / imported unvetted / corrupted.
    Always must_pass.
    """
    t0 = time.perf_counter()
    violations = find_mixed_policy_ordering_violations(
        log, change_id,
        builtin_version=builtin_version,
        repository_root=context.workspace_root,
    )
    report = None
    if violations:
        report = (
            f"Lifecycle ordering violations for change {change_id}:\n"
            + "\n".join(
                f"  - {v.event_id} ({v.event_type}) from {v.from_state}: {v.reason}"
                for v in violations
            )
            + "\n"
        )
    return _make_baseline_result(
        _BASELINE_LIFECYCLE,
        passed=not violations,
        must_pass=True,
        t0=t0,
        command=f"builtin:{_BASELINE_LIFECYCLE}",
        report=report,
        archive=archive,
    )


def _base_label(root: Path, ref: str) -> str:
    """The name to show for the resolved base ref: `origin/main`, or `main (local branch)`."""
    if ref == "refs/remotes/origin/HEAD":
        # Show the branch the remote's default points at, not the pointer.
        proc = subprocess.run(["git", "symbolic-ref", "--quiet", ref], cwd=root,
                              capture_output=True)
        ref = proc.stdout.decode("utf-8", errors="replace").rstrip("\r\n") or ref
    if ref.startswith("refs/heads/"):
        return f"{ref[len('refs/heads/'):]} (local branch)"
    return ref.removeprefix("refs/remotes/")


def _own_changed_paths(root: Path, base: str) -> list[str]:
    """Paths changed on HEAD since its common ancestor with `base`, exactly as Git names them.

    `-z` turns off Git's quoting of non-ASCII names, and the bytes are decoded as UTF-8
    whatever the system encoding is. A name that is not UTF-8 cannot be declared in a
    scope; it is listed with replacement characters.
    """
    proc = subprocess.run(["git", "diff", "--name-only", "-z", f"{base}...HEAD"], cwd=root,
                          capture_output=True, check=True)
    return [name.decode("utf-8", errors="replace") for name in proc.stdout.split(b"\0") if name]


def _shown_path(path: str) -> str:
    """A path as one readable line: names with control or separator characters are escaped."""
    return path if path.isprintable() else repr(path)


def _baseline_scope_vs_plan(
    change_id: str,
    *,
    context: WorkspaceContext,
    archive: RunArchive,
    log: ChangeLog,
) -> CheckResult:
    """Baseline (advisory): this branch's own changes fall within the declared plan scope.

    Compares the plan's declared `scope.files` with the files changed on this branch
    since its common ancestor with the trusted base (`resolve_contract_base_ref`: the
    remote's default branch, else `origin/main`, else a local `main`), so files merged in
    from that base are not listed however old the local `main` is. The report and the note
    name the base. A changed file that no declared entry names exactly is drift. Empty
    declared scope OR no changed files → pass.

    Advisory (must_pass=False), mirroring the `scope_drift_detected` warning
    nature (sensor-gate §3.1.4): drift never fails the verdict, and it is shown as
    `warning` (`_shown_status`).

    Graceful degradation: if there is no base or git cannot compare with it, the check
    CANNOT assert drift, so it returns pass with an explanatory note rather than
    crying wolf or crashing.
    """
    t0 = time.perf_counter()

    def result(*, passed: bool, report: str | None, note: str | None) -> CheckResult:
        return replace(
            _make_baseline_result(
                _BASELINE_SCOPE, passed=passed, must_pass=False, t0=t0,
                command=f"builtin:{_BASELINE_SCOPE}", report=report, archive=archive),
            note=note)

    states = derive_state(log)
    cs = states.get(change_id)
    declared_files = list(cs.scope.get("files", [])) if cs is not None else []
    if not declared_files:
        return result(passed=True, report=None, note=None)

    root = context.workspace_root
    try:
        # Git inherits the full ambient env (no `env=`), unlike the check subprocess
        # which uses `scrubbed_environ()`. Safe here: git reads no
        # `KEEPSAIL_*` and spawns no harness hooks. If a future baseline
        # shells out to a harness-aware tool, route it through the scrubbed env.
        ref, base = resolve_contract_base_ref(root)
        compared = f"{_base_label(root, ref)} at {base[:12]}"
        changed = _own_changed_paths(root, base)
    except (ApprovalError, GitScopeError, subprocess.CalledProcessError, OSError) as e:
        # Cannot determine the diff (git missing / no base ref / no common ancestor /
        # not a repo): do NOT cry wolf. Pass with a note.
        reason = ("Git could not compare HEAD with the base"
                  if isinstance(e, subprocess.CalledProcessError) else str(e))
        skipped = (f"{_BASELINE_SCOPE} skipped for change {change_id}: no comparison was made "
                   f"({reason}). Cannot assert scope drift; treating as pass.")
        return result(passed=True, report=skipped + "\n", note=f"note: {skipped}")

    # Canonical-path SET MEMBERSHIP — the same matcher the merge gate uses
    # (`engineering.attestation.verify_attestations`), not the segment-aware prefix
    # matcher in `core.scope_match`. Under prefix matching a declared `tests/` covered
    # `tests/unit/x.py` here while the gate produced one blocker per file, so a clean
    # local `verify` promised something the merge boundary refused. The loose side was
    # aligned to the strict one, never the reverse: loosening the gate so a `src/`
    # entry covered everything beneath it would be a fail-open widening.
    #
    # Same matcher, DIFFERENT VERDICT, and the difference runs both ways — do not read
    # this check as a preview of `attest verify`:
    #
    # - stricter here: the gate unions the coverage of every newly added attestation
    #   and exempts `.harness/attestations/*.jsonl` from subjects, so this baseline can
    #   report drift the gate would let through;
    # - LOOSER here, on renames: `git diff --name-only` emits only a rename's
    #   destination path, while `cli.attest` runs `git diff --name-status` and the gate
    #   makes BOTH paths of an `R` entry subjects. A rename whose source path is
    #   undeclared passes this check and is refused at the merge boundary.
    #
    # So a clean report is not a promise about the gate in either direction.
    declared_set = {canonical_path(d) for d in declared_files}
    drifted = [f for f in changed if canonical_path(f) not in declared_set]
    if not drifted:
        summary = (f"compared with {compared}: {len(changed)} changed file(s) on this branch, "
                   "none outside scope.files")
        return result(passed=True, report=summary + "\n",
                      note=f"note: {_BASELINE_SCOPE} {summary}")
    listed = "\n".join(f"  - {_shown_path(f)}" for f in drifted)
    report = (
        f"Files outside the initial scope.files estimate "
        f"(advisory comparison only, not an approval or attestation verdict) "
        f"for change {change_id}, compared with {compared}:\n"
        + listed
        + "\ndeclared scope.files:\n"
        + "\n".join(f"  - {d}" for d in declared_files)
        + "\nWith the active external-evidence contract, within-approval additions "
        "update implementation assessment/coverage; file additions alone do not "
        "require new plan approval. Attestation checks actual coverage and current "
        "evidence separately. Historical contracts retain their original rules.\n"
    )
    return result(passed=False, report=report,
                  note=(f"warning: {_BASELINE_SCOPE} compared with {compared}: {len(drifted)} "
                        f"changed file(s) outside scope.files (advisory):\n{listed}"))


def baseline_check_tasks(
    cfg: VerificationConfig,
    *,
    context: WorkspaceContext,
    archive: RunArchive,
    variables: dict[str, str],
    only_ids: list[str] | None = None,
    builtin_version: str = "keepsail-baseline/v1",
    log: ChangeLog | None = None,
) -> list[CheckTask]:
    """Build the baseline-layer `CheckTask`s (Task 8.5): the 2 in-process checks.

    The 2 baselines are pure-Python (not subprocesses):
        - `lifecycle-ordering` — must_pass (integrity/tamper check).
        - `scope-vs-plan-final` — advisory (must_pass=False; scope-drift warning).

    Each baseline's `must_pass` is computed HERE (at build time) so the
    `run_checks` scheduler's fail-fast logic sees the correct flag before it ever
    calls `run`. Each `CheckTask.run` is a zero-arg closure; per-baseline values
    are bound via default args to dodge late-binding.

    `cfg` is accepted (but not read) for call-site uniformity with
    `_config_check_task` and future use (e.g. a future per-repo base-branch
    setting feeding the scope baseline); keep it for signature stability.

    `change_id` comes from `variables["CHANGE_ID"]` (set by `build_variables`).
    `only_ids` filtering happens both here (skip building skipped baselines) and
    again in `collect_checks` — building is cheap (no work runs until `.run()`),
    so the local filter just avoids constructing tasks the caller will drop.

    Returns:
        The baseline `CheckTask`s surviving the `only_ids` filter, in fixed order
        (lifecycle → scope).
    """
    change_id = variables.get("CHANGE_ID") or variables.get("SLUG") or ""
    wanted = set(only_ids) if only_ids is not None else None

    def _included(check_id: str) -> bool:
        return wanted is None or check_id in wanted

    # Both baselines derive from one view of the Change's log: the run's view when
    # the caller passes it (`verify` reads the log once), else one read here.
    tasks: list[CheckTask] = []
    if not (_included(_BASELINE_LIFECYCLE) or _included(_BASELINE_SCOPE)):
        return tasks
    view = log if log is not None else changes.read(context.workspace_root, change_id)

    # Each `_run` binds its per-baseline values via default args to dodge
    # late-binding (mirrors `_config_check_task`). Named defs (not lambdas) so
    # mypy can infer the `Callable[[], CheckResult]` type.
    if _included(_BASELINE_LIFECYCLE):

        def _run_lifecycle(
            change_id: str = change_id,
            context: WorkspaceContext = context,
            archive: RunArchive = archive,
            view: ChangeLog = view,
        ) -> CheckResult:
            return _baseline_lifecycle_ordering(change_id, context=context, archive=archive,
                                                log=view, builtin_version=builtin_version)

        tasks.append(CheckTask(id=_BASELINE_LIFECYCLE, must_pass=True, run=_run_lifecycle,
                               source="baseline"))

    if _included(_BASELINE_SCOPE):

        def _run_scope(
            change_id: str = change_id,
            context: WorkspaceContext = context,
            archive: RunArchive = archive,
            view: ChangeLog = view,
        ) -> CheckResult:
            return _baseline_scope_vs_plan(change_id, context=context, archive=archive, log=view)

        tasks.append(CheckTask(id=_BASELINE_SCOPE, must_pass=False, run=_run_scope,
                               source="baseline"))

    return tasks


def _config_check_task(
    spec: CheckSpec,
    *,
    context: WorkspaceContext,
    cfg: VerificationConfig,
    archive: RunArchive,
    variables: dict[str, str],
    source: str,
) -> CheckTask:
    """Wrap one config `CheckSpec` as a `CheckTask` bound to a `run_check` call.

    Resolves the per-check workdir + merges the three env layers at BIND time
    (scrubbed `os.environ` < `defaults.env` < `spec.env`) so the closure captures
    concrete values, then binds them via default args to dodge Python's
    late-binding-in-loops trap (the `spec=spec, ...` defaults snapshot per-
    iteration values). The base layer is `scrubbed_environ()` (ambient minus
    `KEEPSAIL_*`) so an exported harness knob cannot leak into the check
    subprocess; a knob explicitly declared in `defaults.env`/`spec.env` still
    layers on top and is preserved.
    """
    resolved = (context.workspace_root / spec.workdir).resolve()
    merged_env = {**scrubbed_environ(), **cfg.defaults.env, **spec.env}

    # The default args snapshot this iteration's values to dodge late-binding.
    # `spec`/`workdir`/`env` are per-task-fresh, but `archive` and `variables`
    # are the SAME objects shared across every task in a `collect_checks` pass
    # — they MUST be treated read-only here (interpolate/run_check only read
    # them; never mutate them in `_run`). Not MappingProxyType so the
    # `dict[str, str]` annotations stay honest; the read-only-ness is by
    # contract, not enforced.
    def _run(
        spec: CheckSpec = spec,
        workdir: Path = resolved,
        env: dict[str, str] = merged_env,
        archive_dir: RunArchive = archive,
        variables: dict[str, str] = variables,
    ) -> CheckResult:
        return run_check(
            spec,
            workdir=workdir,
            env=env,
            archive_dir=archive_dir,
            variables=variables,
        )

    return CheckTask(id=spec.id, must_pass=spec.must_pass, run=_run,
                     timeout_seconds=spec.timeout_seconds, source=source)


def collect_checks(
    cfg: VerificationConfig,
    *,
    context: WorkspaceContext,
    archive: RunArchive,
    variables: dict[str, str],
    layer: str | None = None,
    only_ids: list[str] | None = None,
    builtin_version: str = "keepsail-baseline/v1",
    log: ChangeLog | None = None,
) -> list[CheckTask]:
    """Collect runnable `CheckTask`s across the three verification layers.

    Layer order is baseline → framework_adapter (adapter_provided) → user
    (`checks`). Each layer is included only when (a) its `cfg.layers.*` enable
    flag is set AND (b) it is not filtered out by `layer`.

    Args:
        cfg: The loaded verification config.
        context: Workspace snapshot (used to resolve check workdirs).
        archive: Per-run archive dir handed to every check's `run`.
        variables: Interpolation variables for config-check commands.
        layer: If given, restrict to a single layer — one of `"baseline"`,
            `"adapter"`, `"user"`. The selected layer is STILL gated by its
            enable flag (a disabled layer yields nothing even if named here).
        only_ids: If given, keep only checks whose `id` is in this list (applied
            across whichever layers survive the `layer` filter).

    Returns:
        The `CheckTask`s to run, in layer order.
    """
    want_baseline = layer in (None, "baseline")
    want_adapter = layer in (None, "adapter")
    want_user = layer in (None, "user")

    tasks: list[CheckTask] = []

    if want_baseline and cfg.layers.baseline:
        tasks.extend(
            baseline_check_tasks(
                cfg,
                context=context,
                archive=archive,
                variables=variables,
                only_ids=only_ids,
                builtin_version=builtin_version,
                log=log,
            )
        )

    if want_adapter and cfg.layers.framework_adapter:
        tasks.extend(
            _config_check_task(spec, context=context, cfg=cfg, archive=archive, variables=variables,
                               source="adapter:" + (spec.provided_by or "<unidentified>"))
            for spec in cfg.adapter_provided if spec.ci is None
        )

    if want_user and cfg.layers.user_checks:
        tasks.extend(
            _config_check_task(spec, context=context, cfg=cfg, archive=archive, variables=variables,
                               source="user")
            for spec in cfg.checks if spec.ci is None
        )

    if only_ids is not None:
        # Unknown `--check` ids (a typo'd `--check name` that would silently run
        # 0 checks) are rejected up-front by the CLI via `collectable_check_ids`
        # BEFORE dispatch, so by the time we get here every requested id is known
        # to be collectable; this just applies the filter.
        wanted = set(only_ids)
        tasks = [t for t in tasks if t.id in wanted]

    return tasks


def collectable_check_ids(cfg: VerificationConfig, *, layer: str | None = None) -> set[str]:
    """The set of check ids `collect_checks` WOULD collect for `cfg` + `layer`.

    Mirrors `collect_checks`'s layer selection exactly: a layer contributes its
    ids only when (a) its `cfg.layers.*` enable flag is set AND (b) it is not
    filtered out by `layer`. Used by the `verify` / `done` CLI to validate
    `--check <id>` BEFORE dispatch so a typo (or a baseline id requested under
    `--layer user`) is a clean EXIT_VALIDATION rather than a vacuous pass.

    Baseline ids come from the single-sourced `BASELINE_CHECK_IDS` (same source
    `baseline_check_tasks` builds from) so the two can never drift.

    Args:
        cfg: The loaded verification config.
        layer: Optional single-layer restriction — one of `"baseline"`,
            `"adapter"`, `"user"` — STILL gated by the layer's enable flag.

    Returns:
        Every check id collectable under the given `cfg` + `layer` filter.
    """
    want_baseline = layer in (None, "baseline")
    want_adapter = layer in (None, "adapter")
    want_user = layer in (None, "user")

    ids: set[str] = set()
    if want_baseline and cfg.layers.baseline:
        ids.update(BASELINE_CHECK_IDS)
    if want_adapter and cfg.layers.framework_adapter:
        ids.update(spec.id for spec in cfg.adapter_provided if spec.ci is None)
    if want_user and cfg.layers.user_checks:
        ids.update(spec.id for spec in cfg.checks if spec.ci is None)
    return ids


def run_checks(
    tasks: list[CheckTask],
    *,
    mode: str,
    max_workers: int,
    fail_fast: bool,
    progress: Callable[[CheckTask, CheckResult | None], None] | None = None,
) -> list[CheckResult]:
    """Execute `tasks` and return their `CheckResult`s.

    Scheduling:
        - `mode == "parallel"` → a bounded `ThreadPoolExecutor(max_workers)`.
        - `mode == "sequential"` → tasks run in order on the calling thread.

    Fail-fast (`fail_fast=True`): once the FIRST *must_pass* check FAILS (status
    != "pass"), remaining work is abandoned. In SEQUENTIAL mode the loop simply
    breaks, so no further check runs. In PARALLEL mode the cancellation is
    BEST-EFFORT: futures are collected in submission order, so by the time a
    must_pass failure is observed most pending futures have already started (or
    finished) and `future.cancel()` is a no-op for them — it only truly cancels
    the BACKLOG beyond `max_workers` (i.e. tasks still queued, never started).
    For tasks already running/done, fail-fast in parallel mode primarily
    SUPPRESSES REPORTING of their results rather than saving subprocess work.
    This mirrors `SensorDispatcher._run_all`'s `future.cancel()` stance: running
    futures cannot be killed in CPython and complete on their own, but their
    results are dropped. Results are returned in task-submission order for
    determinism, regardless of completion order.

    Args:
        tasks: The runnable units (already filtered by `collect_checks`).
        mode: `"parallel"` or `"sequential"` (from `execution.mode`).
        max_workers: Thread-pool bound for parallel mode (`execution.max_parallelism`).
        fail_fast: Abort remaining checks after a must_pass failure (`execution.fail_fast`).

    Returns:
        One `CheckResult` per task whose result was collected, in submission
        order. Under parallel + fail_fast this may be FEWER than the number of
        tasks that actually executed (already-run-but-dropped checks aren't
        returned); see the best-effort note above.
    """
    def run_task(task: CheckTask) -> CheckResult:
        if progress is not None:
            progress(task, None)
        result = task.run()
        if progress is not None:
            progress(task, result)
        return result

    if not tasks:
        return []

    if mode == "sequential":
        results: list[CheckResult] = []
        for task in tasks:
            result = run_task(task)
            results.append(result)
            if fail_fast and result.must_pass and result.status != "pass":
                break
        return results

    # Parallel. Submit all, collect in submission order, and on a must_pass
    # failure best-effort-cancel any not-yet-started futures. Only the backlog
    # beyond max_workers is ever truly cancelled; futures already running/done
    # complete on their own and we simply drop (stop collecting) their results.
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        # Each task runs in a copy of the caller's context, so the operation's
        # Git fact scope applies inside the pool (one copy per task: a context
        # cannot be entered by two threads at once).
        futures = [pool.submit(contextvars.copy_context().run, run_task, task)
                   for task in tasks]
        parallel_results: list[CheckResult] = []
        aborted = False
        for future in futures:
            if aborted:
                future.cancel()
                continue
            result = future.result()
            parallel_results.append(result)
            if fail_fast and result.must_pass and result.status != "pass":
                aborted = True
        return parallel_results


def _shown_status(result: CheckResult) -> str:
    """The status to show: scope drift is a `warning`, everything else as it is.

    Display only. Recorded check conclusions keep `fail`: the merge gate reads them with
    the target branch's code, which knows a fixed set of statuses (`conclusion_shape`).
    """
    if result.command == f"builtin:{_BASELINE_SCOPE}" and result.status == "fail":
        return "warning"
    return result.status


def _notes(results: list[CheckResult]) -> tuple[str, ...]:
    return tuple(r.note for r in results if r.note)


def write_summary_json(
    archive: RunArchive,
    results: list[CheckResult],
    verdict: str,
) -> None:
    """Write the per-run `summary.json` into `archive` (creating parents).

    Writes ONLY `archive/summary.json` (no separate verdict.json). The file
    carries the run verdict, run metadata, and one row per check.

    Caveat: under parallel + fail_fast, `checks_run` is a LOWER BOUND — checks
    that already completed but whose results were dropped on a must_pass failure
    are NOT counted (see `run_checks`), not a count of every check that executed.
    The verdict is unaffected (the failing must_pass check is always collected).

    Note: the summary's `generated_at` is a WRITE-time timestamp (when this
    function runs, i.e. after all checks finish). It differs from the archive
    directory's `ts` component (the run-START time) by the run duration.

    Args:
        archive: The run's archive (`store.verification_results.new_run`).
        results: Every `CheckResult` produced this run.
        verdict: `"passed"` or `"failed"`.
    """
    summary = {
        "verdict": verdict,
        "generated_at": utc_now_iso(),
        "checks_run": len(results),
        "results": [
            {
                "id": r.id,
                "status": _shown_status(r),
                "exit_code": r.exit_code,
                "duration_ms": r.duration_ms,
                "must_pass": r.must_pass,
                "command": r.command,
                "output_path": r.output_path,
            }
            for r in results
        ],
    }
    archive.write_summary(summary)


def verify_data_block(
    change_id: str,
    results: list[CheckResult],
    archive: RunArchive,
    workspace_root: Path,
) -> dict[str, Any]:
    """Build the FROZEN `verify --json` data block (cli-command-surface §3.4).

    Returned verbatim as `SensorResult.details`. Keys are a frozen contract —
    do NOT add/rename/reorder downstream-visible keys.

    Paths are REPO-RELATIVE to `workspace_root` (cli-command-surface §3.4: the
    schema example + the human error line both use a
    `.harness/verification-results/<change>/<ts>/...` repo-relative path with no
    leading slash). The on-disk archive and the internal `CheckResult.output_path`
    stay absolute; ONLY this frozen `--json` surface is relativized. A path that
    somehow falls OUTSIDE `workspace_root` is left as-is (via `os.path.relpath`,
    which yields a `../`-style path rather than raising) — defensive, not
    expected in practice.

    Caveat: under parallel + fail_fast, `checks_run` is a LOWER BOUND — checks
    that already completed but whose results were dropped on a must_pass failure
    are NOT counted (see `run_checks`). It is not a count of every check that
    executed. The VERDICT is unaffected: the failing must_pass check that
    triggered the abort is always collected, so `all_pass_must` stays correct.

    Returns:
        `{change_id, all_pass_must, checks_run, results[...], summary_path}` where
        each result row is `{id, status, exit_code, duration_ms, must_pass,
        output_path}` (`output_path` repo-relative or `None`) and `summary_path`
        is the repo-relative path to `archive/summary.json`. `status` is `_shown_status`.
    """
    return {
        "change_id": change_id,
        "all_pass_must": _all_pass_must(results),
        "checks_run": len(results),
        "results": [
            {
                "id": r.id,
                "status": _shown_status(r),
                "exit_code": r.exit_code,
                "duration_ms": r.duration_ms,
                "must_pass": r.must_pass,
                "output_path": _repo_relative(r.output_path, workspace_root),
            }
            for r in results
        ],
        "summary_path": _repo_relative(archive.summary_text, workspace_root),
    }


def _repo_relative(path: str | None, workspace_root: Path) -> str | None:
    """Return `path` relative to `workspace_root` (repo-relative, no leading `/`).

    `None` passes through unchanged (an un-archived check's `output_path`). Uses
    `os.path.relpath` so a path outside the root degrades to a `../`-style
    relative path instead of raising — the frozen `--json` contract must never
    crash on an unexpected absolute path.
    """
    if path is None:
        return None
    return Path(os.path.relpath(path, workspace_root)).as_posix()


def make_verification_event(
    evt_type: Literal["verification_passed", "verification_failed"],
    change_id: str,
    results: list[CheckResult],
    archive: RunArchive,
    conclusions: dict[str, Any] | None = None,
) -> Event:
    """Build the `verification_passed` / `verification_failed` event to emit.

    Payloads match sensor-gate §3.1.3 EXACTLY:

    - `verification_passed`: `{"checks_run", "all_pass_must"}`.
    - `verification_failed`: `{"failed_checks": [{"id","command","exit_code",
      "output_path","status"}], "suggested_fix"}` — one entry per *must_pass*
      check that did not pass; `status` is the runner status (`fail`, `timeout`
      or `spawn_error`; added later, so older events lack it).

    The dispatcher (`SensorDispatcher._handle`) STAMPS `event_id` (when blank),
    `timestamp` (when blank), and ALWAYS overwrites `actor`. So we leave
    `event_id`/`timestamp` empty and pass a placeholder `actor` the dispatcher
    discards. We DO set `type`, `change_id`, `framework`, and `payload` (the
    fields `_handle` copies straight through from the sensor's emit_events).

    Args:
        evt_type: `"verification_passed"` or `"verification_failed"`.
        change_id: The run's change id (becomes `Event.change_id`).
        results: Every `CheckResult` from the run.
        archive: Per-run archive dir (reserved; not in either payload).
        conclusions: For a Change with an effective plan approval, the
            `check-conclusions/v1` object bound to the checked product tree.

    Returns:
        The `Event` for `SensorResult.emit_events`.
    """
    if evt_type == "verification_passed":
        payload: dict[str, Any] = {
            "checks_run": len(results),
            "all_pass_must": _all_pass_must(results),
        }
    else:
        failed = [r for r in results if r.must_pass and r.status != "pass"]
        payload = {
            "failed_checks": [
                {
                    "id": r.id,
                    "command": r.command,
                    "exit_code": r.exit_code,
                    "output_path": r.output_path,
                    "status": r.status,
                }
                for r in failed
            ],
            "suggested_fix": (
                "Re-run the failed checks locally, fix the underlying issues, "
                "then re-run `keepsail verify`."
            ),
        }
    if conclusions is not None:
        payload["check_conclusions"] = conclusions

    return Event(
        # event_id / timestamp left blank — the dispatcher stamps them.
        event_id="",
        type=evt_type,
        change_id=change_id,
        timestamp="",
        # actor is ALWAYS overwritten by the dispatcher; placeholder only.
        actor=Actor(type="sensor", identifier="verification-runner"),
        framework="plain",
        payload=payload,
    )


def _all_pass_must(results: list[CheckResult]) -> bool:
    """True iff every *must_pass* check passed (advisory checks are ignored)."""
    return all(r.status == "pass" for r in results if r.must_pass)


class VerificationRunner(Sensor):
    """Sensor that runs `.harness/verification.yaml` checks and emits a verdict.

    Triggered by the `cli_verify` activity (the `verify` CLI command; `done` no
    longer runs project checks). Loads the config, collects `CheckTask`s across the three
    layers (in-process `baseline` / adapter-provided / user `checks`), runs them
    per `execution.{mode,max_parallelism,fail_fast}`, archives a `summary.json`,
    and emits `verification_passed` / `verification_failed`.

    The verdict is `passed` iff EVERY *must_pass* check passed; advisory
    (`must_pass: false`) checks never fail the run.
    """

    name: ClassVar[str] = "verification-runner"
    version: ClassVar[str] = "0.1.0"
    triggers_on_events: ClassVar[tuple[str, ...]] = ()
    triggers_on_activities: ClassVar[tuple[ActivityType, ...]] = ("cli_verify",)
    determinism: ClassVar[Determinism] = "computational"

    def __init__(
        self, progress: Callable[[CheckTask, CheckResult | None], None] | None = None,
    ) -> None:
        self.progress = progress

    def check(self, trigger: Event | Activity, context: WorkspaceContext) -> SensorResult:
        change_id = getattr(trigger, "change_id", None) or context.active_change_id
        if change_id is None:
            # Defensive: no change to verify (neither the trigger nor the
            # workspace context carries one). Fail loudly without crashing.
            return SensorResult(
                status="fail",
                summary="verification skipped: no change_id available",
            )

        root = context.workspace_root
        # One view of the Change's log for the whole run: the approval, the reusable
        # conclusions and both baseline checks are derived from it (the command's
        # own view when the caller passes it in the context).
        held = context.change_log
        log = (held if held is not None and held.change_id == change_id
               else changes.read(root, change_id))
        state_before = derive_state(log).get(change_id)
        approval_before = state_before.effective_approval if state_before is not None else None
        trusted_base: str | None = None
        builtin_version = "keepsail-baseline/v1"
        if isinstance(approval_before, dict):
            try:
                trusted_base = resolve_contract_base(root)
                config_text = regular_blob_text(root, trusted_base, ".harness/verification.yaml")
                cfg = parse_verification_config(config_text)
                from keepsail.core.strict_yaml import parse_unique_yaml

                policy = parse_unique_yaml(regular_blob_text(
                    root, trusted_base, ".harness/review-recognition.yaml"
                ))
                if isinstance(policy, dict) and policy.get("version") == "review-recognition/v2":
                    from keepsail.core.effective_policy import load_effective_v2

                    snapshot = load_effective_v2(root, trusted_base)
                    builtin_version = snapshot.policy.builtin_checks_version
            except (ApprovalError, GitScopeError, OSError, ValueError) as exc:
                return SensorResult(status="fail",
                                    summary=f"trusted verification config unavailable: {exc}")
        else:
            from keepsail.core.effective_policy import recognition_contract_active

            try:
                if recognition_contract_active(root):
                    return SensorResult(status="fail", summary="active review recognition requires "
                                        "an effective plan approval")
            except ApprovalError as exc:
                return SensorResult(status="fail", summary=f"review recognition unavailable: {exc}")
            cfg = load_verification_config(verification_yaml_path(root))
        variables = build_variables(change_id, context)
        payload = getattr(trigger, "payload", {}) or {}
        layer = payload.get("layer")
        only_ids = payload.get("checks")
        if only_ids is not None:
            if (not isinstance(only_ids, list) or not only_ids
                    or any(not isinstance(item, str) for item in only_ids)):
                return SensorResult(status="fail", summary="invalid selected verification checks")
            unknown = sorted(set(only_ids) - collectable_check_ids(cfg, layer=layer))
            if unknown:
                message = "no such trusted check: " + ", ".join(unknown)
                return SensorResult(status="fail", summary=message)

        if isinstance(approval_before, dict) and trusted_base is not None:
            return self._verify_new_contract(
                trigger, context, cfg, change_id=change_id, trusted_base=trusted_base,
                builtin_version=builtin_version, variables=variables, layer=layer,
                only_ids=only_ids, rerun=payload.get("rerun") is True, log=log)

        archive = new_run(root, change_id)
        tasks = collect_checks(cfg, context=context, archive=archive, variables=variables,
                               layer=layer, only_ids=only_ids, builtin_version=builtin_version,
                               log=log)
        results = run_checks(tasks, mode=cfg.execution.mode,
                             max_workers=cfg.execution.max_parallelism,
                             fail_fast=cfg.execution.fail_fast, progress=self.progress)
        must_pass_failed = [r for r in results if r.must_pass and r.status != "pass"]
        verdict = "passed" if not must_pass_failed else "failed"
        write_summary_json(archive, results, verdict)
        evt_type: Literal["verification_passed", "verification_failed"] = (
            "verification_passed" if verdict == "passed" else "verification_failed"
        )
        status: SensorStatus = "pass" if verdict == "passed" else "fail"
        return SensorResult(
            status=status,
            summary=(f"verification {verdict} ({len(results)} checks, "
                     f"{len(must_pass_failed)} failed)"),
            details=verify_data_block(change_id, results, archive, root),
            notes=_notes(results),
            emit_events=[make_verification_event(evt_type, change_id, results, archive)],
        )

    def _verify_new_contract(
        self, trigger: Event | Activity, context: WorkspaceContext, cfg: VerificationConfig, *,
        change_id: str, trusted_base: str, builtin_version: str, variables: dict[str, str],
        layer: str | None, only_ids: list[str] | None, rerun: bool, log: ChangeLog,
    ) -> SensorResult:
        """Run the trusted LOCAL checks for the committed product content and record conclusions.

        The worktree must be clean at the start and at the end, and HEAD must not
        move: the conclusions are bound to HEAD's product tree.  The observation
        boundary is these two snapshots -- a change made and reverted during the
        run is not observable.  A passing local conclusion already recorded for
        the same product tree and the same check definition is reused, not rerun
        (``rerun`` forces execution); CI-sourced checks are never run here.

        A partial run (``--layer`` / ``--check``) records nothing, so it needs
        no clean worktree and reuses nothing: it only runs the selected trusted checks.
        """
        root = context.workspace_root
        if layer is not None or only_ids is not None:
            return self._run_partial(context, cfg, change_id=change_id,
                                     builtin_version=builtin_version, variables=variables,
                                     layer=layer, only_ids=only_ids, log=log)
        try:
            checked_commit = resolve_commit(root)
            require_clean_worktree(root)
            tree = product_tree(root, checked_commit)
            contract = required_check_contract(cfg)
            definitions = {(row["source"], row["id"]): row for row in [
                *contract["checks"], *builtin_check_contract(builtin_version)["checks"]]}
        except (ApprovalError, GitScopeError, OSError, ValueError) as exc:
            return SensorResult(status="fail", summary=f"verification not started: {exc}")
        events = read_change_events(log, change_id)
        reusable = {} if rerun else reusable_records(events, tree, origin="local")

        archive = new_run(root, change_id)
        tasks = collect_checks(cfg, context=context, archive=archive, variables=variables,
                               layer=layer, only_ids=only_ids, builtin_version=builtin_version,
                               log=log)
        reused: list[dict[str, Any]] = []
        to_run: list[CheckTask] = []
        for task in tasks:
            row = definitions.get((task.source, task.id))
            key = (task.source, task.id, row["definition_digest"]) if row else None
            if task.source != "baseline" and key is not None and key in reusable:
                reused.append(reusable[key])
            else:
                to_run.append(task)
        results = run_checks(to_run, mode=cfg.execution.mode,
                             max_workers=cfg.execution.max_parallelism,
                             fail_fast=cfg.execution.fail_fast, progress=self.progress)
        must_pass_failed = [r for r in results if r.must_pass and r.status != "pass"]
        verdict = "passed" if not must_pass_failed else "failed"
        write_summary_json(archive, results, verdict)
        details = verify_data_block(change_id, results, archive, root)
        notes = _notes(results)
        reuse_note = f"; {len(reused)} reused from earlier runs" if reused else ""
        summary = (f"verification {verdict} ({len(results)} checks, "
                   f"{len(must_pass_failed)} failed){reuse_note}")
        try:
            require_clean_worktree(root)
            unchanged = (resolve_commit(root) == checked_commit
                         and resolve_contract_base(root, fresh=True) == trusted_base)
        except (ApprovalError, GitScopeError) as exc:
            return SensorResult(status="fail", details=details, notes=notes,
                                summary=f"{summary}; no conclusion recorded: {exc}")
        if not unchanged:
            return SensorResult(status="fail", details=details, notes=notes,
                                summary=f"{summary}; no conclusion recorded: HEAD or the trusted "
                                        "base moved during verification")
        records = [*reused]
        for task, result in zip(to_run, results, strict=False):
            row = definitions.get((task.source, task.id))
            if row is None:
                continue  # an advisory project check has no trusted definition
            records.append(local_record(
                source=task.source, check_id=task.id, checked_commit=checked_commit,
                definition_digest=row["definition_digest"],
                result={"id": result.id, "status": result.status,
                        "exit_code": result.exit_code, "duration_ms": result.duration_ms,
                        "must_pass": result.must_pass,
                        "output_digest": archive.output_digest(result.id,
                                                               result.archived)}))
        local_keys = {(record["source"], record["id"]) for record in records}
        for key, record in reusable_records(events, tree, origin="ci").items():
            row = definitions.get(key[:2])
            if (key[:2] not in local_keys and row is not None
                    and row["definition_digest"] == key[2]):
                records.append(record)
        conclusions = make_conclusions(checked_commit=checked_commit, tree=tree,
                                       trusted_base=trusted_base, contract=contract,
                                       builtin_version=builtin_version, records=records)
        evt_type: Literal["verification_passed", "verification_failed"] = (
            "verification_passed" if verdict == "passed" else "verification_failed"
        )
        return SensorResult(
            status="pass" if verdict == "passed" else "fail",
            summary=summary,
            details=details,
            notes=notes,
            emit_events=[make_verification_event(evt_type, change_id, results, archive,
                                                 conclusions=conclusions)],
        )

    def _run_partial(
        self, context: WorkspaceContext, cfg: VerificationConfig, *, change_id: str,
        builtin_version: str, variables: dict[str, str], layer: str | None,
        only_ids: list[str] | None, log: ChangeLog,
    ) -> SensorResult:
        root = context.workspace_root
        archive = new_run(root, change_id)
        tasks = collect_checks(cfg, context=context, archive=archive, variables=variables,
                               layer=layer, only_ids=only_ids, builtin_version=builtin_version,
                               log=log)
        results = run_checks(tasks, mode=cfg.execution.mode,
                             max_workers=cfg.execution.max_parallelism,
                             fail_fast=cfg.execution.fail_fast, progress=self.progress)
        must_pass_failed = [r for r in results if r.must_pass and r.status != "pass"]
        verdict = "passed" if not must_pass_failed else "failed"
        write_summary_json(archive, results, verdict)
        status: SensorStatus = "pass" if verdict == "passed" else "fail"
        return SensorResult(
            status=status, details=verify_data_block(change_id, results, archive, root),
            notes=_notes(results),
            summary=(f"partial verification {verdict} ({len(results)} checks, "
                     f"{len(must_pass_failed)} failed); no lifecycle verification recorded"),
            suggested_action="Run all required checks for completion.")

