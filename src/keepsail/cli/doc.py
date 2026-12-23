"""`doc` subgroup — regen-and-diff gate for derivable docs (design 2026-06-11)."""
from __future__ import annotations

import re
import sys
from pathlib import Path

import click

from keepsail.cli.errors import format_error
from keepsail.cli.output import Status, json_envelope
from keepsail.core.doc_check import run_doc_check, truncate_diff
from keepsail.core.doc_refs import scan_doc_refs
from keepsail.core.git_paths import NameNotUtf8
from keepsail.core.paths import HarnessNotInitialized, find_harness_root
from keepsail.exit_codes import EXIT_NO_CONFIG, EXIT_OK, EXIT_VALIDATION

_WORD = re.compile(r"[a-z][a-z0-9-]*")


def command_resolves(tokens: tuple[str, ...]) -> bool:
    """Whether `keepsail <tokens>` names a real command. Global options before the command
    are skipped (with their value when they take one); a group's next word must be one of
    its subcommands. A placeholder (`<command>`) or a bare option is not a claim."""
    from keepsail.cli import main

    ctx = click.Context(main)
    takes_value = {name for p in main.params if isinstance(p, click.Option)
                   and not p.is_flag and not p.count for name in p.opts}
    i = 0
    while i < len(tokens) and tokens[i].startswith("-"):
        i += 2 if tokens[i] in takes_value else 1
    if i >= len(tokens) or not _WORD.fullmatch(tokens[i]):
        return True
    command = main.get_command(ctx, tokens[i])
    if command is None:
        return False
    rest = tokens[i + 1:]
    if isinstance(command, click.Group) and rest and _WORD.fullmatch(rest[0]):
        return command.get_command(click.Context(command, parent=ctx), rest[0]) is not None
    return True


def _resolve(ctx: click.Context, sub: str) -> Path:
    try:
        return find_harness_root(Path(ctx.obj.get("workspace") or "."))
    except HarnessNotInitialized as e:
        click.echo(format_error(subcommand=sub, message=e.message, hint=e.hint), err=True)
        sys.exit(EXIT_NO_CONFIG)


@click.group("doc")
def doc_group() -> None:
    """Check that derivable docs match their generators."""


@doc_group.command("check")
@click.option("--fix", is_flag=True, help="Regenerate drifted docs in place.")
@click.pass_context
def check_cmd(ctx: click.Context, fix: bool) -> None:
    """Regen-and-diff every registered derived doc, and resolve the commands the registered
    `command_docs` teach against this CLI. Honors global --json."""
    root = _resolve(ctx, "doc check")

    result = run_doc_check(root, fix=fix, resolves=command_resolves)
    status: Status = ("fail" if (result.drift or result.failed or result.errors
                                 or result.unknown_commands) else "pass")

    if ctx.obj.get("json"):
        click.echo(json_envelope(
            command="doc check",
            status=status,
            exit_code=result.exit_code,
            data={
                "in_sync": [d.path for d in result.in_sync],
                "drift": [{"path": d.path, "diff": truncate_diff(d.diff)} for d in result.drift],
                "failed": [{"path": f.path, "command": f.command, "error": f.error}
                           for f in result.failed],
                "unknown_commands": [{"path": u.path, "line": u.line, "command": u.command}
                                     for u in result.unknown_commands],
            },
            errors=[{"code": e.code, "message": e.message, "file": e.file}
                    for e in result.errors],
        ))
    else:
        for e in result.errors:
            click.echo(f"ERROR [{e.code}] {e.file}: {e.message}", err=True)
        for f in result.failed:
            click.echo(f"FAILED {f.path}: {f.error} ({f.command})", err=True)
        for d in result.drift:
            click.echo(f"DRIFT {d.path}", err=True)
            click.echo(d.diff, err=True)
        for u in result.unknown_commands:
            click.echo(f"UNKNOWN-COMMAND {u.path}:{u.line} `{u.command}` (no such command)",
                       err=True)
        if status == "pass":
            click.echo("doc check: clean" if not fix else "doc check: fixed")
    sys.exit(result.exit_code)


@doc_group.command("refs")
@click.option("--gate", is_flag=True,
              help="Merge-boundary teeth: exit 2 on any high-confidence (backtick) "
                   "dead code-reference (default mode only warns).")
@click.pass_context
def refs_cmd(ctx: click.Context, gate: bool) -> None:
    """Flag backtick code-symbols in prose docs that no longer resolve in source.

    Default: warn (exit 0). `--gate`: block (exit 2) on any high-confidence finding.
    Honors the global --json flag.
    """
    root = _resolve(ctx, "doc refs")
    try:
        result = scan_doc_refs(root)
    except NameNotUtf8 as exc:
        click.echo(format_error(subcommand="doc refs", message=str(exc)), err=True)
        sys.exit(EXIT_VALIDATION)
    high = [f for f in result.findings if f.confidence == "high"]

    status: Status
    if gate and high:
        exit_code, status = EXIT_VALIDATION, "fail"
    elif result.findings:
        exit_code, status = EXIT_OK, "warning"
    else:
        exit_code, status = EXIT_OK, "pass"

    if ctx.obj.get("json"):
        click.echo(json_envelope(
            command="doc refs",
            status=status,
            exit_code=exit_code,
            data={"findings": [
                {"doc_file": f.doc_file, "line": f.line,
                 "symbol": f.symbol, "confidence": f.confidence}
                for f in result.findings
            ]},
        ))
    else:
        for f in result.findings:
            label = "DEAD-REF" if (gate and f.confidence == "high") else "warning: dead-ref"
            click.echo(
                f"{label} {f.doc_file}:{f.line} `{f.symbol}` (does not resolve in source)",
                err=True,
            )
        if status == "pass":
            click.echo("doc refs: clean")
    sys.exit(exit_code)
