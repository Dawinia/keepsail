"""Reference ``AgentAdapter`` for Claude Code (adapter-architecture §3.5).

This is the canonical adapter keepsail ships in v0.1. It bridges Claude
Code's runtime to the harness by registering three hooks directly into
``.claude/settings.local.json`` (the per-machine, conventionally-gitignored
settings file — NEVER the committed shared ``settings.json`` — because the hook
``command`` pins a machine-specific absolute path):

- a **PreToolUse** hook whose ``command`` points at the ``keepsail-hook``
  binary (no ``.sh`` wrapper; input parsing lives inside that binary, see
  sensor-gate §3.2.1 + daemon §3.5), and
- a **SessionStart** hook that runs ``<keepsail> change resume``
  (no slug → active change): Claude Code injects its stdout as session context.

Every handler is exec form (``command`` = executable, ``args`` = argument vector),
which Claude Code spawns without a shell, so no quoting or path separator depends
on Git Bash, PowerShell or ``sh``. That requires Claude Code
``MINIMUM_CLAUDE_CODE_VERSION``; install checks the ``claude`` CLI first.

Scope deltas baked in per spec §3.5:
- **DELTA 2026-05-28 (Phase 5)**: no ``.sh`` script is written — the hook
  ``command`` is the resolved binary path directly.
- **SessionStart wired (Phase 7)**: powered by ``change resume``'s no-arg
  "resolve active change" mode (``store.changes.governing_change``).

This module only returns the AGENTS.md subsection CONTENT
(``agents_md_subsection``); the actual injection is wired in ``cli/init.py``
(outer section + no-agent anchor) and ``cli/adapter.py`` (install injects the
subsection / uninstall removes it).

API stability: **experimental** (v0.1).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from keepsail.adapters import AgentAdapter
from keepsail.adapters.agent import _stop_protocol

if TYPE_CHECKING:
    from keepsail.core.authoring_check import Verdict
from keepsail.adapters.agent._hook_invocation import (
    ExecArgv,
    HookInvocation,
    PosixSh,
    context_session_start_installed,
    lit,
    owner_predicate,
    path,
)
from keepsail.adapters.agent._settings_merge import (
    ManagedHook,
    SettingsMergePlan,
    apply_settings_merge_plan,
    plan_settings_merge,
    restore_or_remove_managed_hooks,
)

__all__ = [
    "ClaudeCodeAdapter",
]

# The per-machine hook configuration this adapter owns (workspace-relative).
from keepsail.adapters.agent.local_config import (
    CLAUDE_CODE_LOCAL_CONFIG as LOCAL_CONFIG,
)

# The binary the PreToolUse hook invokes. A click-less entry point that imports
# the gate directly to skip the ~10ms click-group dispatch cold start (daemon
# §3.5). Resolved to an absolute path at install time via shutil.which.
_HOOK_BINARY = "keepsail-hook"
# The user-facing entry point `inject_context` shells out to for `change resume`.
_CLI_BINARY = "keepsail"

# Static AGENTS.md subsection content (this module returns the string; the
# injection is wired in cli/init.py + cli/adapter.py). Wrapped in markers so the
# injector can locate + replace this block idempotently.
_AGENTS_MD_BEGIN = "<!-- keepsail agent: claude-code -->"
_AGENTS_MD_END = "<!-- /keepsail agent: claude-code -->"
_AGENTS_MD_SUBSECTION = f"""{_AGENTS_MD_BEGIN}
### keepsail (Claude Code)

A **PreToolUse** hook is enabled for this workspace. `Edit` / `Write` /
`MultiEdit` / `NotebookEdit` tool calls are blocked by keepsail when the
current change state forbids the mutation (deterministic gate enforcement).

A **Stop** hook also runs a turn-end authoring-time conformance check: when you
finish a turn, any ratified decision that opted in (`authoring_time: true`) has its
check run once, and a failing check blocks the stop with a **non-blocking advisory**
naming the violated decision — so you can self-correct before the merge gate. It never
undoes your edit and never blocks twice (it nudges once per turn); the merge gate is
the authoritative floor.

