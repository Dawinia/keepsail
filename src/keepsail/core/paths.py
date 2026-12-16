"""Path resolution helpers for keepsail.

Every CLI command + sensor + adapter that touches the workspace needs to find
the `.harness/` directory. `find_harness_root` walks up from a given path
(usually cwd) until it finds the directory or hits the filesystem root.

Per cli-command-surface §3.1 (workspace resolution) + lifecycle-event-model
§2 (canonical file locations under `.harness/`).
"""

import os
import stat
from pathlib import Path


def path_mode(path: Path, *, follow: bool = True) -> int | None:
    """The `st_mode` of what is at PATH (of a link itself when not FOLLOW), None when
    nothing is there. Any other failure raises: what cannot be looked at is not absent,
    as `os.path.exists` and, depending on the Python version, `Path.exists` and
    `Path.is_file` report it."""
    try:
        return os.stat(path, follow_symlinks=follow).st_mode
    except (FileNotFoundError, NotADirectoryError):
        return None


def file_at(path: Path) -> bool:
    """`Path.is_file`, raising when that cannot be told (`path_mode`)."""
    mode = path_mode(path)
    return mode is not None and stat.S_ISREG(mode)


def directory_at(path: Path) -> bool:
    """`Path.is_dir`, raising when that cannot be told (`path_mode`)."""
    mode = path_mode(path)
    return mode is not None and stat.S_ISDIR(mode)


class HarnessNotInitialized(RuntimeError):
    """Raised when no `.harness/` directory is found walking up from start.

    CLI callers should map this exception to exit code 3 (EXIT_NO_CONFIG) per
    cli-command-surface §2.2 "Config not found" semantics.

    Carries `.message` (one-line error, no trailing period, no remediation) and
    `.hint` (actionable next step) as separate attributes so CLI wrap sites can
    pass them to `format_error(message=..., hint=...)` — the format contract
    requires remediation on its own ``Hint:`` line, not inline in the message.
    `__str__` joins them with a space for non-CLI callers that just want the
    full sentence (older `str(e)` consumers + log output stay unchanged).
    """

    # Stable hint text — every CLI wrap site reads this verbatim so any future
    # tweak lands in exactly one place.
    HINT = "Run `keepsail init` first."

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message
        self.hint = self.HINT

    def __str__(self) -> str:
        # Preserve the original one-string shape for any non-CLI caller (logs,
        # `str(e)` in tests, debug repr). CLI sites should use .message + .hint.
        return f"{self.message}. {self.hint}"


# keepsail's own per-checkout runtime files: never product content and always
# gitignored (`keepsail init` / `keepsail sync --gitignore` write exactly these).
RUNTIME_PATHS: tuple[str, ...] = (
    ".harness/state.yaml",
    ".harness/events.jsonl",
    ".harness/changes/",
    ".harness/gate-blocks.jsonl",
    ".harness/sensor-results/",
    ".harness/verification-results/",
    ".harness/operation-logs/",
    ".harness/pending-reviews/",
    ".harness/scratch/",
    ".harness/review-profiles.local.yaml",
    ".harness/gate-disabled",
    ".harness/daemon.pid",
    ".harness/daemon.log",
    ".harness/.*.lock",
    ".claude/settings.local.json",
    ".claude/*.keepsail-backup.*",
    ".codex/hooks.json",
    ".codex/*.keepsail-backup.*",
)


def is_runtime_path(path: str) -> bool:
    """True when the repo-relative POSIX ``path`` is one of keepsail's runtime files."""
    from fnmatch import fnmatchcase

    return any(path.startswith(pattern) if pattern.endswith("/") else fnmatchcase(path, pattern)
               for pattern in RUNTIME_PATHS)


def find_harness_root(start: Path) -> Path:
    """Walk up from `start` looking for `.harness/`.

    Args:
        start: where to begin search (typically cwd or `--workspace` argument)

    Returns:
        The directory containing `.harness/`.

    Raises:
        HarnessNotInitialized: if filesystem root is reached without finding `.harness/`.
    """
    current = start.resolve()
    while True:
        if directory_at(current / ".harness"):
            return current
        if current.parent == current:
            # Pass ONLY the one-line error portion — the remediation lives on
            # `HarnessNotInitialized.hint` (HINT class attr) so CLI wrap sites
            # can route it to format_error's `Hint:` line.
            raise HarnessNotInitialized(f"No .harness/ directory found from {start} or any parent")
        current = current.parent


def harness_dir(root: Path) -> Path:
    """`.harness/` — the workspace's keepsail configuration area (owner input)."""
    return root / ".harness"


def derived_docs_path(root: Path) -> Path:
    """`.harness/derived-docs.yaml` — derived-document definitions (owner input)."""
    return root / ".harness" / "derived-docs.yaml"


def doc_paths_path(root: Path) -> Path:
    """`.harness/doc-paths.yaml` — documentation path patterns (owner input)."""
    return root / ".harness" / "doc-paths.yaml"


