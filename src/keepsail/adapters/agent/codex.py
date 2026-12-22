"""AgentAdapter for OpenAI Codex CLI (portability axis B).

Registers a PreToolUse hook (deny via stdout `permissionDecision`), a
SessionStart hook (stdout = developer context), and a Stop hook (turn-end
authoring-conformance advisory) into `<repo>/.codex/hooks.json`, reusing the
agent-neutral `_settings_merge`. Codex's hooks.json has the same shape as
Claude's settings.json hooks block; only the matcher + marker differ.

Trust caveat: Codex skips new/changed hooks until a human runs `/hooks` to trust
them — the gate is INACTIVE until then. See design 2026-06-25 §4.3.

API stability: experimental (v0.1).
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from keepsail.adapters import AgentAdapter
from keepsail.adapters.agent import _stop_protocol
from keepsail.adapters.agent._hook_invocation import (
    HookInvocation,
    PosixSh,
    PowerShellWrapped,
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

if TYPE_CHECKING:
    from keepsail.core.authoring_check import Verdict

__all__ = ["CodexAdapter"]

# The per-machine hook configuration this adapter owns (workspace-relative).
from keepsail.adapters.agent.local_config import CODEX_LOCAL_CONFIG as LOCAL_CONFIG

_HOOK_BINARY = "keepsail-hook"
_CLI_BINARY = "keepsail"
_CODEX_MATCHER = "^(apply_patch|Edit|Write)$"
_AGENT = "codex"
# Codex documents ``command`` as a string and does not say which shell runs it.
# On Windows keepsail names the interpreter itself (valid whether Codex hands the
# string to cmd or PowerShell); elsewhere the documented examples imply a POSIX
# shell. Decoding accepts every form so existing installs are recognized.
_POWERSHELL = PowerShellWrapped()
_DECODERS = (_POWERSHELL, PosixSh())
_LEGACY_MARKERS = ("--agent codex", "change resume")
_OWNS = owner_predicate(transports=_DECODERS, agent=_AGENT, legacy_markers=_LEGACY_MARKERS)
_EVENTS = ("PreToolUse", "SessionStart", "Stop", "UserPromptSubmit", "PostToolUse")


class CodexContextUnsupportedError(RuntimeError):
    """Codex knowledge-context mode cannot run on this OS."""


_AGENTS_MD_BEGIN = "<!-- keepsail agent: codex -->"
_AGENTS_MD_END = "<!-- /keepsail agent: codex -->"
_AGENTS_MD_SUBSECTION = f"""{_AGENTS_MD_BEGIN}
### keepsail (Codex)

A **PreToolUse** hook gates this workspace. `apply_patch` edits are blocked by
keepsail when the current change state forbids the mutation (deterministic
gate enforcement). `Bash` is never gated (see the coverage caveat below).

