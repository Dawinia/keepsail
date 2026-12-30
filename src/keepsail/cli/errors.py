"""Error message formatter for keepsail CLI commands.

All CLI commands emit errors via `format_error(...)` to ensure consistent shape:

    keepsail <subcommand>: <one-line error>
      Hint: <actionable suggestion>
      Docs: <link to relevant doc anchor>

Per cli-command-surface §3.3.

Hint text style guide
---------------------
- Start with an imperative verb (Run, Use, Pass, See, Check, Pick).
- Sentence-cased: first letter uppercase, trailing period.
- One sentence; if longer guidance is needed, prefer a `Docs:` link via
  ``docs_anchor=`` instead of running multi-line in the hint.
- Reference subcommands in backticks: ``keepsail <subcommand>``.

Examples (all current call sites follow this shape):

- ``"Run `keepsail init` first."``
- ``"Use `status <slug>` to query one change OR `status --all` to list all."``
- ``"Pass `--force` to overwrite the existing directory."``
- ``"Pick one filter at a time."``
- ``"See cli-command-surface §3.2 for slug rules."``
"""

from __future__ import annotations

import os
import re
import shlex
from pathlib import Path

import click

DOCS_BASE = "https://github.com/Dawinia/keepsail/blob/main/docs/cli-reference.md"


def format_error(
    *,
    subcommand: str,
    message: str,
    hint: str | None = None,
    docs_anchor: str | None = None,
) -> str:
    """Render a structured error message for stderr.

    Args:
        subcommand: e.g., "verify" / "init" / "change start"
        message: one-line error explanation
        hint: optional actionable next step
        docs_anchor: optional doc anchor (appended to DOCS_BASE)

    Returns:
        Multi-line string ready to write to stderr.
    """
    lines = [f"keepsail {subcommand}: {message}"]
    if hint:
        lines.append(f"  Hint: {hint}")
    if docs_anchor:
        lines.append(f"  Docs: {DOCS_BASE}#keepsail-{docs_anchor.replace(' ', '-')}")
    return "\n".join(lines)


def keepsail_command(*args: str) -> str:
    """The `keepsail` command line a hint tells the user to run, for the workspace the running
    command was given: it names the same one from any directory."""
    ctx = click.get_current_context(silent=True)
    workspace = ((ctx.find_root().obj or {}).get("workspace")) if ctx is not None else None
    options = [] if workspace is None else ["--workspace", Path(workspace).resolve().as_posix()]
    return " ".join(["keepsail", *map(_quoted, [*options, *args])])


def events_command(change_id: str) -> str:
    """The command that shows a Change's events with what they carry, such as the reason a
    sensor crashed (without `--json`, `event log` prints no payload)."""
    return keepsail_command("--json", "event", "log", change_id)


def _quoted(arg: str) -> str:
    if os.name != "nt":
        return shlex.quote(arg)
    if re.fullmatch(r"[\w./:+-]+", arg):
        return arg
    # cmd, PowerShell and Git Bash all take double quotes, but the last two expand `$` and a
    # backtick in them. Single quotes keep those; cmd, which has none, finds no such path. That
    # cmd expands `%NAME%` cannot be prevented by any quotes.
    if "$" in arg or "`" in arg:
        return "'" + arg.replace("'", "''") + "'"
    return f'"{arg}"'
