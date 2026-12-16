<!-- keepsail section begin · v0.1.0 · DO NOT EDIT MANUALLY -->
## Keepsail conventions

This project uses Keepsail, a product-work control layer across agent harnesses.

### Branch naming

Branch naming is YOURS — keep whatever convention your team already uses.
keepsail identifies a change by its **slug**, which it carries explicitly
in the PR metadata block (and, for framework adapters, the artifact frontmatter)
— NOT in the branch name. Naming a branch after the slug
(e.g. `2026-05-26-add-l1-anchors`) is a convenient default that lets CI resolve
the change with zero config, but it is optional, not required.

### PR creation

Use your framework's native PR command:

<!-- keepsail framework: plain -->
- No framework: drive lifecycle via `keepsail change start <slug>` / `keepsail plan ready <slug>` / `keepsail done <slug>`.
<!-- /keepsail framework: plain -->

<!-- keepsail framework: superpowers -->
- Drive the lifecycle with the superpowers skills (brainstorming → writing-plans → TDD). Plans live under `docs/plans/`.
- Mark an artifact for keepsail with YAML frontmatter: `change: <slug>` (identity) plus optional `stage: design|plan`.
  - `stage: design` declares intent; `stage: plan` (or omitted) means plan ready. A plan may also carry `scope` / `tier_hint`.
- Branch naming is yours — the slug travels in the `change:` frontmatter (and PR metadata), not the branch name.
<!-- /keepsail framework: superpowers -->

keepsail will automatically append a metadata block to your PR description
between `<!-- keepsail:metadata -->` markers.
**Do not modify content between those markers manually.**

### Agent-specific guidance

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
<!-- /keepsail agent: claude-code -->

<!-- keepsail agent: codex -->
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
<!-- /keepsail agent: codex -->

### Before opening PR

Ensure `keepsail verify` passes (tests, lint and any other checks configured in
`.harness/verification.yaml`).
If using a `done` skill, run `keepsail done <slug>` instead—it triggers
verify and emits the lifecycle event automatically.

Plan and code review are supplied by an external, user-recognized process.
Keepsail does not start reviewers, choose models, manage rounds, or turn a
failed/empty result into approval. Import the exact retained conclusion with
`keepsail review import <change> --evidence <path>`; the record must name
the current subject and an explicit decision. A skipped review is disclosure,
not approval.

An active delivery policy always requires plan approval. It requires code review
for `full` and matching `scope` changes; `off` and non-matching changes use
`code_review_not_required` with a recorded trusted base and policy. Every
delivery is one `attest write` record (attestation/v4). A Change that alters
the enabled recognition policy or the required checks must declare it with a
`RISK-BOUNDARY` plan commitment, and the owner records the decision with
`keepsail policy accept <change>`; that Change still delivers under the old
obligations. Do not run `policy accept` yourself unless the owner asks you to.
The first enabled policy is the owner's adoption (`init` / `policy enable`).

### File scope

Implement within the approved commitments and explicit restrictions. The initial
`scope.files` is an estimate; record added fixtures/files and implementation
adjustments with `implementation record --assessment <path>`, referencing the
effective approval and updating actual coverage before completion. New files or
HEAD changes alone do not require plan approval again. Changed commitments or
relaxed restrictions require a new plan candidate and recognized review approval.
Applicable code review and verification must still cover the exact current implementation.

### Knowledge conformance

Ratified knowledge records under `docs/knowledge/` (the directory is configurable)
are binding: keepsail hash-locks each record's text, delivers applicable records to
each Change, and, where configured, runs a record's executable check. Treat
`keepsail knowledge check` as a LOCAL SENSOR you consult while you work — CI runs it
too as the un-bypassable floor, so keep it green locally.

- **Before `plan ready`** deliver the applicable records for the plan's scope:
  `keepsail knowledge deliver <change> --operation-id <id> --expected-revision <rev>
  --scope <the same scope>`, and write the plan within them. Put
  `keepsail knowledge export <change> --for plan|code` verbatim into every review
  packet so the reviewer checks the subject against them.
- **At natural checkpoints** (a chunk done, before you commit) run
  `keepsail knowledge check --changed`. A non-zero exit means you violated a
  ratified record or edited a ratified record's text — fix it before
  continuing; don't push the drift downstream to CI.