When a tool call is blocked by the gate:
- Run `keepsail status` to see the current change, its state, and why the
  edit was rejected, plus the next valid step.
- Resume context for a change with `keepsail change resume <change_id>`.
- **Revising a rejected plan is authorized in-gate:** in `PLAN_REJECTED`, editing
  the change's own recorded plan document (a marked `.md` in the declared scope) is
  ALLOWED through the normal `Edit`/`Write` tools — that is the intended reject-loop
  path, not a bypass. Source files stay blocked. Do not write plan revisions through
  the shell to dodge the gate.
- **Authoring is allowed in-gate:** in `INTENT_DECLARED`, writing the change's plan
  document is ALLOWED at any path matching `.harness/plan-paths.yaml` (default
  `docs/plans/*<slug>*.md`). Scratch notes are ALLOWED in `.harness/scratch/<slug>/`
  in **every** state — it is gitignored and never reviewed. Source files stay blocked
  until the plan is approved. Never write these through the shell to dodge the gate.
- **If a tool call is blocked by the gate:** stop, and surface the block plus the
  next valid step (`keepsail status`) to the human. Do **not** try to disable
  or work around the gate yourself — overriding it is a **human-only** decision, and
  any bypass is recorded and disclosed at the merge gate. Whether to override is the
  human's call.

#### Review protocol

keepsail does NOT start, spawn, or host reviewers. It records the exact
conclusion from an external or human process. The active recognition contract is
`.harness/review-recognition.yaml`; `.harness/review-governance.yaml` and the
gitignored `.harness/review-profiles.local.yaml` are historical data and do not
select a reviewer or explicit model.

For each review epoch:

1. Commit the exact in-scope change and preserve the complete plan/code subject.
2. Obtain a conclusion from the owner-recognized external process. The conclusion
   must identify the current subject, explicit decision, and provenance; the core
   does not infer approval from a model, failed call, empty result, or skip. Do not
   copy review transcripts, session logs, working directories or other local
   locations into the evidence; refer to files by repo-relative path or identifier.
3. Import that exact record with `keepsail review import <change>
   --evidence -` using JSON on stdin (or a workspace file). Review execution,
   retries, and judgment stay outside keepsail.
4. Batch code-only fixes after `implementation reopen <change> --reason "<why>"`;
   if approved commitments change or explicit restrictions are relaxed, require a
   new plan candidate and review. Within-approval file additions and implementation
   adjustments update assessment/coverage with `implementation record` instead.
   A skipped review is disclosure, not approval.

The imported evidence must cover the exact frozen subject. A reviewer may read
unchanged repository material as supporting context, but a finding never widens
the target implicitly. Do not edit while an external review is pending.

Use stdin for review/assessment/knowledge/entry-statement JSON. Import the necessary
facts once; temporary input files and copied tool returns are not deliverables.
For implementation record, omit coverage to enumerate the full Git/workspace diff;
git add intended new files or name --include-path. Supply the semantic reasons and
commitment links explicitly. See docs/knowledge.md for the input and export formats.

#### Optional session-bound context

When installed with `adapter install claude-code --knowledge-context`, follow the
SessionStart hint before product edits: run its exact Bash command and retrieve
every context page. Bind the intended task with `KEEPSAIL_CHANGE_ID`; a resumed or
compacted session requires the new entry's retrieval. Declare adoption or challenge
explicitly. See [context delivery](docs/knowledge-context.md) for statements,
refresh, independent-work checks, evidence boundaries and opt-out.
{_AGENTS_MD_END}"""


_AGENT = "claude-code"
_MATCHER = "Edit|Write|MultiEdit|NotebookEdit"
# Claude Code spawns exec-form handlers (``command`` + ``args``) without a shell on
# every OS. Decoding also accepts the earlier shell-string forms so existing
# installs are recognized, replaced and uninstalled.
_EXEC = ExecArgv()
_DECODERS = (_EXEC, PosixSh())
_LEGACY_MARKERS = ("--agent claude-code", "change resume")
_OWNS = owner_predicate(transports=_DECODERS, agent=_AGENT, legacy_markers=_LEGACY_MARKERS)
_EVENTS = ("PreToolUse", "SessionStart", "Stop", "UserPromptSubmit", "PostToolUse")

# Minimum Claude Code that honours exec-form ``args``. An older host could run the
# bare ``command``; ``keepsail-hook`` with no arguments allows every tool call by
# design, so the gate would be silently inactive. Install therefore refuses below it.
MINIMUM_CLAUDE_CODE_VERSION = (2, 1, 332)
_MINIMUM_TEXT = ".".join(str(part) for part in MINIMUM_CLAUDE_CODE_VERSION)
_VERSION_TIMEOUT_SECONDS = 5
_VERSION_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)")


class ClaudeCodeHostError(RuntimeError):
    """The Claude Code host cannot safely run keepsail's exec-form hooks."""


