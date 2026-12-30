# Limitations & FAQ

Trust is built on honesty about scope. The following are not in v0.1 — most are
deliberately deferred to a later version; one is blocked by an upstream bug
(flagged explicitly).

## What v0.1 does NOT ship yet

**Explicit knowledge slice:** The [knowledge CLI](knowledge.md) handles finite
global/explicit selectors, immutable supplied versions, recognized corrections and
recorded in-flight impacts in one repository. It does not discover all relevant
knowledge or synchronize a product authority across repositories. Native editor
hooks do not infer knowledge dependencies for every tool or shell command.
Prepared output, observed acquisition, agent statements and actual check outcomes
are distinct. Imported issuer labels do not cryptographically authenticate a
producer. A trusted-base owner activation and upgraded validators are required;
installing this code does not activate a knowledge policy. Old binary behavior is
not retroactively changed by a minimum-reader declaration.

Adjustment may enter verification/code review while its recognized disposition is
executing; final knowledge check and attestation require verified execution.
Reapproval dispositions additionally require a new effective plan approval.
Historical Changes without a knowledge protocol are reported as `not_recorded`,
not retrospectively compliant. Retained snapshots prove the recorded cut, not
unobserved changes in another workspace or service.

**Required-check conclusions:** The verifier requires a recorded conclusion
(`check-conclusions/v1`) for every required check of the trusted base, bound to
the merged product content (the tree without attestation paths) and to the
check's definition. Historical attestations already in the trusted base remain
readable; a re-exported lifecycle without conclusions is rejected. Local
conclusions (`keepsail verify`) observe the worktree before and after the run:
a change made and reverted during the run is not observable. CI conclusions
(`keepsail checks import`) are read from GitHub only; other hosts use local
checks. The verifier does not prove that CI executed honestly or that an API
response or local run was not forged; the candidate's scripts, tests and
configuration that a check runs are delivered content, covered by code review
only where the policy requires one. A GitHub `pull_request` run checks the
head merged into the base while its conclusion is recorded on the head commit;
conclusions follow that host semantics. Whether branch protection requires
those jobs is the host's responsibility. A candidate cannot upgrade an old
trusted verifier, as long as the workflow that installs the verifier is not the
candidate's own; the bundled one is (next paragraph).

**The bundled CI workflow:** GitHub runs a `pull_request` workflow as the PR has
it. A PR that edits `.github/workflows/keepsail.yml` can therefore change which
keepsail is installed (`KEEPSAIL_PACKAGE`) or what a job runs. Keepsail does not
prevent this: have a person review every PR that changes files under `.github/`,
for example with a `CODEOWNERS` entry and required code-owner review.

**What the edit gate's answer covers:** The gate asks which unfinished Change
governs, from the Changes' own logs. Its answer stays right after an interruption
at any single point, with keepsail processes running at the same time, and with
caches that are missing, truncated, damaged, behind their log or of another
format (a summary carries a checksum of its content). Outside that guarantee:
- A hook that did not run, or was terminated before it answered. It can neither
  block nor tell you that a bypass was not recorded.
- A cache that is well-formed but untrue, such as a summary edited by hand to
  another state with the right log size. keepsail does not detect forgery here.
- Logs changed by programs other than keepsail.
- A file system that leaves out long-existing entries when a directory is listed.

The gate lists the directory names of all Changes, so its cost grows with their
number, but it opens no file of a Change already listed as finished. A finished
Change missing from the list is read like any other; the gate itself writes
nothing, and the next command that asks adds it to the list (not while
`KEEPSAIL_CHANGE_ID` names an unfinished Change: then only that one is looked at).

**When the caches cannot be updated:** a command that has written its event succeeds and
says nothing about the caches, for example when `.harness/.state.lock` cannot be opened.
Until they can be updated, the gate and the commands read the Change's log again each
time: slower, with the same answer.

**Replacing a Change by hand:** keepsail has no command that removes a Change. If its
directory is deleted by hand and a Change of the same name started while another
command is writing the caches, they can keep what the old one said: a summary, when
the new log is exactly as long as the old one, or an entry in the list of finished
Changes. The gate and the commands below then answer from that until the caches are
refreshed. `keepsail state rebuild` writes them all again from the logs.

