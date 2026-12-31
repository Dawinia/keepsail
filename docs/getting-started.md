# Getting started with Keepsail

A 10-minute walkthrough of the full v0.1 lifecycle — from installing the CLI
to landing a PR with all gates green. By the end you'll have:

- A repo bootstrapped with the `.harness/` data plane and the bundled CI
  workflow.
- Two adapters installed (the OpenSpec framework adapter + the Claude Code
  agent adapter).
- One change driven through every gate: declared, implemented, verified,
  reviewed, merged, and archived.

The package-install examples in this guide assume a Unix shell (macOS or
Linux). Runtime support for `init` is broader and is described separately in
[Bootstrap a repo](#2-bootstrap-a-repo). For the full CLI surface see
[`cli-reference.md`](./cli-reference.md). For a runnable end-to-end example,
see [`examples/demo-openspec-claude/`](../examples/demo-openspec-claude/).

> **This is the full version of the README Quickstart.** The README shows the
> shortest path to *seeing* the gate work (ending at `INTENT_DECLARED` with a
> blocked edit). This guide takes a change all the way through every gate to a
> merged, archived PR.

---

## 1. Install the CLI

`keepsail` ships as a Python package; we recommend `pipx` so its
dependencies don't collide with your project's environment.

```bash
# From a checkout containing the migration; registry publication is pending:
pipx install .
keepsail --version
```

See the [migration guide](keepsail-migration.md) before upgrading an existing
installation. Registry installation and the bundled workflow's pinned package
require an actual Keepsail release; this source change does not publish one.

If you plan to use the bundled CI workflow (`init --setup-github`), you
also need the GitHub CLI:

```bash
brew install gh        # or your platform's package manager
gh auth login          # log in once per machine
```

That's it for one-time setup. Everything below is per-repo.

---

## 2. Bootstrap a repo

`cd` into the repo you want to harness. It can be brand new or an existing
project. `keepsail init` never deletes project code; it plans its managed
file changes and, in either interactive mode, shows the complete plan before
the first write.

```bash
cd path/to/your/repo
keepsail init --setup-github
```

The guided setup has five stages:

1. **Preflight** resolves the workspace and detects coding-agent integrations
   without writing. Review execution is not discovered or configured here.
2. **Configuration** selects coding-agent integrations and resolves existing-file
   conflicts. The generated external-review recognition policy is disabled until
   an owner later recognizes one concrete process.
3. **Review before writes** shows the selected integrations, disabled recognition
   policy, GitHub choice, grouped create/update/preserve actions, and any local
   settings files that will receive a backup. In an interactive mode, the
   workspace is unchanged until this plan is accepted.
4. **Apply** performs the named operations. Fast writes become completed rows;
   genuinely long or external operations may show activity, but the wizard does
   not invent percentages.
5. **Outcome** reports the real elapsed time and one next command on success.
   On partial failure, the ledger keeps completed writes visible, names the
   failed step and exit code, and gives a recovery command such as
   `keepsail init --force` after the named problem is corrected; it does not
   attempt a broad rollback of user-owned files.

On a full interactive terminal, use the arrow keys to move, Space to toggle a
choice, and Enter to accept it. The filled or empty indicator shows whether an
option is selected; with color enabled, only the selected indicator turns green
so labels remain easy to scan. At the final review, **Back** returns to
configuration. **Ctrl+C** interrupts setup. Detected coding integrations are
preselected and labeled `detected · recommended` on a fresh init. An unavailable
coding integration remains selectable but is not preselected. Init does not scan
review CLIs, select models, start producers, or write a local producer profile.
Existing governance/profile files are preserved as historical data and are not
used to authorize a new Change.

A representative guided terminal session looks like this (paths and selections
will reflect your machine):

```text
$ keepsail init --setup-github
┌ keepsail init
│
◇  Workspace  /work/my-project
│
◇  Integrations  Codex, Claude Code
│
◇  External review recognition  Disabled until owner configuration
│
◇  GitHub  Workflow and PR template
│
◇  Plan  11 files to write
│  .harness ×9 · AGENTS.md · .gitignore
│  5 unchanged hidden — --verbose to see them
│
◇  Harness configuration
◇  Agent integrations
◇  Repository guidance
│
▲  GitHub setup: GitHub repository settings need manual confirmation. Settings -> General -> Pull Requests.
│
└ Setup complete in 3.1s · Next: keepsail status
```

The session reads as one continuous clack-style flow: a single spine (`│`) runs
from the `┌` opener to the `└` result, one blank spine line separates each group,
and every completed answer or outcome collapses to a single `◇` line. While you
answer a question, Questionary draws its own live prompt frame (a `◆` question with
a `›` pointer); that frame is erased once you answer, leaving only the `◇` summary
on the spine.

The default guided review is a single `◇ Plan  N files to write` header with the
changed files inlined and one hidden-count line. Preserved and skipped files are
summarized as hidden unchanged detail, and successful apply steps are grouped by
user-visible outcome. Run `keepsail --verbose init` to expand exact
preserved/skipped and backup paths (as `Update`/`Create`/`Delete`/`Preserve`/`Skip`
and `Back up` rows on the spine) and show per-operation apply diagnostics. Verbose
mode changes only rendering; it does not change the reviewed plan or writes.

In the verbose review, if the plan will change an existing `.codex/hooks.json`
or `.claude/settings.local.json`, a **Back up** row lists that path. The default
review leaves that unchanged diagnostic detail collapsed.
The adapter transaction is frozen at review time: the original settings bytes,
desired bytes, and resolved `keepsail` executable paths are checked again
immediately before apply. If any of them changed, init stops before backing up or
writing and asks you to rerun configuration and review.

Running `keepsail init` again without `--force` keeps the recovery message
inside the same frame: run `keepsail status` first to inspect the current
setup. Use `keepsail init --force` only when you want to review and apply a
reconfiguration; it does not silently overwrite the existing setup.

TTY input with redirected output, `TERM=dumb`, or another cursor-limited
terminal uses the same stages in deterministic plain text. It asks exactly one
yes/no question per option and never asks for comma-separated input. If Unicode
is unsafe, the rail uses `|`, `+`, `*`, and `x`, while plain status rows use
words such as `OK`, `WARN`, and `FAIL`; color and glyphs never carry meaning by
themselves. When the output stream itself accepts only ASCII, non-ASCII path
characters remain identifiable as deterministic escapes such as `\u9879\u76ee`
rather than being dropped or causing setup to crash.

`--yes` skips only the final confirmation in an interactive mode. It does not
select integrations or resolve conflicts with existing files. When stdin is not a TTY, `init` preserves
the scriptable behavior: it does not prompt or read user CLI configuration and
applies immediately from explicit flags and existing workspace defaults, so CI
and redirected scripts do not need `--yes`.

The installed `init` and event-backed lifecycle commands are designed for native
Windows (including Windows Terminal and PowerShell), macOS, Linux, and WSL.
Their Windows entrypoint, event lock, state-rebuild lock, and review-bundle Git
decoding paths have automated coverage. A real Windows TTY session has not yet
been manually verified, so report terminal-specific rendering or key-handling
differences if you encounter them. The optional observer daemon remains
POSIX-only because it uses `fork` and POSIX process-liveness semantics; native
Windows lifecycle support does not imply `observe start` support. The Unix
package-install commands in [Install the CLI](#1-install-the-cli) are examples
for that shell environment, not a runtime requirement.

When its output is redirected or piped, keepsail writes UTF-8 on every platform,
whatever the locale; a terminal keeps its own encoding. A character that cannot be
encoded is shown as an escape and does not make the command fail. To choose another
encoding, set `PYTHONIOENCODING`; it is then used as given, and a character it cannot
encode can make the command fail. An error handler alone, such as `:strict`, is used
with the encoding above. PowerShell decodes what a native command pipes to it
with `[Console]::OutputEncoding`; where that is not UTF-8, set it first or non-ASCII
text is garbled:

```powershell
[Console]::OutputEncoding = [Text.UTF8Encoding]::new()
```

What `init --setup-github` applies after interactive confirmation (or
immediately when stdin is not a TTY):

1. Creates `.harness/` with an empty `events.jsonl` (the place of the former
   single log; each change's own log comes with its first event), tracked
   skeleton configuration, and a `review-recognition.yaml` that stays a disabled
   skeleton unless you adopt a policy (see
   [Adopting, using and changing the delivery policy](#adopting-using-and-changing-the-delivery-policy)).
   `adapters.yaml` is created only when an integration is selected. Existing
   `review-governance.yaml` and `review-profiles.local.yaml` are preserved and
   inert for new Changes. Init never installs a third-party agent or reviewer
   producer binary.
2. Writes `AGENTS.md` (or extends an existing one) with a `keepsail`
   section your AI agent will read.
   Selected integrations install their existing local gate hooks as one atomic
   settings transaction. A fresh local settings file creates no backup; changing
   an existing file creates exactly one sibling backup containing its original
   bytes; an unchanged reinstall neither writes nor backs up. Pass `--no-agent`
   to skip integration configuration.
3. Writes `.github/workflows/keepsail.yml` — the 5-job CI workflow
   (pr-decorate / pr-validate / attest-verify / decision-check / doc-check).
   Read [Which keepsail CI installs](#which-keepsail-ci-installs) before you
   push it.
4. Writes `.github/pull_request_template.md` with the required metadata
   block that links a PR to a change.
5. Best-effort enables repo `auto-merge` + `squash` settings on GitHub
   (skipped silently if you don't have admin on the repo).
6. Lists `pre-commit` / `pre-push` in `.harness/gates.yaml` as planned
   cold-path gates. Actual `.git/hooks/` install is v0.2 — see the
   [Limitations](limitations.md) / OPEN-ITEMS #2.

Verify:

```bash
ls -la .harness/
cat .github/workflows/keepsail.yml | head -10
keepsail status
```

If you're not yet ready to wire up CI, run plain `keepsail init`
(without `--setup-github`) — everything still works locally; you just don't
get the CI workflow yet.

---

## 3. Install adapters

An *adapter* tells keepsail how to translate between its lifecycle
events and a specific framework (e.g. OpenSpec, Spec Kit) or agent (e.g.
Claude Code, Cursor). v0.1 ships:

- **Framework adapters:** `openspec`, `superpowers`, and `plain`.
- **Agent adapters:** `claude-code` and `codex` (experimental).

For this walkthrough we'll wire up the canonical pair:

```bash
keepsail adapter install openspec
keepsail adapter install claude-code
```

(If `init` detected a `.claude/` directory it already auto-installed
`claude-code`, so `adapter install claude-code` is just an idempotent re-run
here — run it explicitly only if you used `init --no-agent` or added `.claude/`
later.)

`adapter install openspec` does:

- Registers OpenSpec hooks (watches `openspec/changes/` for `proposal.md`
  and `tasks.md`).
- Adds adapter-provided verification checks to `.harness/verification.yaml`
  (e.g. `openspec validate <slug> --strict --json`).
- Persists the entry in `.harness/adapters.yaml` so future commands know
  it's enabled.

`adapter install claude-code` does:

- Writes `PreToolUse` + `SessionStart` hooks into `.claude/settings.local.json`
  (the per-machine, conventionally-gitignored settings file — not the committed
  `.claude/settings.json` — because the hook command pins a machine-specific
  absolute path) so Claude Code consults keepsail before every `Edit` /
  `Write` tool call. The hooks use Claude Code's exec form (`command` + `args`,
  no shell), which requires **Claude Code 2.1.332 or newer**.
- Checks `claude --version` first and refuses, writing nothing, if the Claude
  Code CLI is missing or older. Recovery: install or upgrade the Claude Code CLI,
  or run `init --integrations ...` / `init --no-agent` to configure other
  integrations. Only the CLI is checked; any IDE extension, Desktop app or cloud
  session used with the workspace must also be at least 2.1.332. Details:
  [Claude Code adapter](adapters/claude-code.md#minimum-claude-code-version).
- Extends `AGENTS.md` with a Claude-Code-specific subsection.

On macOS/Linux, `adapter install codex --knowledge-context` is refused (that mode
is Windows-only); if an earlier context install makes `init` report a Codex plan
error, run `keepsail adapter install codex --no-knowledge-context` first. See
[Codex adapter](adapters/codex.md#hook-command-form).

Confirm both registered:

```bash
keepsail adapter list
```

You should see two rows, both with `enabled: true`.

---

## 4. Declare a change

Every code modification flows through a **change** — a kebab-case slug
that's also the git branch name. Declare one before you start editing:

```bash
keepsail change start "2026-06-01-add-greeting"
```

What happens:

1. Slug is validated (kebab-case, 3-80 chars, ASCII).
2. An `intent_declared` event is appended to the change's own log,
   `.harness/changes/<slug>/events.jsonl`.
3. This slug is now in state `INTENT_DECLARED`, which is derived from that log.

The recommended slug shape is `YYYY-MM-DD-<topic>` — it isn't enforced but
keeps your change list time-sortable.

> For the full lifecycle state/transition reference, see [state-machine.md](state-machine.md).

Check status:

```bash
keepsail status
```

You should see the new change in state `INTENT_DECLARED`.

---

## 5. Let the agent implement

This is where Claude Code (or your agent of choice) takes over. The agent
sees the `AGENTS.md` keepsail section + the active change context and
starts editing. The hot-path gate enforces lifecycle rules:

- In `INTENT_DECLARED`, authoring the plan document is allowed for any path
  matching `.harness/plan-paths.yaml`. `init` ships that file with the OpenSpec
  pattern (`openspec/changes/{slug}/*.md`) enabled by default, so writing
  `proposal.md` / `tasks.md` under this change's `openspec/changes/` directory is
  unblocked out of the box — the OpenSpec adapter then watches for them and
  emits `plan_ready` automatically → `AWAITING_PLAN_REVIEW`. Everything else
  (source files) stays blocked until then. Working notes that aren't part of
  the plan itself go in `.harness/scratch/<slug>/`, writable in every state.
- The plan must be submitted for review before implementation. keepsail does
  not run, retry, or configure a reviewer. `plan ready --plan <path>` snapshots
  the finite adopted document set (including the matching spec and
  `docs/product-foundations.md` when present) and the binding commitments.

  ```bash
  keepsail plan ready my-first-change \
    --scope "[docs/plans/my-first-change.md, src/app.py]" \
    --plan docs/plans/my-first-change.md \
    --commitment O1="observable behavior"
  ```

  The resulting plan subject is the authority boundary. An external process may
  produce a JSON conclusion, but it becomes lifecycle evidence only when the
  owner has enabled `.harness/review-recognition.yaml` for that exact process,
  issuer, version, and evidence form. The shipped policy is disabled. Import
  the conclusion with:

  ```bash
  keepsail review import my-first-change --evidence plan-review.json
  ```

  The recognition policy is the only active review configuration. The old
  governance and local producer-profile files are retained unchanged for
  historical readers; they do not select a producer, model, round, retry, or
  TTY workflow for a new Change.

  The imported record must name the exact subject, contain an explicit
  `approve` or `reject`, carry provenance (by guidance, without local paths;
  keepsail does not check this), and use the
  recognized process. Empty output, a failed producer, an old skip, or a stale
  subject is not approval. A rejected or superseded revision must be withdrawn
  explicitly before the previously approved plan can reach completion:

  ```bash
  keepsail plan withdraw my-first-change \
    --candidate <subject-id> --reason "revision not adopted"
  ```
- After plan approval, run `keepsail implementation start my-first-change`.
  Now in `IMPLEMENTATION_IN_PROGRESS`, the agent can edit source code. If it
  tries to `Edit` before the lifecycle permits it, the `PreToolUseGate` blocks
  the tool call.
- Before `done`, record the implementation assessment and complete coverage
  manifest. `done` executes the required checks and freezes the code subject.
  If the trusted policy requires code review, obtain and import code evidence:

  ```bash
  keepsail implementation record my-first-change --assessment implementation.json
  keepsail done my-first-change
  keepsail review import my-first-change --evidence code-review.json
  ```

  Under an active v2 policy, `off` and non-matching `scope` changes instead
  record `code_review_not_required` with the trusted base, policy and reason.
  `status` and `report` show that decision. If an interrupted completion leaves
  a pending transaction, `keepsail change recover-completion my-first-change`
  resumes the exact append; ordinary event writes wait for recovery.

  Scope rules use literal repository paths and inspect both sides of a rename.
  New delivery checks reject Git names that cannot be represented safely by
  those rules, including backslashes, glob characters, and leading or trailing
  whitespace; they are not silently converted into another path. The status
  applicability preview uses the committed Git diff, not uncommitted edits.

  Evidence is not a claim that a particular model or TTY was used; it is an
  owner-recognized external conclusion bound to the exact subject. Code-only
  fixes can use `implementation reopen`; changes to approved commitments or relaxation of an explicit limit require `plan redeclare --plan ...`, a new plan
  subject, and a new plan conclusion. File additions within approved commitments update assessment/coverage without
  new plan approval; applicable code review and verification still cover the
  exact current implementation.

> **Note**: `plan_approved` and `code_review_passed` are lifecycle milestones,
> but the active core can emit them only from imported, recognized evidence. A
> review skip remains a disclosed historical escape hatch and cannot create new
> plan authority. Plain-mode advances past `INTENT_DECLARED` with the manual
> `keepsail plan ready` command; framework adapters may emit `plan_ready`
> from their artifacts.

> **Revising a plan without silently expanding authority.** In `PLAN_REJECTED`,
> the gate allows editing the marked plan documents through the normal
> `Edit`/`Write` tools; source files remain blocked. Re-submit the revised
> subject and conclusion with `plan ready --plan ...` for the initial plan, or
> `plan redeclare --plan ...` when an already-approved plan's commitments, scope,
> or explicit limits change. A pending B2 candidate must be explicitly
> withdrawn if it is not adopted; a late conclusion never reactivates it.

You don't have to do anything — the hooks installed by
`adapter install claude-code` handle this transparently. The gate enforces
in-process (no background daemon required). If you want to
inspect what the gate would decide right now:

```bash
keepsail gate check pre-tool-use --tool Edit --file src/foo.py
```

If you want to manually walk events (e.g. when no framework adapter is
emitting them yet), you can sync them:

```bash
keepsail adapter scan-once openspec    # one-shot read of openspec/changes/
keepsail event log 2026-06-01-add-greeting    # see what's been emitted
```

---

## 6. Check conclusions and `done`

Every required check in `.harness/verification.yaml` names where its
conclusion comes from:

- **local** (a `command`, the default): `keepsail verify` runs it and records
  the conclusion, bound to the committed product content and to the check's
  exact definition. The worktree must be clean before and after the run. A check
  that already passed for the same content and definition is not run again
  (`--rerun` forces it).
- **ci** (`source: {ci: {workflow: <path>, jobs: [<check-run name>, ...]}}`, no
  command): the host CI runs it. `keepsail verify` reports it as coming from
  CI; after CI has finished on the pushed candidate commit, record its
  conclusion with

  ```bash
  keepsail checks import <slug>            # the check runs of HEAD (--commit <sha> for another)
  ```

  It reads the commit's GitHub check runs through `gh`; the check passes only
  when every listed job succeeded. A missing, queued, skipped, cancelled or
  failed job is recorded as such, never as a pass. Only GitHub is supported;
  other hosts use local checks.

`keepsail status <slug>` lists each required check for the current candidate
as not checked, failed (with the reason, e.g. a timeout), no conclusion or
passed. Run the local checks with:

```bash
keepsail verify
```

Exit codes:

- `0` — all `must_pass` checks passed; you can move on.
- `1` — a sensor crashed or timed out (see stderr).
- `2` — at least one `must_pass` check failed; fix and re-run.
- `3` — `.harness/verification.yaml` is missing (re-run `init`).
- `4` — `--pr <num>` resolution failed (gh fetch / no metadata block / missing Change field).

See [`cli-reference.md`](./cli-reference.md) for the full semantics.

`verify` doesn't advance the lifecycle. To freeze the implementation as the
code-review candidate, use `done`:

```bash
keepsail done
```

`done` runs only keepsail's own baseline checks, never the project's checks;
check conclusions and the code review can be recorded in either order, and
`attest write` requires every required check to have passed for the delivered
content. When code review applies `done` emits
`implementation_complete` and enters `AWAITING_CODE_REVIEW`. When an active v2
policy does not require it, the completion and `code_review_not_required`
events are recorded as one recoverable transaction and the Change reaches
`READY_TO_MERGE`. If a prerequisite fails, `done` does not advance.

### Adopting, using and changing the delivery policy

Initialization alone does not enable a review process. Who decides what counts
as a review conclusion, which deliveries need code review and which checks are
required is the owner's decision; keepsail records it, applies it, and makes
every later change of it visible.

**1. Adopt (once, by the owner).** While no policy is enabled there is no
recognized review process, so the first enabled policy is initial setup, not a
Change. Answer "whose review conclusions count?" when `init` asks on an
interactive terminal, or give the answer as flags:

```sh
# Plan conclusions are the owner's own json conclusions, imported with `review import`:
keepsail init --recognize owner --code-review off
# Or an external process (its id, version and issuer), with scoped code review:
keepsail init --recognize external --process-id team-review \
  --process-version team-review/v3 --issuer review-bot \
  --code-review scope --code-review-scope src
```

Without a choice, non-interactive `init` keeps the disabled skeleton; run
`keepsail policy enable` (same questions and flags) when you are ready. Both
show the required checks taken from `.harness/verification.yaml`, write an
enabled `review-recognition/v2` whose `required_checks_digest` matches them, and
run only while the trusted base has no enabled policy. `init --force` never
rewrites an existing `review-recognition.yaml`.

Commit the result to the target branch as the adoption commit — the same step
as pushing the initial commit to `main` — and then enable branch protection and
CI. This step does not pass through keepsail's gate: there is no enabled policy
yet to bypass. Trust starts from the first policy the owner writes (see
[Limitations](limitations.md)).

**2. Daily use.** Every Change goes `change start` → `plan ready` → `review import`
→ implementation → `done` → PR. Obligations always come from the policy and
required checks committed on the trusted base.

**3. Change the rules.** Changing an enabled policy (another process, code
review relaxed or strengthened, the policy disabled or removed, v1 → v2) , the
required checks (any change to the `.harness/verification.yaml` file, also
one that leaves the required checks themselves unchanged) or a workflow file
that a CI-sourced required check names is a risk-boundary change, whether or
not the trusted base has an enabled policy:

1. Declare it in the plan: `plan ready … --commitment "RISK-BOUNDARY=<what changes and why>"`,
   and obtain the plan approval as usual.
2. Commit the policy and/or check change.
3. The owner records the decision on that Change:

   ```sh
   keepsail policy accept <change>
   ```

   It reads the committed `HEAD` (uncommitted policy or check edits are
   refused), prints every obligation change, and appends one
   `policy_change_accepted` event bound to the effective plan approval.
   Rebasing and code fixes keep it valid; changing the target policy, a check
   definition or the approved plan requires accepting again.
4. `done`, `attest write` and the merge gate require the latest acceptance to
   match the recomputed change exactly. The Change making the change still
   delivers under the **old** policy and checks (code review, required checks).
   A changed CI workflow cannot be checked under its old definition: CI runs the
   candidate's workflow, so the gate accepts those CI conclusions only when the
   owner explicitly accepts that with
   `keepsail policy accept <change> --accept-candidate-workflows`.

`status`, `report` and the PR metadata show the change, its itemized
differences, who accepted it and when. The record is visible owner evidence,
not a cryptographic identity: in a single-person setup the agent shares the
owner's Git identity (see [Limitations](limitations.md) and #158).

### Upgrading from signed policy transitions

Earlier versions authorized policy changes with Ed25519-signed records,
`policy-authority.yaml`, activation replay and initial-trust confirmations.
This version reads the effective policy directly from the trusted base and no
longer verifies signatures:

- `.harness/policy-authority.yaml` and `.harness/policy-initial-trust.json` are
  ignored; `status` and `verify` say they can be deleted. Deleting them is not a
  risk-boundary change — but keep `policy-authority.yaml` until your merge
  gate runs the new version, because the old verifier still reads it.
- A policy's `activation` field is optional and only descriptive now.
- **Order the upgrade reader-first.** The old verifier accepts only signed
  authorizations: while the merge gate still runs it, a risk-boundary change is
  refused for a missing signed authorization. Deliver the keepsail upgrade itself
  first, as an ordinary Change that changes neither the policy nor the required
  checks; once it is merged and the gate runs the new version, later Changes can
  use `policy accept`. In the bundled workflow the gate runs the version named by
  `KEEPSAIL_PACKAGE` (see [Which keepsail CI installs](#which-keepsail-ci-installs)).
- **If your trusted policy lists `signed-plan-decision`** (the maintainer plan
  process), this version refuses it with migration guidance instead of
  reinterpreting it. Migrate with the previous version first: deliver one
  signed transition that changes the plan process to a json owner conclusion,
  merge it, and only then upgrade. The change of recognition rules is then
  signed off under the old mechanism and recorded.
- In-flight Changes whose plan approval relied on the signed continuation list
  of an old transition re-obtain their plan approval under the effective policy;
  `status` names the reason.

---

## 7. Open a PR

Create the PR with your normal git workflow (`gh pr create`, `git push`,
etc.). You can use any branch naming convention. The pull request template
(installed in step 2) has a Keepsail metadata placeholder.

> **If your GitHub repo is brand-new (no commits on `main` yet)**: push an
> initial commit to `main` before opening a feature-branch PR — `gh repo
> create --private --add-readme` (or any `git push origin main`) sets up
> the base branch the PR will target. Otherwise `gh pr create` fails with
> "remote has no branches".

If the PR opens with an empty placeholder, include a new or updated plan
in the PR, such as `docs/plans/2026-06-01-add-greeting.md`, with:

```yaml
---
change: 2026-06-01-add-greeting
stage: plan
---
```

The plan must match a configured plan path. On opening, Keepsail fills the
placeholder using the unique slug from eligible changed plans. An existing
valid `Change:` field takes precedence. Missing identity, conflicting plan
slugs, and invalid metadata fail the job.

When the PR opens, the CI workflow runs five jobs:

1. **`pr-decorate`** — on opening, resolves the slug and fills the metadata
   block. With a local Change log, `keepsail pr emit-opened` also records
   `pr_opened`. A fresh checkout uses the metadata-only bootstrap. The next
   job waits for decoration on opening.
2. **`pr-validate`** — runs `keepsail pr validate <PR> --base ... --head ...`:
   the metadata block must be complete and name a Change whose delivery record
   (`.harness/attestations/v4/<slug>.jsonl`) this PR adds or changes.
3. **`attest-verify`** — runs `keepsail attest verify --base ... --head ...`
   and blocks unless every changed file is covered by a compliant delivery
   record and every required check has a passing conclusion for exactly this
   content. The policy and the required checks come from the base commit; the
   workflow file itself comes from the PR (see [limitations](limitations.md)).
   The job does not run your checks again. To have CI run one, declare it with a
   `ci` source, run it in your own job, and record its conclusion with
   `keepsail checks import`.
4. **`decision-check`** — runs `keepsail knowledge check` (referential
   integrity + text-lock + executable checks; see §10).
5. **`doc-check`** — runs `keepsail doc check`; blocks if a derivable doc
   drifted from its generator.

A failed job blocks the merge only if branch protection requires it. Require
`pr-validate`, `attest-verify`, `decision-check` and `doc-check`. No job archives
the merged Change; you do that yourself (see §8).

### Which keepsail CI installs

Every job installs the package named by `KEEPSAIL_PACKAGE` at the top of
`.github/workflows/keepsail.yml`. The default is the version that wrote the
file, for example `keepsail==0.1.0`. **That default cannot be installed until
the version is published on PyPI.** Until then, or to pin a source, use a Git
address your CI can read with a full commit id:

```yaml
env:
  KEEPSAIL_PACKAGE: git+https://github.com/Dawinia/keepsail@<full commit id>
```

### Updating a workflow installed earlier

Keepsail does not change a workflow that is already in your project. Earlier
versions had eight jobs; `verification`, `candidate-acceptance` and
`on-merge` are gone. They need a Change log or keepsail's own test files, which
a CI checkout of your project does not have (step 4 names the exception). To
update:

1. Replace `.github/workflows/keepsail.yml` with
   [`keepsail_workflow.yml`](../src/keepsail/templates/keepsail_workflow.yml)
   from the keepsail version you use, and carry over your own edits.
2. Set `KEEPSAIL_PACKAGE`.
3. In your branch protection or ruleset, remove `verification`,
   `candidate-acceptance` and `on-merge` from the required checks; otherwise a PR
   waits for a check that never runs. Add `attest-verify` if it is missing: a job
   blocks a merge only when it is a required check.
4. If your project has no review policy enabled, `verification` was the job that
   ran your checks in CI. Run them in a CI job of your own and require that job.

Do not use `keepsail init --force` for this: it also resets other files under
`.harness/`, such as `verification.yaml`, to their defaults.

---

## 8. Merge

After the applicable external code evidence is imported and all required checks
pass, you (or auto-merge) squash-merge to `main`. keepsail does not notice the
merge by itself. Archive the Change in the workspace that holds its log, which is
where it was developed:

```bash
git fetch
keepsail on-merge
```

What `on-merge` does:

1. Looks at every `READY_TO_MERGE` Change in this workspace, or only at the one
   given with `--change <slug>`. A Change is merged when the target branch holds a
   delivery record (`.harness/attestations/v4/<slug>.jsonl`) of its latest
   completion. The target branch is the one keepsail delivers against: the default
   branch of `origin` (`origin/HEAD`), else `origin/main`, else the local `main`.
2. For a merged Change, emits a `merged` event with the commit that brought the
   record (the latest commit on the target branch that changed it). The state
   advances directly to `ARCHIVED`; there is no further step.
3. A Change that is not merged is named and left as it is. If keepsail cannot tell,
   a precondition refuses the event, or the Change's log changed while it was being
   checked, it writes nothing for that Change, gives the reason and exits with 1. If
   writing the event fails halfway, it says that the outcome is not known; look at
   `keepsail status` before trying again. The other Changes are still handled.

A Change that was merged without a delivery record, or only into another branch, is
not found. Name the commit yourself; it is recorded as given:

```bash
keepsail on-merge --commit <sha> --change <slug>
```

`on-merge` goes by the delivery record and does not check the code again. If only the
record reached the target branch, which the merge gate prevents when it is in use, the
Change is archived although its code is not there. Archiving is final: the log and the
code are kept, but continuing the work needs a new Change.

CI cannot archive the Change: a CI checkout has no Change log, so `on-merge --commit`
is refused there. The bundled workflow therefore has no job for it.

---

## 9. Inspect after the fact

A few read-only commands that are useful for debugging or auditing:

```bash
keepsail status                                  # all active changes
keepsail status --all                            # include ARCHIVED + ABANDONED
keepsail event log 2026-06-01-add-greeting      # this change's event history
keepsail event log --type pr_opened --limit 20  # global filter
keepsail knowledge list                          # all knowledge records
keepsail knowledge show d-some-record            # one record
keepsail state verify                            # invariant-check events.jsonl
```

---

## 10. Bind knowledge to agents and code (optional)

The lifecycle above governs *how a change moves*. A second layer governs *whether
the work honors the knowledge a human recognized*: constraints and guidance live as
records in `docs/knowledge/`, every Change receives the ones that apply to it, and
the code cannot silently violate or overturn them.

**1. Propose a record; the owner recognizes it.** An agent (or anyone) proposes:

```bash
keepsail knowledge new d-passwords --authority constraint --global \
  --text "Passwords must be stored with bcrypt — never MD5." \
  --source "owner: security review 2026-06"
```

A proposed record has no authority. The owner recognizes it in their own terminal
(`keepsail knowledge recognize d-passwords --decision ratify --by <owner> --process
<process> --change <slug>`); that is the only way a record gains, changes or loses
authority, and it freezes a hash of the body. Agents never recognize.

**2. Every Change receives what applies to it.** Before `plan ready`, deliver the
applicable set for the plan's scope estimate; the same delivery obligation holds at
implementation start, completion, code review and merge:

```bash
keepsail knowledge deliver <slug> --operation-id <id> --expected-revision <rev> \
  --scope "[src/auth/passwords.py, docs/plans/<slug>.md]"
keepsail knowledge export <slug> --for plan   # the constraints for the reviewer's packet
```

`knowledge export` prints the constraints bound to the plan or code subject that is
awaiting review, so the reviewer checks the work against them. That includes a plan
revision submitted during implementation.

**3. Anchor the code to it.** Drop a `# @knowledge:d-passwords` comment next to the
code that implements it. `keepsail knowledge check` enforces **referential
integrity**: an anchor naming no ratified record blocks; a ratified record with no
anchor warns. It also blocks when a ratified record's body was edited without a new
recognition (**text lock**).

**4. (executable check) The code can't silently violate the record.** Give the
record a runnable check + a counterexample, inline in its `.md` body:

````markdown
```check
! grep -rIn "md5(.*password" src/
```

```counterexample path=src/legacy.py
pw = md5(user.password)
```
````

Prove the check *bites* with `keepsail knowledge bite-test <id>` — it must pass on
your current code **and** fail with the counterexample injected. Then `knowledge
check` runs it on every invocation; code that trips it is blocked (exit 2).

```bash
keepsail knowledge check            # referential + text-lock + executable, full
keepsail knowledge check --changed  # local fast path: only touched anchors
```

**5. (reviewable records) Changed anchored code is re-reviewed.** A record with a
`review` block instead of a check cannot be judged mechanically. When a Change
modifies code that anchors such a record, its author re-reviews the record against
the change and states the result in the Change's own trace:

```bash
keepsail knowledge reconcile <slug> d-some-record --reason "why it still holds"
```

`done`, `knowledge check --change <slug>` and the merge gate refuse a Change whose
changed anchored code has no current statement. If the record no longer holds, do not
reconcile: ask the owner to revise or retire it.

> Records you can't reduce to a runnable check or a review criterion are recorded as
> **context** — they show up in the `hard:context` ratio `knowledge check` prints, but
> never gate. This is deliberate: there is no ground truth to mechanically judge prose
> intent against.

> **Arming architecture rules.** The grep example above is a security rule; the
> flagship use is dependency-direction / layering rules ("core must not import the
> web layer"), where grep is a foot-gun and an import-graph checker is the right
> tool. See [Arm an architecture rule](architecture-fitness.md) for a
> language-by-language guide (Python / TypeScript / Go, and the honest gaps for
> Rust / Java / C-C++).

**Attestation trail.** When you open a PR, the CI `attest-verify` job requires every
changed file to be covered by a verified delivery record
(`keepsail attest write <slug>` writes it to `.harness/attestations/v4/<slug>.jsonl`). This
is what makes the merge gate refuse work that skipped a lifecycle step.

---

## 11. Next steps

- **Adapt for your framework**: if you don't use OpenSpec, install the
  `plain` framework adapter instead and define your own verification checks
  in `.harness/verification.yaml`.
- **Add custom verification checks**: edit `.harness/verification.yaml` and
  add entries under `checks`. A check with a `command` runs locally through
  `keepsail verify`; a check with `source: {ci: {workflow, jobs}}` is concluded
  by those CI jobs and recorded with `keepsail checks import`.
- **Tier-tag your changes**: `Micro` / `Normal` / `Large` record an estimate on
  the change (`--tier-hint`). They do not change how checks fail; what fails a
  change is each check's own `must_pass` setting.
- **Read the full reference**: every command's flags, defaults, and exit
  codes are documented in [`cli-reference.md`](./cli-reference.md).
- **Discover which rules to arm**: point your Code Agent at the
  [discovering-architecture-norms skill](https://github.com/Dawinia/keepsail/blob/main/skills/discovering-architecture-norms/SKILL.md)
  to sweep your codebase and propose candidate architecture norms (hypotheses you
  then judge and ratify). The keepsail repo is private during v0.1, so the
  link requires repo access until the public release.

---

## 12. Tuning the dead-reference gate for non-C-family languages

`keepsail doc refs` flags backtick code-symbols in your prose docs that no
longer resolve in source. It recognizes a "code symbol" with a default identifier
pattern that fits C-family languages (Python, JavaScript/TypeScript, Go, Rust, Java,
C#, …): `[A-Za-z_][A-Za-z0-9_]*` with snake_case / camelCase shape. These work with
zero configuration.

A language with other identifier conventions — Ruby's `valid?` / `save!` methods, or
`@ivar` / `$global` — can tune the pattern in an optional `.harness/language.yaml`:

```yaml
doc_refs:
  identifier_pattern: '[@$]{0,2}[A-Za-z_][A-Za-z0-9_]*[?!]?'   # Ruby
```

The single pattern drives both source tokenization and doc-span recognition, so they
stay consistent. A missing, malformed, or un-compilable config silently falls back to
the C-family default — it never breaks the gate.

---

## Common issues

**`keepsail: command not found` after `pipx install`**

`pipx` installs into `~/.local/bin` (Linux) or `~/Library/Application Support/...`
(macOS). Make sure that directory is on your `$PATH`. `pipx ensurepath`
adds it for you.

**`init --setup-github` fails with `gh: command not found`**

Install GitHub CLI (`brew install gh`) and run `gh auth login`. You can
re-run `init --setup-github --force` to retry once gh is set up.

**Hot-path gate is too strict — I want to disable it for one tool call**

First check whether the gate is simply right: `keepsail status` shows the
change, its state and the next step. If the gate says that the governing Change
"cannot be established", the message names the file it could not read: make it
readable again and retry. If the gate is genuinely wrong, use the file-based kill switch: from the repo root, `touch
.harness/gate-disabled` to disable enforcement immediately, and `rm
.harness/gate-disabled` to re-enable. `Bash` is never gated, so this works even
when edits are blocked. Do not hand-edit `.claude/settings.local.json` to
disable it. Note: if you disable the gate while a change is in flight, the bypass
is recorded and surfaced at the merge gate (`attest verify`); if it could not be
recorded, the hook tells you so.

**Verify is failing but I don't see why**

`keepsail --json verify` prints the structured verdict including
per-check details. If the run did not finish, `keepsail --json event log <slug>`
shows why: look for its last `sensor_crashed` or `sensor_timeout_exceeded` event.

**Multiple active changes**

`keepsail change list --active` shows them all. Most slug-default
commands (`status`, `verify`, `done`, `change resume`) pick the FIRST
non-terminal change. Pass an explicit `<slug>` argument to override.

---

Done. You now have a fully wired-up repo. The whole lifecycle from
`change start` to `archived` is event-sourced — every decision is in
that change's own log, `.harness/changes/<slug>/events.jsonl`, and you can
reproduce any state by replaying the log.