def _host_error(problem: str) -> ClaudeCodeHostError:
    return ClaudeCodeHostError(
        f"{problem} keepsail's Claude Code hooks require Claude Code {_MINIMUM_TEXT} or "
        "newer: an older host could run the gate hook without its arguments, which "
        "allows every edit. Install or upgrade the Claude Code CLI so `claude` on PATH "
        "reports at least that version, or configure other integrations "
        "(`init --integrations ...` / `init --no-agent`)."
    )


def probe_claude_code_version(
    executable_lookup: Callable[[str], str | None] = shutil.which,
) -> str:
    """Resolve ``claude`` and return its ``--version`` (``"X.Y.Z"``).

    Raises :class:`ClaudeCodeHostError` when it is missing, does not answer within
    the timeout, cannot be parsed, or is below the minimum. This single function
    owns both resolution and the version run, so tests replace it as one seam.
    """
    resolved = executable_lookup("claude")
    if resolved is None:
        raise _host_error("The Claude Code CLI (`claude`) was not found on PATH.")
    try:
        result = subprocess.run(
            [resolved, "--version"], capture_output=True, encoding="utf-8", errors="replace",
            timeout=_VERSION_TIMEOUT_SECONDS, check=False,
        )
    except subprocess.TimeoutExpired:
        raise _host_error(
            f"`{resolved} --version` did not answer within {_VERSION_TIMEOUT_SECONDS}s."
        ) from None
    except OSError as error:
        raise _host_error(f"`{resolved} --version` could not run ({error}).") from error
    match = _VERSION_RE.search(result.stdout or "")
    if result.returncode != 0 or match is None:
        raise _host_error(f"Could not read a version from `{resolved} --version`.")
    found = tuple(int(part) for part in match.groups())
    version = ".".join(match.groups())
    if found < MINIMUM_CLAUDE_CODE_VERSION:
        raise _host_error(f"The Claude Code CLI reports {version}.")
    return version