**What commands about the current work do not see:** `on-merge` without `--change`
or `--commit`, `status` without a Change, and `change list` with `--active` or an
unfinished `--state` skip every Change on the list of finished ones, like the gate:
- They do not notice that the log of a finished Change broke later, and leave it on
  the list, so the gate skips it too. `keepsail state verify` checks the logs that are
  there; it cannot tell that a whole log was deleted.
- A list that is well-formed but wrongly names an unfinished Change as finished
  hides that Change from them. keepsail lists a Change only after reading that it
  is finished; `keepsail state rebuild` writes the list again from the logs.
- A Change that is not on the list and cannot be read is reported, never skipped.

**What `on-merge` finds:** Without `--commit` it archives a Change when the target
branch, as last fetched, holds a delivery record of the Change's latest completion.
The target branch is the one keepsail delivers against: the default branch of `origin`,
else `origin/main`, else the local `main`.
- It handles only the Changes whose logs are in this workspace. A CI checkout has none,
  so CI cannot archive a Change, and `on-merge --commit` is refused there.
- A Change merged without a delivery record, or only into another branch, is reported as
  not merged there. Archive it with `keepsail on-merge --commit <sha> --change <slug>`.
  A Change that was completed again after its merge is also reported as not merged.
- A Change delivered to the target branch is archived whether or not it has reached
  other branches, such as a release branch.
- If only the delivery record reaches the target branch without the code, which the merge
  gate prevents when it is in use, the Change is archived all the same. Archiving is
  final: the log and the code are kept, but continuing the work needs a new Change.
- In a shallow clone it cannot name the commit of a merged Change and asks for
  `git fetch --unshallow`.