**REQUIRED trust step:** after `adapter install codex`, the gate is INACTIVE
until you run `/hooks` in Codex and trust the keepsail hook. Codex skips
new/changed hooks until trusted (trust is keyed to the hook's hash); if you
reinstall or relocate the binary, re-trust it. On a pre-existing repo also run
`keepsail sync --gitignore` so `.codex/hooks.json` is ignored.

**Coverage caveat:** keepsail selects `apply_patch` edits for this adapter's gate.
It does not gate arbitrary shell, MCP or other local writes. Current host hook
capability and keepsail's selected coverage are separate; CI/check evidence also
has its own scope and does not prove every action was observed. Hosted WebSearch
is outside this integration's observation boundary.

**Authoring-space caveat:** keepsail also allows the change's plan document in
`INTENT_DECLARED` (any path matching `.harness/plan-paths.yaml`) and scratch notes in
`.harness/scratch/<slug>/` in every state — but both key off the edited file's path,
and the legacy Codex shim passes no resolved file path. In that legacy mode those
carve-outs cannot fire. The optional context mode parses all native patch paths
and applies the same lawful allowances to each path; it requires a bound task.

#### Optional session-bound context (Windows local desktop)

When installed with `adapter install codex --knowledge-context`, follow the real
SessionStart hint: bind its startup once to the task's explicit Change and retrieve
every returned context command before product edits. New resume/compact entries
require fresh retrieval. Declare adoption or challenge explicitly. Never borrow a
root entry for an unverified subagent. See [context delivery](docs/knowledge-context.md)
for current transport limits, declarations, refresh and native opt-out.

When a tool call is blocked:
- Run `keepsail status` to see the change, its state, and the next step.
- Resume context with `keepsail change resume <change_id>`.
- If the gate blocks a tool call, stop and surface the block plus the next valid
  step (`keepsail status`) to the human. Do **not** try to disable or work
  around the gate yourself — overriding it is a **human-only** decision, and any
  bypass is recorded and disclosed at the merge gate. Whether to override is the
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

#### Turn-end authoring check

A **Stop** hook runs a turn-end authoring-time conformance check: when you finish a
turn, any ratified decision that opted in (`authoring_time: true`) has its check run
once; a failure is fed back as a non-blocking advisory so you self-correct next turn.
Like the PreToolUse gate, the Stop hook is INACTIVE until you `/hooks`-trust it.
{_AGENTS_MD_END}"""


class CodexAdapter(AgentAdapter):
    # Target OS for install planning (``os.name`` when ``None``); injectable so the
    # Windows and POSIX branches are tested on every platform.
    target_os: str | None = None

    def __init__(
        self, knowledge_context: bool | None = None, target_os: str | None = None,
    ) -> None:
        self.knowledge_context = knowledge_context
        if target_os is not None:
            self.target_os = target_os
    name: ClassVar[str] = "codex"
    version: ClassVar[str] = "0.1.0"
    capabilities: ClassVar[dict[str, bool]] = {
        "pre_tool_use_hook": True,
        "post_tool_use_hook": True,  # spike-verified: fires under `codex exec` (2026-07-01)
        "session_start_hook": True,
        "session_end_hook": False,
        "pre_commit_hook": False,
        "rules_file_injection": True,
        "mcp_server": True,
        "subprocess_execution": True,
        "turn_end_feedback_hook": True,  # Codex Stop hook (cut-2)
    }

    def detect(self, workspace: Path) -> bool:
        return (workspace / ".codex").is_dir()

    def install_hooks(self, workspace: Path) -> None:
        resolved_hook = shutil.which(_HOOK_BINARY)
        if resolved_hook is None:
            raise RuntimeError(
                f"{_HOOK_BINARY} not found on PATH; reinstall keepsail "
                f"(e.g. `pipx reinstall keepsail`) before installing the "
                f"Codex adapter."
            )
        resolved_cli = shutil.which(_CLI_BINARY)
        if resolved_cli is None:
            raise RuntimeError(
                f"{_CLI_BINARY} not found on PATH; reinstall keepsail "
                f"(e.g. `pipx reinstall keepsail`) before installing the "
                f"Codex adapter."
            )

        plan = self.plan_hook_install(
            workspace, hook_executable=resolved_hook, cli_executable=resolved_cli
        )
        assert plan is not None
        apply_settings_merge_plan(plan)

    def plan_hook_install(
        self, workspace: Path, *, hook_executable: str, cli_executable: str
    ) -> SettingsMergePlan:
        settings_path = workspace / LOCAL_CONFIG
        windows = (self.target_os or os.name) == "nt"
        enabled = self.knowledge_context
        if enabled is None:
            original = settings_path.read_bytes() if settings_path.exists() else None
            enabled = context_session_start_installed(
                original, transports=_DECODERS, agent=_AGENT
            )
        if enabled and not windows:
            raise CodexContextUnsupportedError(
                "Codex knowledge-context hooks are Windows-only: their retrieval "
                "protocol is pinned to the powershell-exit/v1 transport. Install the "
                "default Codex hooks with `keepsail adapter install codex "
                "--no-knowledge-context`."
            )
        transport = _POWERSHELL if windows else PosixSh()

        def hook(*args: str, cli: bool = False) -> dict[str, Any]:
            items = [lit(arg) for arg in args]
            if cli:
                items += [lit("--cli"), path(cli_executable)]
            return transport.encode(HookInvocation(hook_executable, tuple(items)))

        agent = ("--agent", _AGENT)
        context = ("--context",) if enabled else ()
        hooks = [
            ManagedHook("PreToolUse", hook(*agent, *context), matcher=_CODEX_MATCHER),
            ManagedHook(
                "SessionStart",
                hook(*agent, "--event", "session-start", "--context", cli=True)
                if enabled
                else transport.encode(
                    HookInvocation(cli_executable, (lit("change"), lit("resume")))
                ),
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
        return plan_settings_merge(
            settings_path, workspace_root=workspace, hooks=hooks, owns=_OWNS
        )

    def inject_context(self, change_id: str) -> str:
        result = subprocess.run(
            [_CLI_BINARY, "change", "resume", change_id],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        return result.stdout or ""

    def stop_should_check(self, payload: dict[str, Any]) -> bool:
        """Skip the continuation turn a prior block created (loop-safety). Codex's Stop
        payload carries `stop_hook_active`, spiked identical to Claude Code's."""
        return not _stop_protocol.is_continuation(payload)

    def format_stop_feedback(self, verdict: Verdict) -> str:
        """Codex Stop feedback = the shared Claude-Code-hook family envelope
        (`{"decision":"block","reason": ...}`). Spike-verified under `codex exec`:
        `reason` is the ONLY channel that reaches the model; adding systemMessage /
        additionalContext makes Codex report "Stop Failed" and drop the continuation."""
        return _stop_protocol.block_feedback(verdict)

    def agents_md_subsection(self) -> str:
        return _AGENTS_MD_SUBSECTION

    def local_config_relpath(self) -> str:
        return LOCAL_CONFIG

    def installed_detail(self) -> str:
        if self.knowledge_context is True:
            return ("Codex session-bound context hooks registered in .codex/hooks.json; "
                    "review and trust the exact hooks in the current Codex desktop before use")
        return (
            "PreToolUse + SessionStart + Stop hooks registered in .codex/hooks.json — "
            "run `/hooks` in Codex to trust the hooks before the gate is active"
        )

    def on_uninstall(self, workspace: Path) -> None:
        hooks_path = workspace / LOCAL_CONFIG
        original = hooks_path.read_bytes() if hooks_path.exists() else None
        restore_or_remove_managed_hooks(
            hooks_path,
            owns=_OWNS,
            events=_EVENTS,
            workspace_root=workspace,
            context_events=context_session_start_installed(
                original, transports=_DECODERS, agent=_AGENT
            ),
        )