- **Changed code that anchors a reviewable record?** Re-review the record against your
  change, then `keepsail knowledge reconcile <change> <id> --reason "..."`
  (`knowledge check --change <change>` lists what is missing). If the record no longer
  holds, do not reconcile: file `keepsail knowledge signal <id> --change <change>
  --reason "..."` and stop and ask the owner.
- **Never recognize knowledge yourself.** `keepsail knowledge recognize` is the
  owner's (or a recognized process's) act; it needs an interactive confirmation or a
  recognized conclusion. Don't hand-edit a record's status, authority, applicability
  or text either: the merge gate rejects any such change without a recognition.
- **Hit a trap worth remembering?** Propose it with
  `keepsail knowledge new <id> --text "..." --authority constraint|guidance
  --global|--path <p> --source "..."`.
  Filing costs nothing — a `proposed` record is excluded from every `knowledge check`
  verdict and has no authority — and unlike a note it has an exit: the owner
  recognizes it once the rule can be stated (arm it with a check if you can), or
  rejects it (`--decision reject`, which leaves it `retired`) once it stops being
  true. **Do not attach a `@knowledge:`
  sentinel to it until it is ratified** — a sentinel naming a proposed id is a
  dangling-up reference, which is a hard CI failure. Filing is free; anchoring is
  not. Do not open a scratch notes file or a pitfall directory either; a record with
  no lifecycle has no way to stop being wrong.
- **Closing a Change?** Before `done`, run `keepsail knowledge close-out <change>`
  (`--none "<why>"` when you proposed nothing). Owner rulings, review findings of
  principle and product-level pitfalls that should bind later product work become
  candidates; collaboration habits do not. Unresolved challenges, exemptions and doubts
  become signal files for the owner's queue (`keepsail knowledge queue`); commit them.
- **Attaching an executable check to a record?** Before you propose it, run
  `keepsail knowledge bite-test <id>` to confirm the check actually bites.
- `keepsail knowledge check` (full) and `keepsail doc check` are also
  CI gates — keep both green locally so a push never bounces.

**Arming a record with a check (the craft).** A check is a shell snippet that
exits nonzero when a record is violated; recognition bite-tests it so it can't be
hollow. Writing one that catches violations without false positives is judgment —
yours, not the tool's — and the recipe is:

- Pick the **brittle one-token signature** of a violation, not a broad word
  (`^import requests`, not `requests`, which also hits prose / yaml).
- Prefer import/access patterns over bare substrings to dodge prose false positives.
- The check runs through the host's `/bin/sh` and `grep`, so prefer portable
  patterns (avoid GNU-only `grep` extensions); it **must exit nonzero on
  violation** (`! grep ...` inverts grep's exit).
- A denylist is coarse by construction (`^import` misses `from X import …` forms);
  widen deliberately and record the ceiling in the decision body.
- **Scope the grep to source paths (e.g. `src/`), never `.`** — at ratify the
  check runs over the whole tree, so a bare `.` scans the record file itself
  (which holds the counterexample) and reports "check fails on current code".
- Add a check + a minimal counterexample, then
  `keepsail knowledge bite-test <id>` until it reports `bites`:

  ```check
  ! grep -rn '<brittle pattern>' <scoped paths>
  ```

  ```counterexample path=<relative/path>
  <one minimal violating line the check above must catch>
  ```

- **If there is no brittle signature, leave it context-only (tier-3)** — do not
  invent a hollow check just to have one.
- **The check MUST be read-only and reentrant.** With `authoring_time: true` the
  check runs concurrently with the other armed checks on every turn end, so it must
  not write source, caches, `.pyc`, lock files, or any temp under the working tree
  (two checks writing the same path would race). A conformance check should be a pure
  predicate — e.g. use `lint-imports --no-cache` so no cache file is written.
- **Keep the armed authoring set small.** Each armed check spawns a subprocess
  concurrently every turn end; a large armed set misuses the interactive budget (CI
  is the exhaustive path).
- **Not sure which decisions to make?** To discover candidate architecture norms
  in an existing codebase, point your agent at the discovering-architecture-norms
  skill: https://github.com/Dawinia/keepsail/blob/main/skills/discovering-architecture-norms/SKILL.md
  (private repo during v0.1 — the link needs repo access until the public release).

<!-- keepsail section end -->
