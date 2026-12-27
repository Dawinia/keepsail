# Claude Code adapter

The Claude Code adapter is keepsail's reference *agent* adapter in v0.1
(Codex ships as an experimental second adapter — see [Codex adapter](codex.md)).
It wires keepsail into Claude Code's runtime by registering three hooks
directly in `.claude/settings.local.json`
(the per-machine, conventionally-gitignored settings file — NEVER the committed
shared `.claude/settings.json` — because the hook `command` pins a
machine-specific absolute path that must not be committed):

- a **PreToolUse** hook that invokes the `keepsail-hook` binary on
  every `Edit` / `Write` / `MultiEdit` / `NotebookEdit` tool call (the
  deterministic gate enforcement path),
- a **SessionStart** hook that invokes `keepsail change resume` (no
  slug, so it resolves the active change) and lets Claude Code inject the
  resulting context dump into the session, and
- a **Stop** hook (`keepsail-hook --agent claude-code --event stop`)
  that, when a turn ends, runs the ratified, `authoring_time`-opted-in tier-1
  decision checks once and — on a violation — blocks the stop with a
  **non-blocking advisory** (`{"decision":"block","reason": ...}`) naming the
  decision, so the agent self-corrects before the merge gate. It never undoes an
  edit, never blocks twice (loop-safe via `stop_hook_active`), and fails open.

