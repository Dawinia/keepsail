"""`doc check` resolves the commands the registered prose docs teach (#166).

The tutorial once taught a removed command group; a reader following it got "no such
command". Docs listed under `command_docs` in `.harness/derived-docs.yaml` have every
`keepsail <command> [<subcommand>]` written as code resolved against the real CLI.
"""

from __future__ import annotations

from pathlib import Path

from click.testing import CliRunner

from keepsail.cli import main
from keepsail.cli.doc import command_resolves
from keepsail.core.doc_check import check_command_names, load_command_docs, taught_commands

ROOT = Path(__file__).resolve().parents[3]


def test_the_repository_walkthroughs_teach_only_real_commands() -> None:
    docs, errors = load_command_docs(ROOT)
    assert errors == []
    assert {"docs/getting-started.md", "docs/concepts.md",
            "skills/discovering-architecture-norms/SKILL.md"} <= set(docs)
    assert check_command_names(ROOT, docs, command_resolves) == []


def test_only_code_is_checked() -> None:
    text = ("keepsail records it in prose.\n"
            "Run `keepsail decision check` now.\n"
            "```bash\nkeepsail knowledge betray d-x\nkeepsail knowledge reconcile c d\n```\n")
    assert taught_commands(text) == [(2, ("decision", "check")), (4, ("knowledge", "betray")),
                                     (5, ("knowledge", "reconcile"))]
    assert not command_resolves(("decision", "check"))
    assert not command_resolves(("knowledge", "betray"))
    assert command_resolves(("knowledge", "reconcile")) and command_resolves(("done", "x"))


def test_doc_check_blocks_a_removed_command(tmp_path: Path) -> None:
    (tmp_path / ".harness").mkdir()
    (tmp_path / ".harness/derived-docs.yaml").write_text(
        "derived_docs: []\ncommand_docs: [guide.md]\n", encoding="utf-8")
    (tmp_path / "guide.md").write_text(
        "keepsail records it.\n\n```bash\nkeepsail decision check\n```\n"
        "Then `keepsail knowledge check`.\n", encoding="utf-8")
    result = CliRunner().invoke(main, ["--workspace", str(tmp_path), "doc", "check"])
    assert result.exit_code == 2, result.output
    assert "UNKNOWN-COMMAND guide.md:4 `keepsail decision check`" in result.output
    (tmp_path / "guide.md").write_text("`keepsail knowledge check`\n", encoding="utf-8")
    result = CliRunner().invoke(main, ["--workspace", str(tmp_path), "doc", "check"])
    assert result.exit_code == 0, result.output


def test_a_missing_command_doc_is_a_registry_error(tmp_path: Path) -> None:
    (tmp_path / ".harness").mkdir()
    (tmp_path / ".harness/derived-docs.yaml").write_text(
        "derived_docs: []\ncommand_docs: [gone.md]\n", encoding="utf-8")
    result = CliRunner().invoke(main, ["--workspace", str(tmp_path), "doc", "check"])
    assert result.exit_code == 3, result.output
