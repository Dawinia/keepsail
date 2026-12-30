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
from typing import TYPE_CHECKING

import click

if TYPE_CHECKING:
    from keepsail.store.changes import AppendUncertain, NotWritten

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
    command was given: it names the same one from any directory.

    On Windows a path that cmd, PowerShell and Git Bash do not all read the same has no quoting
    that suits them, so words stand in its place: a shell stops at them instead of looking
    somewhere else."""
    ctx = click.get_current_context(silent=True)
    workspace = ((ctx.find_root().obj or {}).get("workspace")) if ctx is not None else None
    words = ["keepsail"]
    if workspace is not None:
        path = Path(workspace).resolve().as_posix()
        words += ["--workspace", _quoted(path) if os.name != "nt" or _READ_ALIKE.fullmatch(path)
                  else "<the workspace you gave>"]
    return " ".join([*words, *map(_quoted, args)])


# What the shells of Windows leave as it is inside double quotes.
_READ_ALIKE = re.compile(r"[\w ./:+\-'&()\[\]{},;=@#~^]+")


def events_command(change_id: str) -> str:
    """The command that shows a Change's events with what they carry, such as the reason a
    sensor crashed (without `--json`, `event log` prints no payload)."""
    return keepsail_command("--json", "event", "log", change_id)


def write_hint(exc: NotWritten | AppendUncertain) -> str:
    """What to do about an event that was not written, or may not have been."""
    from keepsail.store.changes import NotWritten

    if isinstance(exc, NotWritten):
        return "Remove the cause named above, then run the command again."
    if exc.pending:
        return ("Remove the cause named above, then run "
                f"`{keepsail_command('change', 'recover-completion', exc.change_id)}`: it finishes "
                "the completion if it is still open.")
    return (f"Look at `{events_command(exc.change_id)}` before you try again; an event missing "
            "there may still be in the log, cut off.")


def _quoted(arg: str) -> str:
    if os.name != "nt":
        return shlex.quote(arg)
    return arg if re.fullmatch(r"[\w./:+-]+", arg) else f'"{arg}"'