Claude Code's PreToolUse contract treats process exit code `2` as a hard
deny — that is how the harness blocks an `Edit` / `Write` without a CC
plugin API: `keepsail-hook` decides **in-process** (asks which
unfinished Change governs → `PreToolUseGate`), then exits `2` (block, stderr →
model) or `0` (allow). When that cannot be established, because a Change's log
cannot be read for example, it blocks and says what to repair. A file that is
not in this repository is judged by where it is, not by the state: outside every
governed work tree it is allowed and the reason is shown to you as a `systemMessage`;
in another governed work tree it is blocked
([What the gate governs](../concepts.md#what-the-gate-governs)). With the gate
disabled by `.harness/gate-disabled`, a bypass that could not be recorded is
shown to you as a `systemMessage`. No background daemon required. JSON `permissionDecision: deny` would
be cleaner but is blocked upstream (OPEN-ITEMS #3); exit-2 is the v0.1 fallback.

Auto-detected when the workspace contains a `.claude/` directory. If
`.claude/` is absent at install time, `install_hooks` creates it.

## Capabilities

| Capability | Implementation |
|---|---|
| `detect` | `.claude/` directory exists at the workspace root |
| `install_hooks` | Merges three entries into `.claude/settings.local.json` (PreToolUse + SessionStart + Stop) without clobbering existing entries; snapshots+rolls back on failure |
| `inject_context` | Shells out to `keepsail change resume <slug>` and returns its stdout (best-effort; empty string on non-zero exit) |
| `format_stop_feedback` | Renders a turn-end conformance `Verdict` into Claude Code's Stop-hook `{"decision":"block","reason": ...}` (or `""` when clean) |
| `agents_md_subsection` | Static block explaining the PreToolUse gate + Stop advisory behavior and recovery commands |
| `capabilities` | `pre_tool_use_hook`, `post_tool_use_hook`, `session_start_hook`, `rules_file_injection`, `mcp_server`, `subprocess_execution`, `turn_end_feedback_hook` (all `True`); `session_end_hook`, `pre_commit_hook` (`False`) |

## Install

`keepsail init` auto-installs this hook when it detects a `.claude/`
directory — no separate step needed. To install explicitly (or stand-alone in
a repo that already ran `init`), use `keepsail adapter install
claude-code`; to skip the auto-install during `init`, pass `init --no-agent`.

```bash
keepsail adapter install claude-code
```

### Minimum Claude Code version

keepsail writes every hook in Claude Code's **exec form**: `command` is the
absolute executable and `args` is the argument vector, which Claude Code spawns
directly with no shell on every OS. No quoting or path separators depend on Git
Bash, PowerShell or `sh`. This requires **Claude Code 2.1.332 or newer**; there is
no shell-form fallback.

Before writing anything, install resolves the `claude` CLI and runs
`claude --version` (5-second timeout). If `claude` is not on PATH, does not answer,
reports no parseable version, or reports an older version, install refuses and
writes nothing: an older host could run the gate hook without its arguments, and
`keepsail-hook` with no arguments allows every tool call by design. `init` reports
the same refusal as a per-integration plan error. To recover, install or upgrade
the Claude Code CLI so `claude --version` reports at least 2.1.332, or configure
other integrations with `init --integrations ...` / `init --no-agent`.

**Only the CLI is verified.** Claude Code also fires hooks from IDE extensions, the
Desktop app and cloud sessions, which read the same settings file but may run a
different version. Every surface used with the workspace must also be 2.1.332 or
newer; keepsail cannot check them, and the install message says so. `init`
checks the CLI while it previews integrations, so a missing or old `claude` is
reported there (up to the 5-second timeout) even when Claude Code is not selected;
it only blocks when Claude Code is selected. Downgrading
Claude Code below the minimum after install is unsupported. The merge gate remains
the authoritative floor for any edit made while the authoring-time gate was not
running. Uninstall performs no version check.

Mechanics:

1. Resolves `keepsail-hook` and `keepsail` to absolute paths via
   `shutil.which` — a missing binary raises `RuntimeError` before any write.
   Resolution happens at *install* time (not hook runtime) because Claude
   Code runs hooks with a minimal PATH; a bare reference would fail there.
   On Windows both must be real `.exe` files (exec form cannot spawn a `.cmd`).
2. Freezes the original settings bytes, complete desired bytes, and both
   resolved executable paths as one reviewed transaction. Apply revalidates
   those inputs before any backup or write.
3. Plans a **PreToolUse** entry: `matcher: "Edit|Write|MultiEdit|NotebookEdit"`,
   `command: "<abs keepsail-hook>"`, `args: ["--agent", "claude-code"]`,
   `timeout: 10`.
4. Plans a **SessionStart** entry (no `matcher` → fires on every session
   source): `command: "<abs keepsail>"`, `args: ["change", "resume"]`,
   `timeout: 10`. Plans a **Stop** entry (no `matcher` → fires on every turn
   end): `command: "<abs keepsail-hook>"`,
   `args: ["--agent", "claude-code", "--event", "stop"]`, `timeout: 10` (the
   outer bound; the inner authoring check budget is 8s).
5. Under an exclusive sibling lock, confirms the settings and executable paths
   still match the reviewed transaction, then writes the complete settings file
   once with an atomic replace.
6. Persists the row in `.harness/adapters.yaml` and injects the
   `<!-- keepsail agent: claude-code -->` subsection into `AGENTS.md`
   (replacing the no-agent anchor written by `init`).

Existing keepsail entries are recognized and replaced, never duplicated: exec-form
entries by their executable and arguments, and older shell-string entries
(including raw Windows paths such as `E:\...\keepsail.EXE change resume` that Git
Bash could not run) by a `keepsail`/`keepsail-hook` executable followed by the
keepsail arguments. A user hook such as `othertool change resume` is left alone.
Re-running `keepsail adapter install claude-code` therefore repairs an install
written by an older keepsail. Never hand-edit `.claude/settings.local.json` to do
this: it is the gate's own registration.

An absent settings file creates no backup. Changing an existing file creates
exactly one sibling
`settings.local.json.keepsail-backup.<time_ns>` containing its exact
original bytes. Reinstalls are idempotent: an unchanged file is not rewritten
and creates no backup.

The sibling lock is platform-neutral. A concurrent live writer is refused; a
lock whose owner process is gone is reclaimed, while a fresh corrupt lock is
left alone until it is old enough to be safely treated as stale. Symlinked
settings files are refused so atomic replacement cannot unexpectedly modify or
detach a linked target. The liveness path uses stdlib platform checks, including
native Windows process inspection.

## What it injects into AGENTS.md

The Claude Code subsection teaches the agent that a deterministic gate is
enforced and how to recover when an edit is blocked. Excerpt from
`ClaudeCodeAdapter.agents_md_subsection()` (the gate-block portion; the full
subsection also carries a review-protocol section):

```markdown
<!-- keepsail agent: claude-code -->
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
- **If a tool call is blocked by the gate:** stop, and surface the block plus the
  next valid step (`keepsail status`) to the human. Do **not** try to disable
  or work around the gate yourself — overriding it is a human-only decision, and any
  bypass is recorded and disclosed at the merge gate.
<!-- /keepsail agent: claude-code -->
```

The marker comments are load-bearing — install / uninstall locate the block
by exact marker match. Re-run `adapter install claude-code` if it drifts.

## Common issues

- **`adapter install claude-code` refuses with "require Claude Code 2.1.332 or
  newer".** See [Minimum Claude Code version](#minimum-claude-code-version):
  install or upgrade the Claude Code CLI so `claude --version` reports at least
  that version, then re-run.
- **SessionStart shows `E:Work...: command not found`.** The workspace still has
  shell-string hooks from an older keepsail. Re-run
  `keepsail adapter install claude-code`; it replaces them with exec-form hooks.

- **`adapter install claude-code` exits with `keepsail-hook not found
  on PATH`.** The PreToolUse shim is a separate console entry point that
  ships with the same wheel. Reinstall the package: `pipx reinstall
  keepsail` (or `pip install --force-reinstall keepsail`). Verify
  with `command -v keepsail-hook`.
- **`.claude/settings.local.json` reports `not valid JSON`.** The merge layer
  refuses to splice into a malformed settings file. Open the file, fix the
  JSON, and re-run. The previous keepsail run did not write — the
  snapshot rollback rules out a partial write.
- **`Edit` tool calls always blocked.** Run `keepsail status`. The
  hook output's `reason` field tells you which lifecycle rule fired (no
  active change / change is still in `INTENT_DECLARED` or
  `AWAITING_PLAN_REVIEW` / etc.). The gate only allows mutations at
  `PLAN_APPROVED`, `IMPLEMENTATION_IN_PROGRESS`, or `CODE_REVIEW_REJECTED`
  (see `src/keepsail/gates/decisions.py`). `AWAITING_PLAN_REVIEW →
  PLAN_APPROVED` advances through imported recognized plan approval. Follow
  `.harness/review-recognition.yaml` and obtain an explicit external conclusion
  for the frozen subject with its provenance; review transcripts, session logs
  and local locations are not copied into the evidence (guidance; keepsail does
  not check it). Import with
  `review import <change> --evidence <path>`. Execution and retries belong to that
  external process; failed/empty output and skips cannot approve implementation.
  Wait for pending review before editing. Code fixes use `implementation reopen`
  and fresh verification/code evidence; new files within approved commitments
  update implementation assessment/coverage. Changed commitments or relaxed limits
  need a new plan candidate and approval. See [Getting started](../getting-started.md).
  Framework adapters auto-emit `plan_ready` when
  their artifacts exist (OpenSpec watches `tasks.md`). If the gate is genuinely
  malfunctioning, a **human** (never an agent) can apply the emergency override
  documented in getting-started troubleshooting; any bypass is recorded and
  disclosed at the merge gate.
- **SessionStart shows a file path instead of the context.** Claude Code keeps at most
  10,000 characters of a hook's output. `change resume` without a slug stays within that and
  says what it left out, so a longer output comes from an older keepsail: update it.
- **SessionStart never injects context.** Confirm the hook is registered
  (`jq '.hooks.SessionStart' .claude/settings.local.json`); if absent, re-run
  `adapter install claude-code`. If present but no slug is active,
  `change resume` exits 0 with empty stdout — start one with `change start`.
- **Install says the settings or executable plan is stale.** Another process or
  PATH update changed an input after review. Rerun init or `adapter install
  claude-code`; the rejected transaction did not create a backup or write.
- **Install reports an update already in progress or an unsafe symlink.** Let
  the other settings update finish, or replace the symlinked settings file or
  parent directory with a regular workspace-local path, then retry. Planning,
  apply, and uninstall reject symlinks from the workspace root through
  `.claude/settings.local.json`. Stale owner locks are reclaimed automatically.

## Uninstall

```bash
keepsail adapter uninstall claude-code
```

Mechanics (reverse of install):

1. Under the same settings lock used by install, `on_uninstall()` restores the
   *earliest* `settings.local.json.keepsail-backup.<ts>` backup (the truly
   pristine pre-install copy). If no backup exists, it removes only the
   marker-owned PreToolUse, SessionStart, and Stop hooks, preserves unrelated
   settings, and prunes empty hook scaffolding. It removes the settings file
   only when nothing user-owned remains; writes use the same atomic replace as
   install.
2. Removes the `claude-code` row from `.harness/adapters.yaml`
   (verification.yaml prune is a no-op — Claude Code adds no checks).
3. Removes the `<!-- keepsail agent: claude-code -->` subsection from
   `AGENTS.md`, restoring the no-agent anchor so a future re-install has
   somewhere to land.

The `.claude/` directory is not deleted, even if `install_hooks` created it.

## See also

The optional [session-bound context](../knowledge-context.md) mode uses
`adapter install claude-code --knowledge-context`. It adds CLI-return observation
and entry prerequisites. Default installations remain compatible. Reinstalling
without a flag preserves the mode; `--no-knowledge-context` removes its callbacks.
Context-mode uninstall retains unrelated settings added after installation.
Actual host activation and replacement-session acceptance need separate evidence.

- [`docs/getting-started.md`](../getting-started.md) — the end-to-end
  walkthrough that installs this adapter alongside `openspec`.
- [`docs/cli-reference.md`](../cli-reference.md) — the full
  `keepsail adapter` command surface.
- [`examples/demo-openspec-claude/`](../../examples/demo-openspec-claude/) —
  a runnable demo wiring Claude Code + OpenSpec through the full lifecycle.
