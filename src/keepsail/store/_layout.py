"""Where keepsail's runtime data lives: private to `keepsail.store`.

Every location of every runtime store keepsail itself writes under the workspace
is spelled here and nowhere else. Only `keepsail.store` imports this module (an
import-linter contract enforces it): code outside the store asks the owning store
module by identifier and gets values, never these paths.

The gitignore list (`keepsail.core.paths.RUNTIME_PATHS`) names the same places as
repository-relative patterns for Git; it is classification text, not access.
"""
from __future__ import annotations

from pathlib import Path

HARNESS = ".harness"


def harness(root: Path) -> Path:
    return root / HARNESS


# --- Change records ------------------------------------------------------------------

def changes_dir(root: Path) -> Path:
    """`.harness/changes/` — one directory per Change."""
    return harness(root) / "changes"


def check_change_id(change_id: str) -> None:
    if (not isinstance(change_id, str) or not change_id or change_id.startswith(".")
            or any(c in change_id for c in "/\\:") or change_id != change_id.strip()):
        raise ValueError(f"not a usable Change id: {change_id!r}")


def change_dir(root: Path, change_id: str) -> Path:
    """`.harness/changes/<id>/` — that Change's log, lock, summary and journal."""
    check_change_id(change_id)
    return changes_dir(root) / change_id


LOG_FILE = "events.jsonl"
SUMMARY_FILE = "summary.json"


def change_log(root: Path, change_id: str) -> Path:
    return change_dir(root, change_id) / LOG_FILE


def change_lock(root: Path, change_id: str) -> Path:
    """The per-Change append lock (serializes validate -> append)."""
    return change_dir(root, change_id) / ".events.lock"


def change_summary(root: Path, change_id: str) -> Path:
    return change_dir(root, change_id) / SUMMARY_FILE


def merge_result(root: Path, change_id: str) -> Path:
    """Whether its delivery is on the target branch (a cache: `merge_results`)."""
    return change_dir(root, change_id) / "merge.json"


def completion_journal(root: Path, change_id: str) -> Path:
    return change_dir(root, change_id) / "operation-logs" / "completion-transaction-pending.json"


def finished_changes(root: Path) -> Path:
    """The derived list of finished Changes (a cache: `_summary.read_finished`)."""
    return changes_dir(root) / ".finished.json"


def switch_record(root: Path) -> Path:
    return changes_dir(root) / ".switch.json"


def switch_lock(root: Path) -> Path:
    return changes_dir(root) / ".switch.lock"


def legacy_log(root: Path) -> Path:
    """`.harness/events.jsonl` — the former single log (history, read once by the switch)."""
    return harness(root) / LOG_FILE


def state_lock(root: Path) -> Path:
    """The lock every writer of the derived caches holds."""
    return harness(root) / ".state.lock"


# --- Other runtime stores --------------------------------------------------------------

def operation_logs(root: Path) -> Path:
    """`.harness/operation-logs/` — best-effort operation logs and context records."""
    return harness(root) / "operation-logs"


def context_root(root: Path) -> Path:
    return operation_logs(root) / "context"


def gate_blocks(root: Path) -> Path:
    return harness(root) / "gate-blocks.jsonl"


def verification_results(root: Path) -> Path:
    return harness(root) / "verification-results"


def daemon_pid(root: Path) -> Path:
    return harness(root) / "daemon.pid"


def daemon_log(root: Path) -> Path:
    return harness(root) / "daemon.log"