def language_path(root: Path) -> Path:
    """`.harness/language.yaml` — language profile (owner input)."""
    return root / ".harness" / "language.yaml"


def plan_paths_path(root: Path) -> Path:
    """`.harness/plan-paths.yaml` — plan document path patterns (owner input)."""
    return root / ".harness" / "plan-paths.yaml"


def review_governance_path(root: Path) -> Path:
    """`.harness/review-governance.yaml` — historical review governance data (owner input)."""
    return root / ".harness" / "review-governance.yaml"


def legacy_policy_path(root: Path) -> Path:
    """`.harness/policy.yaml` — retired review policy (read only to refuse it)."""
    return root / ".harness" / "policy.yaml"


def review_checklists_path(root: Path) -> Path:
    """`.harness/review-checklists.yaml` — review checklists (owner input)."""
    return root / ".harness" / "review-checklists.yaml"


def source_paths_path(root: Path) -> Path:
    """`.harness/source-paths.yaml` — product source path patterns (owner input)."""
    return root / ".harness" / "source-paths.yaml"


def review_profiles_path(root: Path) -> Path:
    """`.harness/review-profiles.local.yaml` — local review profiles (historical)."""
    return root / ".harness" / "review-profiles.local.yaml"


def gate_disabled_path(root: Path) -> Path:
    """`.harness/gate-disabled` — the owner's disclosed gate kill switch (owner input)."""
    return root / ".harness" / "gate-disabled"


def sensors_yaml_path(root: Path) -> Path:
    """`.harness/sensors.yaml` — sensor registry config (sensor-gate-architecture §2.3).

    Optional file: absent → only built-in sensors are available. Phase 3.5
    (`keepsail sensor list`) reads this to list the built-in sensors named
    in it (v0.1 is builtin-only).
    """
    return root / ".harness" / "sensors.yaml"


def gates_yaml_path(root: Path) -> Path:
    """`.harness/gates.yaml` — gate registry config (sensor-gate-architecture §2.3).

    Optional file: absent → only built-in gates are available. Phase 3.5
    (`keepsail gate list`) reads this to list the built-in gates named in
    it (v0.1 is builtin-only).
    """
    return root / ".harness" / "gates.yaml"


def adapters_yaml_path(root: Path) -> Path:
    """`.harness/adapters.yaml` — adapter registry config (adapter-architecture §2.3).

    Optional file: absent → only built-in adapters are available. Lists both
    framework and agent adapters (the §2.3 list-of-dicts shape) for the
    `keepsail adapter` CLI to enumerate.
    """
    return root / ".harness" / "adapters.yaml"


def verification_yaml_path(root: Path) -> Path:
    """`.harness/verification.yaml` — verification check config (engineering-integration §2.3).

    Written by `init`; read by the `VerificationRunner` sensor (Phase 8) and the
    `verify` / `done` CLI commands. Absence is a hard error (EXIT_NO_CONFIG), not
    a fall-back-to-defaults signal — see `engineering.verification_config`.
    """
    return root / ".harness" / "verification.yaml"


def review_recognition_path(root: Path) -> Path:
    """The user-recognized external review contract for new Changes."""
    return root / ".harness" / "review-recognition.yaml"


def conventions_path(root: Path) -> Path:
    """`.harness/conventions.md` — the project's conventions note (owner input)."""
    return root / ".harness" / "conventions.md"


def knowledge_config_path(root: Path) -> Path:
    """`.harness/knowledge.yaml` — where knowledge records live (owner input)."""
    return root / ".harness" / "knowledge.yaml"


def knowledge_recognition_path(root: Path) -> Path:
    """`.harness/knowledge-recognition.yaml` — who may recognize knowledge (owner input)."""
    return root / ".harness" / "knowledge-recognition.yaml"


_LEGACY_TRUST_NAMES = ("policy-authority.yaml", "policy-initial-trust.json")


def legacy_trust_files(root: Path) -> list[str]:
    """The legacy signed-trust files (former owner input, now ignored) present in the
    workspace, by their workspace-relative display names."""
    return [f".harness/{name}" for name in _LEGACY_TRUST_NAMES
            if (root / ".harness" / name).exists()]


def canonical_relpath(root: Path, file: str | None) -> str | None:
    """Resolve `file` to a POSIX repo-relative path under `root`, or None.

    `file` may be absolute or relative-to-root. Symlinks and `..` are resolved
    (via `Path.resolve()`), so callers that require a `.md` suffix MUST re-check it
    AFTER this call — a `docs/plans/c.md` symlink to `src/x.py` returns `"src/x.py"`.
    Anything that does not resolve to a path *inside* `root` (a true traversal
    escape, an absolute path outside, an unresolvable path) returns None. Never
    raises — soundness comes from the caller's `.md` + recorded-artifact checks, not
    from this function guessing intent.
    """
    if not file:
        return None
    try:
        base = root.resolve()
        p = Path(file)
        target = (p if p.is_absolute() else base / p).resolve()
        return target.relative_to(base).as_posix()
    except (ValueError, OSError, RuntimeError):
        return None