**Where the edit gate draws its boundary** (see
[What the gate governs](concepts.md#what-the-gate-governs)):
- Another repository counts as governed only when a `.harness/` is found walking up from
  the edited file. One whose `.harness/` lies in a directory beside it, or whose
  checked-out commit has none, is treated as outside and its files are allowed. Other
  work trees of the current repository are recognized without it.
- Links are judged by what they resolve to. A protected file such as
  `.harness/gate-disabled`, or a directory holding one, that was made a link beforehand is
  allowed when it leads outside, or into an area that is writable anyway.
- A Git directory that lies in none of its repository's work trees (a bare repository, a
  submodule, `--separate-git-dir`) is judged by where it lies, like any other file: it is
  allowed unless a governed work tree is found around it.
- When the workspace is a subdirectory of its Git work tree, files of that work tree
  outside the workspace are always blocked with a session context (`--context`), and
  follow the state table without one.
- User-level agent configuration usually lies outside, so the gate does not judge it.
- Hard links are not recognized.

**Derived Change summaries:** Commands about past Changes (`status --all`,
`report`, and `change list` when it shows finished ones) read each Change's derived
`.harness/changes/<id>/summary.json`, so they take longer the more Changes there
are; a deleted or stale derived summary is rebuilt from its log once.

**Framework adapters (v0.2+):**
- Spec Kit framework adapter
- BMAD framework adapter

**Agent adapters (v0.2+):**
- Cursor / Aider agent adapters — platform hook capabilities vary. Claude Code is
  the reference v0.1 adapter; Codex ships as an experimental second adapter (see
  [Codex adapter](adapters/codex.md)).

**Custom plugins (v0.2+):**
- Custom sensors / gates / framework adapters loaded from `.harness/*.yaml`
  (`path` + `class`). v0.1 is builtin-only: loading contributor Python in-process
  needs a trust/sandbox model, which lands with the plugins themselves in v0.2. A
  non-builtin entry is rejected — it is not executed.

**Process / orchestration:**
- Reviewer execution and supervision. The owner-recognized external process runs
  reviews; the imported evidence need not carry its original output. keepsail
  validates subject, explicit decision and recognition/provenance; it does not
  invoke reviewers,
  select models, organize rounds or authorize retries. This boundary is intentional.
- Host-native subagents are an external workflow choice, not a universal core
  primitive. The CLI consumes recognized evidence regardless of how that process
  is organized. It does not prove substantive review quality or cryptographic
  identity in the owner-controlled local trust environment.
- Daemon-autonomous event-driven dispatch — v0.1 uses one-shot CLI commands; for
  example, a merge is not noticed until a person runs `keepsail on-merge`.

**Plan-authoring gate carve-out (reject-loop revision):**
- Recording a change's plan artifacts (so PLAN_REJECTED allows editing them) happens
  only for the **manual `keepsail plan ready`** verb; framework-adapter
  auto-recording is deferred (openspec identifies changes by directory, not a
  `change:` marker, and needs its own sound design).
- A plan document is only recorded if it is a **marked `.md`** (frontmatter
  `change: <slug>`) in the declared scope. Unmarked plans record nothing.
- **Codex** provides no per-file hook input (`file_path` is absent), so the path-based
  carve-out cannot fire for Codex — Codex-driven plan revision uses the
  draft-before-`change start` path. This is fail-safe (Codex is more restricted).
- **Hardlink residual:** a hardlink from a marked `.md` name to a source file shares an
  inode that path resolution cannot detect. This requires the shell to create (the same
  unhooked primitive already conceded), most edit tools break it via write-temp-rename,
  and the content still requires plan approval, applicable code review, required
  checks and attestation — it is not a new capability beyond the conceded shell
  primitive.

**Plan-path authoring allowance (`INTENT_DECLARED`):**
- Coverage is **path-shaped**. A pattern in `.harness/plan-paths.yaml` must contain
  `{slug}`, so the allowance is always bound to the active change. That guard rail is
  what keeps `AGENTS.md`, `README.md` and `docs/knowledge/**` out of it — and it is
  also the source of the gap below.
- **Superpowers artifacts are not fully covered.** That framework identifies its
  artifacts by a `change:` frontmatter *marker*, and its filenames are free-form. A
  repo whose superpowers plan filenames do not contain the slug matches no
  `{slug}`-bearing pattern, so authoring them in `INTENT_DECLARED` stays blocked and
  falls back to drafting before `change start`. Allowing on the marker instead was
  deliberately rejected: the agent can add a marker to any `.md`, which would make the
  governed party the author of its own permission. This is an accepted structural
  trade-off, not an oversight. The shipped skeleton covers superpowers' candidate
  directories for the common case where the filename *does* carry the slug.
- **OpenSpec is covered by default** (`openspec/changes/{slug}/*.md`, shipped enabled),
  because that layout puts the slug in the path by construction.
- **An OpenSpec-driven change still cannot revise a *rejected* plan in-gate.** The
  plan-path allowance is `INTENT_DECLARED`-only; `PLAN_REJECTED` is served by the older
  `plan_artifacts` carve-out instead, and `plan_artifacts` is recorded from the manual
  `plan ready --scope` submission. The OpenSpec adapter emits `plan_ready` with an empty
  payload and no `scope` key (it deliberately refuses to mine a file list out of a task
  checklist), so `plan_artifacts` is always empty for those changes and the carve-out
  never fires. Their reject loop therefore still needs the
  draft-before-`change start` path. The sound repair — apply plan-path patterns in
  `PLAN_REJECTED` *only when `plan_artifacts` is empty*, keeping the two mechanisms
  non-overlapping — is a design change with its own review surface and is not made here.
- The same **Codex** and **hardlink** residuals listed above apply here unchanged: Codex
  supplies no `file_path`, so no path-based allowance can fire for it, and path
  resolution cannot see through a hardlink.

**Policy provenance and risk-boundary records:**
- keepsail reads the effective recognition policy and required checks directly
  from the trusted base commit; it does not replay how that policy got there.
  Whether history entered the target branch through the gate is the host's
  branch protection and CI responsibility, a separate evidence layer.
- Trust starts from the first enabled policy the owner writes at adoption
  (`init` or `policy enable`), committed to the target branch before branch
  protection and CI are enabled. That adoption step does not pass through
  keepsail's gate.
- A `policy accept` record (and the v3 `authorization` that carries it) is
  visible owner evidence in the ledger, the attestation and the PR, not a
  cryptographic identity. In a single-person setup the agent shares the
  owner's Git identity, so keepsail cannot tell from the record whether the
  owner or the agent ran the command; it only ensures the change is never
  silent. Distinguishing the two is #158.
- Upgrading from signed transitions must be reader-first: while the merge
  gate still runs the old verifier, a risk-boundary change is refused for
  a missing signed authorization; merge the keepsail upgrade (an ordinary
  Change) first. A trusted policy listing `signed-plan-decision` must be
  migrated with the previous version; it is refused, not reinterpreted. This
  applies to v1 policies too (v1 never verified that form), and no policy can
  newly introduce it.

**Git facts reused within one operation:** within one CLI operation keepsail
reuses immutable, object-id keyed Git facts (tree listings, blob bytes, resolved
full object ids, ancestry and merge bases, the diff between two commits). Nothing
is cached in a repository that has replace refs, grafts or a shallow boundary when
the operation starts, or whose layout keepsail does not recognize without running
Git. The guarantee assumes no `fetch --unshallow`, `replace` or graft rewrites the
repository *during* that one operation. `HEAD` and branch refs are re-read on
every use. The reuse is bounded in memory (4096 entries, 32 MiB): a single Git
fact larger than the bound is not kept, and the least recently used facts are
evicted when the bound is reached, so one command may read such a fact from Git
more than once.

**One trusted base per command:** a command (or hook invocation) resolves the
trusted base once and evaluates everything against that one commit. A base that
moves while the command runs is seen by the next command. The re-checks right
before a write (review import, a verification conclusion, a no-review decision,
an imported check conclusion) read the base refs again and refuse when the base
moved mid-command.

**Gates not yet wired:**
- Cold-path pre-commit / pre-push gates — need git-hook install infrastructure.
- `gate check pr-open` / `gate check pr-merge` — the underlying machinery ships
  via `pr validate`, but the `gate check` wiring is deferred.

**Blocked by upstream:**
- JSON `permissionDecision: deny` for Edit / Write — keepsail currently uses
  exit-2 block instead, because of an upstream Claude Code fail-open bug on
  Edit/deny.

**Platform / integration:**
- MCP integration — v0.2+.
- Windows support — v0.2+; the optional observer host currently uses POSIX
  `os.fork` and `fcntl.flock`.

## FAQ

**Does keepsail run the review or write the verdict?**
No. The recognized external process writes the conclusion. The core checks and
imports its retained evidence against the exact plan/code subject. See
[Concepts](concepts.md).

**Does the report measure all review costs or verification value?**
No. It counts imported conclusions; external evidence alone does not establish
invocation counts. Usage and money are recorded subtotals with coverage, and missing
values remain unknown. None of it measures total verification/CI value. See
[Report semantics](reporting.md).

**Does it spawn or manage my coding agent?**
No. Your agent calls keepsail; keepsail gates the agent. See
[Concepts](concepts.md).

**How does a plain-mode change advance past INTENT_DECLARED?**
Plain mode advances with the manual verb `keepsail plan ready`
(INTENT_DECLARED → AWAITING_PLAN_REVIEW); framework adapters emit `plan_ready`
automatically from their artifacts (OpenSpec from `tasks.md`).

**Does the drift gate check my prose docs?**
No. `keepsail doc check` only regenerates docs that have a generator (the CLI
reference, the state-machine diagram). Prose has no ground truth to diff against
and is out of scope by design.

**What does session-bound context establish?**
The [opt-in integration](knowledge-context.md) supplies recorded current approval,
conventions and finite knowledge constraints, and observes complete CLI tool
returns in the selected entry. It separately checks current supply, this epoch's
returns, local dependencies and lifecycle authority. It cannot prove understanding,
semantic compliance or complete recall. Shell/MCP/external writes remain outside
its live editor boundary. Actual host callbacks, two real sessions and recognized
knowledge evolution require their own acceptance evidence; process fixtures do
not prove those facts. Missing symlink privileges can leave platform tests skipped.

New v2 exports retain accepted facts with explicit source digests and local Git
baseline references; they do not publish the original callback bytes or prove
cryptographic identity. Compact observation relies on strict validation at the
local observer boundary. Legacy originals retain their former meaning. Loss of
unfinished v2 retry material can require reacquisition; successful persistence
allows readiness without those temporary callbacks. See
[knowledge formats](knowledge.md#inputs-coverage-and-derived-exports).

# Retained review history and CI

Strict local writes check the local event history for a prior rejection of the
same code subject. Offline CI can verify only the evidence retained in the
candidate's attestation. The local event log is not committed, so a candidate
can omit branch-local failures, skips, or imported reviews without CI detecting
that omission. CI's replay result does not establish that history is complete.
