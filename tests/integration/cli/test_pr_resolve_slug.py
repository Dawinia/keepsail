"""The workflow can resolve a PR's Change without using its branch name."""

from __future__ import annotations

import json
import subprocess
from importlib.resources import files
from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import CliRunner, Result

from keepsail.cli import main
from keepsail.core.paths import change_events_path
from keepsail.engineering.pr_metadata import (
    METADATA_BEGIN,
    METADATA_END,
    resolve_slug_from_pr_body_strict,
)

SLUG = "2026-01-01-x"


def _git(root: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-c", "user.name=Test", "-c", "user.email=", *args],
        cwd=root,
        text=True,
    ).strip()


def _plan(root: Path, slug: str) -> None:
    plan = root / "docs/plans" / f"{slug}.md"
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text(f"---\nchange: {slug}\nstage: plan\n---\n# Plan\n", encoding="utf-8")


@pytest.fixture
def pr_repo(tmp_path: Path) -> tuple[Path, str, str]:
    _git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / ".harness").mkdir()
    _plan(tmp_path, "historical-plan")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "Base")
    base = _git(tmp_path, "rev-parse", "HEAD")
    _git(tmp_path, "switch", "-qc", "feature/x")
    _plan(tmp_path, SLUG)
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "PR plan")
    return tmp_path, base, _git(tmp_path, "rev-parse", "HEAD")


def _resolve(root: Path, body: str, *args: str) -> Result:
    with patch("keepsail.cli.pr.gh.view_pr", return_value={"body": body}) as view:
        result = CliRunner().invoke(
            main, ["--workspace", str(root), "pr", "resolve-slug", "42", *args],
        )
    view.assert_called_once_with(42, fields=["body"])
    return result


def test_pr_metadata_wins_over_branch_and_plan(pr_repo: tuple[Path, str, str]) -> None:
    root, base, head = pr_repo
    body = f"{METADATA_BEGIN}\nChange: explicit-change\n{METADATA_END}"
    result = _resolve(root, body, "--base", base, "--head", head)
    assert result.exit_code == 0, result.output
    assert result.stdout.strip() == "explicit-change"


def test_empty_pr_template_bootstraps_from_committed_pr_plan(
    pr_repo: tuple[Path, str, str],
) -> None:
    root, base, head = pr_repo
    body = files("keepsail.templates").joinpath("pull_request_template.md").read_text(
        encoding="utf-8",
    )
    _plan(root, "uncommitted-plan")
    result = _resolve(root, body, "--base", base, "--head", head)
    assert result.exit_code == 0, result.output
    assert result.stdout.strip() == SLUG


def test_clean_ci_checkout_can_decorate_without_a_local_change_log(
    pr_repo: tuple[Path, str, str],
) -> None:
    root, base, head = pr_repo
    body = files("keepsail.templates").joinpath("pull_request_template.md").read_text(
        encoding="utf-8",
    )
    result = _resolve(root, body, "--base", base, "--head", head)
    assert result.exit_code == 0, result.output
    with (
        patch("keepsail.sensors.pr_decorator.view_pr", return_value={"body": body}),
        patch("keepsail.sensors.pr_decorator.edit_pr_body") as edit,
    ):
        decorated = CliRunner().invoke(main, [
            "--workspace", str(root), "--json", "pr", "emit-opened", "--pr", "42",
            "--change", result.stdout.strip(), "--bootstrap-metadata",
        ])
    assert decorated.exit_code == 0, decorated.output
    assert json.loads(decorated.stdout)["data"]["events_emitted"] == []
    edit.assert_called_once()
    pr_number, updated = edit.call_args.args
    assert pr_number == 42
    assert "## Summary" in updated
    assert resolve_slug_from_pr_body_strict(updated, pr_number=42) == SLUG
    assert not change_events_path(root, SLUG).exists()


@pytest.mark.parametrize("body", [
    f"{METADATA_BEGIN}\nChange: feature/x\n{METADATA_END}",
    f"{METADATA_BEGIN}\nChange: {SLUG}",
    f"{METADATA_BEGIN}\n{METADATA_END}\n{METADATA_BEGIN}\n{METADATA_END}",
])
def test_invalid_pr_metadata_does_not_bootstrap(
    pr_repo: tuple[Path, str, str], body: str,
) -> None:
    root, base, head = pr_repo
    result = _resolve(root, body, "--base", base, "--head", head)
    assert result.exit_code == 2, result.output
    assert result.stdout == ""


def test_missing_metadata_without_bootstrap_fails(
    pr_repo: tuple[Path, str, str],
) -> None:
    result = _resolve(pr_repo[0], f"{METADATA_BEGIN}\n{METADATA_END}")
    assert result.exit_code == 4, result.output
    assert result.stdout == ""


@pytest.mark.parametrize("other_plan", [None, "other-change", "Invalid-Slug"])
def test_bootstrap_requires_one_distinct_legal_plan_slug(
    pr_repo: tuple[Path, str, str], other_plan: str | None,
) -> None:
    root, base, head = pr_repo
    if other_plan:
        _plan(root, other_plan)
        _git(root, "add", ".")
        _git(root, "commit", "-qm", "Another plan")
        head = _git(root, "rev-parse", "HEAD")
    else:
        head = base
    result = _resolve(root, "", "--base", base, "--head", head)
    assert result.exit_code == 2, result.output
    assert result.stdout == ""