class ClaudeCodeAdapter(AgentAdapter):
    """Reference adapter for the Claude Code runtime (adapter-architecture §3.5).

    Registers a PreToolUse gate hook into ``.claude/settings.local.json`` and
    resumes change context via the ``keepsail change resume`` CLI.
    """

    name: ClassVar[str] = "claude-code"
    version: ClassVar[str] = "0.1.0"
    knowledge_context: bool | None = None
    # Target OS for install planning (``os.name`` when ``None``); injectable so the
    # Windows and POSIX branches are tested on every platform.
    target_os: str | None = None
    # The CLI version verified by the last successful preflight (install messaging).
    verified_host_version: str | None = None
    capabilities: ClassVar[dict[str, bool]] = {
        "pre_tool_use_hook": True,  # Claude Code PreToolUse hook
        "post_tool_use_hook": True,  # Claude Code PostToolUse hook
        "session_start_hook": True,  # Claude Code SessionStart hook (Phase 7)
        "session_end_hook": False,  # Claude Code has no explicit session-end hook
        "pre_commit_hook": False,  # commit is user-driven git, not an agent hook
        "rules_file_injection": True,  # CLAUDE.md / AGENTS.md
        "mcp_server": True,  # v0.2 strengthens context injection via MCP
        "subprocess_execution": True,  # Bash tool
        "turn_end_feedback_hook": True,  # Claude Code Stop hook (cut-1)
    }

    def detect(self, workspace: Path) -> bool:
        """A workspace uses Claude Code iff it has a ``.claude/`` directory."""
        return (workspace / ".claude").is_dir()

    def install_hooks(self, workspace: Path) -> None:
        """Register the keepsail PreToolUse + SessionStart hooks.

        Resolves both management binaries to absolute paths up front, plans all
        three hook entries as one settings transaction, then applies that plan
        with at most one pristine backup. The hook
        ``command`` pins a machine-specific absolute path, so it belongs in the
        per-machine, conventionally-gitignored ``settings.local.json`` — never
        the committed shared ``settings.json``:

        Every handler is exec form (``command`` = absolute executable, ``args`` =
        argument vector), which Claude Code spawns without a shell on every OS:

        - **PreToolUse**: ``<abs keepsail-hook> --agent claude-code``
          (deterministic gate enforcement).
        - **SessionStart**: ``<abs keepsail> change resume`` (no slug → active
          change); Claude Code injects its stdout as context.
        - **Stop**: ``<abs keepsail-hook> --agent claude-code --event stop``.

        Per spec §3.5 this writes NO ``.sh`` script.

        Raises:
            RuntimeError: if ``keepsail-hook`` or ``keepsail`` is not
                resolvable on PATH, or the Claude Code CLI is missing or below
                the exec-form minimum (:class:`ClaudeCodeHostError`) — raised
                BEFORE any write.
        """
        resolved_hook = shutil.which(_HOOK_BINARY)
        if resolved_hook is None:
            raise RuntimeError(
                f"{_HOOK_BINARY} not found on PATH; reinstall keepsail "
                f"(e.g. `pipx reinstall keepsail`) so the gate hook binary "
                f"is available before installing the Claude Code adapter."
            )
        resolved_cli = shutil.which(_CLI_BINARY)
        if resolved_cli is None:
            raise RuntimeError(
                f"{_CLI_BINARY} not found on PATH; reinstall keepsail "
                f"(e.g. `pipx reinstall keepsail`) so the CLI binary is "
                f"available before installing the Claude Code adapter."
            )

        plan = self.plan_hook_install(
            workspace, hook_executable=resolved_hook, cli_executable=resolved_cli
        )
        self.preflight_host()
        apply_settings_merge_plan(plan)

    def preflight_host(
        self, executable_lookup: Callable[[str], str | None] | None = None,
    ) -> None:
        """Refuse a Claude Code CLI below the exec-form minimum (before any write).

        Only the ``claude`` CLI can be checked; other surfaces sharing the settings
        file (IDE extension, Desktop, cloud) are stated, not verified.
        """
        self.verified_host_version = probe_claude_code_version(
            executable_lookup or shutil.which
        )

    def _windows(self) -> bool:
        return (self.target_os or os.name) == "nt"

    def plan_hook_install(
        self, workspace: Path, *, hook_executable: str, cli_executable: str
    ) -> SettingsMergePlan:
        settings_path = workspace / LOCAL_CONFIG
        enabled = self.knowledge_context
        if enabled is None:
            original = settings_path.read_bytes() if settings_path.exists() else None
            enabled = context_session_start_installed(
                original, transports=_DECODERS, agent=_AGENT
            )

        def hook(*args: str, cli: bool = False) -> dict[str, Any]:
            items = [lit(arg) for arg in args]
            if cli:
                items += [lit("--cli"), path(cli_executable)]
            return _EXEC.encode(HookInvocation(hook_executable, tuple(items)))

        agent = ("--agent", _AGENT)
        context = ("--context",) if enabled else ()
        hooks = [
            ManagedHook("PreToolUse", hook(*agent, *context), matcher=_MATCHER),
            ManagedHook(
                "SessionStart",
                hook(*agent, "--event", "session-start", "--context", cli=True)
                if enabled
                else _EXEC.encode(HookInvocation(cli_executable, (lit("change"), lit("resume")))),
            ),
            ManagedHook("Stop", hook(*agent, "--event", "stop")),
        ]
        if enabled:
            hooks += [
                ManagedHook("UserPromptSubmit",
                            hook(*agent, "--event", "user-prompt-submit", "--context")),
                ManagedHook("PostToolUse", hook(*agent, "--event", "post-tool-use", "--context"),
                            matcher="Bash"),
            ]
        elif self.knowledge_context is False:
            hooks += [ManagedHook("UserPromptSubmit", None), ManagedHook("PostToolUse", None)]
        plan = plan_settings_merge(
            settings_path, workspace_root=workspace, hooks=hooks, owns=_OWNS
        )
        # After settings planning, so a malformed settings file is reported first.
        if self._windows():
            for executable in (hook_executable, cli_executable):
                if not executable.lower().endswith(".exe"):
                    raise RuntimeError(
                        f"{executable} is not a .exe; Claude Code on Windows spawns "
                        "exec-form hooks directly and needs a real executable. "
                        "Reinstall keepsail so its console scripts are .exe files."
                    )
        return plan

    def stop_should_check(self, payload: dict[str, Any]) -> bool:
        """Skip the continuation turn a prior block created (loop-safety). Delegates to
        the shared Claude-Code-hook family guard (`stop_hook_active`)."""
        return not _stop_protocol.is_continuation(payload)

    def format_stop_feedback(self, verdict: Verdict) -> str:
        """Claude Code Stop feedback = the shared Claude-Code-hook family envelope
        (`{"decision":"block","reason": ...}`; the reason reaches the model on its next
        turn, the edit is never undone). ``""`` when clean, so the hook allows the stop.
        Loop-safety lives in :meth:`stop_should_check` / the hook entry, not here."""
        return _stop_protocol.block_feedback(verdict)

    def inject_context(self, change_id: str) -> str:
        """Return the ``change resume`` context dump for ``change_id``.

        Delegates to ``keepsail change resume <change_id>`` and returns its
        stdout. A non-zero exit or empty stdout (e.g. unknown slug) yields ``""``
        rather than raising — context injection is best-effort.
        """
        # Intentionally shells out to the BARE `keepsail` name (runtime PATH),
        # not the shutil.which-resolved absolute path the SessionStart hook pins at
        # install time. This is a best-effort programmatic call, never the gate
        # path, so it doesn't need the install-time pinned absolute path.
        result = subprocess.run(
            [_CLI_BINARY, "change", "resume", change_id],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        return result.stdout or ""

    def agents_md_subsection(self) -> str:
        """Return the marker-wrapped AGENTS.md subsection for Claude Code.

        Content-only: the actual injection is wired in ``cli/init.py`` (outer
        section + anchor) and ``cli/adapter.py`` (install injects this / uninstall
        removes it). The text teaches the agent that a PreToolUse gate is enforced
        and how to recover from a block (`keepsail status` + `change resume`).
        """
        return _AGENTS_MD_SUBSECTION

    def local_config_relpath(self) -> str:
        return LOCAL_CONFIG

    def installed_detail(self) -> str:
        verified = (
            f"verified Claude Code CLI {self.verified_host_version}"
            if self.verified_host_version else "Claude Code CLI version not verified"
        )
        return (
            "PreToolUse gate + SessionStart context + Stop authoring-check hooks "
            f"registered in .claude/settings.local.json ({verified}). Every other "
            "Claude Code surface using this workspace (IDE extension, Desktop, cloud) "
            f"must also be {_MINIMUM_TEXT} or newer; keepsail does not verify them"
        )

    def on_uninstall(self, workspace: Path) -> None:
        """Restore the earliest pristine backup or remove keepsail-owned hooks."""
        settings_path = workspace / LOCAL_CONFIG
        original = settings_path.read_bytes() if settings_path.exists() else None
        restore_or_remove_managed_hooks(
            settings_path,
            owns=_OWNS,
            events=_EVENTS,
            workspace_root=workspace,
            context_events=context_session_start_installed(
                original, transports=_DECODERS, agent=_AGENT
            ),
        )
