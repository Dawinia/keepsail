# Implementation architecture

How keepsail is put together, and why. The normative product definition — who owes
what, which authority decides, and where the boundaries are — lives in
[`product-architecture.md`](./product-architecture.md) and stays authoritative;
this document is the contributor's map of the implementation, not a restatement of
the product contract. For command-level detail see
[`cli-reference.md`](./cli-reference.md), for the lifecycle states see
[`state-machine.md`](./state-machine.md), and for the reasoning behind individual
subsystems see the design docs under [`plans/`](./plans/).

## 1. What it is, and where it sits

keepsail is a **control layer above the execution harness**: it sits above the
agent and the tooling that runs it, and turns a human's decisions into constraints
the environment enforces, rather than rules an agent is merely asked to follow. In
control-systems terms it is a *cybernetic governor* — its regulated target is
"what the human ratified," and its job is to make drift away from that target
either impossible to do silently or impossible to do without leaving a trail.

It is a **layer on top of**, not a replacement for, the agent and the spec
framework:

- The **agent** (Claude Code) and its **process skills** (e.g. superpowers:
  brainstorming → writing-plans → TDD → code review) provide *feedforward guidance*
  — how to do a piece of work well, in-session. These are advisory and ephemeral.
- The **agent harness** — the runtime around the model: hooks, tool calls, context
  delivery — is where that agent acts. It is the execution layer keepsail steers,
  not a layer keepsail belongs to.
- keepsail adds what the layers below lack: **persistent, mechanical, cross-actor
  binding** — a target state that survives sessions, sensors that hold code to
  ratified decisions, and gates that hold even when an agent skips the soft rails.
  Because it must hold across harnesses (Claude Code, Codex, DeepSeek Harness, or a
  plain CLI session), its binding lands on git and CI rather than on any one hook.

Everything below is in service of three properties: **(1) required steps can't be
skipped silently, (2) work is forced to align with the layer above it, (3) when the
work betrays a human decision it surfaces back to the human and can't be laundered.**

## 2. The data plane: event-sourced

The system of record is an **append-only event log per Change**,
`.harness/changes/<change-id>/events.jsonl` (the former single log
`.harness/events.jsonl` is kept untouched as history). Every meaningful act — a
change declared, a plan approved, an implementation completed, a PR merged — is an
immutable event. Nothing mutates events; new facts are appended.

Current state is **derived, never authoritative**: each Change's `summary.json` is a cache
produced by a **pure fold** over the Change's log (`compute_target_state`), and the list of
finished Changes (`changes/.finished.json`) records a fact that cannot expire, since no event
leaves a terminal state. Neither can make a Change look absent: a summary that is damaged
anywhere (its checksum tells), stale or of another form is re-folded, and a Change missing
from the list is only read once more, and the command that read it adds it. The store
updates both itself with every event it appends (`store.changes`): no caller has to, and
outside the store nothing can. The list also
keeps the past out of the present: a question about the current work (which Change governs,
which ones are unfinished) opens no file of a Change on it, and only commands asked about
past Changes read them all, through `keepsail.store.history` (§10). Any state can be reproduced by replaying the log
(`keepsail state rebuild`), which is also how correctness is checked (`state verify`).
This is the backbone that makes the gates trustworthy — there is no hidden mutable state
for an agent to corrupt; the trail is the truth.

```
acts → append → changes/<id>/events.jsonl ──pure fold──▶ summary.json (cache)
                                   │                          │
                                   ▼                          ▼
                     store.governing: which unfinished Change governs, in what state
                                   │
                                   ▼
                        edit gate, and commands not told their Change
```

## 3. The lifecycle state machine

A **change** (identified by a kebab-case slug, carried in PR metadata / artifact
frontmatter — not the branch name) moves through an ordered set of states:
`INTENT_DECLARED → AWAITING_PLAN_REVIEW → PLAN_APPROVED →
IMPLEMENTATION_IN_PROGRESS → AWAITING_CODE_REVIEW → READY_TO_MERGE → ARCHIVED`,
with rejection/abandon branches. An active policy may instead authorize the
`code_review_not_required` event after completion. Transitions are driven by events; the full
state × event transition table is generated into
[`state-machine.md`](./state-machine.md) (kept in sync by `doc check`).

The lifecycle is **plain-mode complete via the CLI** (`change start`, `plan ready`,
`review import`, `implementation start|record`, `done`, `attest write`, and
`on-merge`). `on-merge` is run by a person, after `git fetch`, in the workspace that holds
the Change log: it archives each `READY_TO_MERGE` Change whose latest completion has its
delivery record on the target branch (the trusted base). No other command looks for a merge.
Review execution is outside the core: an owner-recognized external
process produces a structured conclusion, and keepsail imports the exact
subject, conclusion, and provenance; no retained original is required. There is no active
producer, model profile, round, retry, or TTY reviewer executor. A skipped
review is disclosure only; it is not a plan authority or review approval.

## 4. Gates: where enforcement happens

Two enforcement paths, sorted by how hard they are:

- **Hot-path (local, fast feedback — in-process):** the Claude Code adapter (and
  the experimental Codex adapter) installs a **PreToolUse** hook
  (`keepsail-hook`) that makes the gate decision
  **in-process** (`store.governing` → `gates.pre_tool_use.PreToolUseGate`) before
  every `Edit`/`Write`. No background daemon is required. The query has three answers: a
  Change and its state, "no unfinished Change" (allow), or "cannot be established", with
  what could not be read and the way out. The last one, like any error on the way to a
  decision, blocks. The query takes no lock, writes nothing, opens no file of a Change known
  to be finished, and each answer held at one instant of the query. A workspace without
  `.harness/` and a call shape the hook does not understand are allowed. The **optional observer host** (`keepsail observe start`)
  runs watchdog observers that emit lifecycle events, but the gate does not depend on
  it. A file-based kill switch (`.harness/gate-disabled`) disables enforcement;
  `Bash` is never gated, so the switch is always reachable. A bypass is recorded in the
  Change that governs; when it cannot be recorded, the hook says so to its caller.
- **Cold-path (CI, where branch protection requires it):** the bundled `keepsail.yml`
  workflow runs five jobs — `pr-decorate`, `pr-validate`, `attest-verify`,
  `decision-check` and `doc-check`. The gates that actually guard `main` are the last
  four. They run a pinned keepsail, set in one place in that file. `attest-verify` reads
  the policy and the required checks from the base commit; the workflow file is the PR's
  own (see `docs/limitations.md`). CI does not run the project's checks again:
  `attest-verify` requires their recorded conclusions. No job archives a Change, because
  a CI checkout has no Change log.
  When branch protection makes these required, the hard guarantees live here. The
  hot-path is the cooperative-agent early-warning; CI is the floor.

All GitHub interaction goes through the `gh` CLI — no webhooks, no PATs, no bot
account.

## 5. Adapters

Adapters keep the core framework- and agent-agnostic:

- **Framework adapters** translate a framework's artifacts into lifecycle events.
  `openspec` (emits `intent_declared` from `proposal.md`, `plan_ready` from
  `tasks.md`, contributes a strict-validate verification check); `superpowers`
  (marker-driven, version-agnostic: discovers design/plan artifacts by a `change:`
  frontmatter marker and `stage:`); `plain` (fallback).
- **Agent adapters** wire keepsail into the hook surface of a specific agent
  harness. `claude-code`
  and `codex` write the PreToolUse + SessionStart + Stop hooks and inject an `AGENTS.md`
  section that tells the agent the conventions (lifecycle, review protocol, scope
  discipline); Codex additionally needs a one-time `/hooks` trust step.
- **External review evidence** is intentionally outside the core. The tracked
  `.harness/review-recognition.yaml` records whether the owner has recognized one
  concrete process, its version, accepted kinds, issuers, and evidence forms. It
  is disabled by default. `.harness/review-governance.yaml` and the gitignored
  `.harness/review-profiles.local.yaml` are historical files whose content no command
  uses; `init` leaves existing ones untouched. Once an owner enables a concrete
  recognition policy, `review import` validates the
  immutable plan/code subject, explicit approve/reject conclusion, and
  provenance. Keeping local locations out of the evidence is guidance; keepsail
  does not check it. Failed, empty, stale, or unrecognized output cannot become
  authority.

## 6. Verification

Required checks are configured in `.harness/verification.yaml` in three layers:
**baseline** checks (lifecycle ordering, scope-vs-plan), **adapter-provided** checks
(e.g. OpenSpec strict validate), and **user** checks. Each check declares the source
of its conclusion. A **local** check (a command) is run by `verify` through the
**verification runner**; its conclusion is bound to the checked commit's product tree
and the check's definition digest, and an existing passing conclusion for the same
tree and definition is reused instead of run again. A **ci** check names a workflow
file and exact check-run names; `checks import` reads the host's check runs for the
candidate commit and records their conclusions in the same `check-conclusions/v1`
shape. As retained evidence it keeps only the runs and values verification reads: the
repository's own committed content (job names and workflow path of the definition, the
checked commit) and identifiers GitHub assigned (run and check suite ids, status,
conclusion, run page URL); author, committer and actor data and everything else the
host attaches are left out. `done` only freezes the
candidate (keepsail's own baseline checks, then `implementation_complete`); it
advances to `AWAITING_CODE_REVIEW` when the active policy requires review, otherwise
it records the policy-bound no-review decision and reaches `READY_TO_MERGE`. The
merge gate re-verifies the conclusions offline (source and definition against the
trusted base, every check passed, product tree equal to the merged head, evidence
digests and the facts parsed from them).

## 7. Decision conformance — the core "decisions bind code" subsystem

This is keepsail's distinctive niche: holding code to the decisions a human
ratified. It is built as a stack of increasingly strong rungs, all surfaced through
one command, `knowledge check` (run locally as a sensor + in CI as the gate):

- **Knowledge records + anchors** — records in `docs/knowledge/<id>.md` (the
  directory is configurable; states: proposed / ratified / superseded / retired);
  `@knowledge:<id>` code anchors root in a ratified record. `knowledge check` enforces **referential
  integrity** (anchor → no ratified record = block; ratified record → no anchor =
  warn).
- **Text-lock** (the *decision* end) — `ratify` freezes a SHA-256 of a
  minimally-normalized body; a later body change without re-ratify is an integrity
  violation (highest-priority block). A new recognition is the only unlock, and it lands in
  the git diff. Closes the "AI softens the ratified claim to excuse its code" hole.
- **Executable checks** (the *code* end) — a decision may carry an inline runnable
  check + a counterexample (both in the body, so the text-lock hash covers them for
  free). At `ratify` a **two-sided bite-test** proves the check is real: it must pass
  on the current tree (run unfiltered, which also self-detects an over-wide check
  that would scan its own counterexample) and fail with the counterexample
  materialized in a throwaway sandbox. `knowledge check` then runs each check; a
  violation blocks. `--changed` narrows to checks whose anchored files moved (local
  speed; non-git falls back to full — never under-runs).

**The conceptual model** (umbrella design, `plans/2026-06-05-...`): documentation /
knowledge work splits into two arms — a **conformance** arm (feedback / sensors:
freeze a decision, detect drift, with a strength ladder *executable check > derivable
regen-diff > prose rationale*) and a **sedimentation** arm (feedforward: capturing
decaying knowledge). keepsail builds the conformance arm; the sedimentation arm
is a future subsystem, not yet implemented. The **checkability tiers** flow from
this: tier-1 (runnable check → hard anchor, can block); tier-2 (acceptance criterion,
re-reviewed by each Change that modifies its anchored code — a `knowledge reconcile`
statement in that Change's trace, required by the merge gate); tier-3 (no executable predicate). These tiers describe
checkability. They do not lower an applicable constraint's authority: an unchecked
constraint remains binding and its semantic assessment belongs to the recognized
process. `knowledge check` prints the historical `hard:context` checkability ratio.

### Explicit knowledge delivery

The [knowledge CLI contract](knowledge.md) delivers the same records to work:
a ratified record that is global or matches a Change's paths is supplied with its
text and recognition, and each Change keeps its own trace (deliveries, statements,
challenges, observations, exemptions) in the local event log. Recognition is only by
issuers the trusted policy names (`core/knowledge_records.py`); changing an effective
constraint needs a person's authorization. A recognized change in the trusted base
makes an in-flight Change's delivery stale, and it re-delivers and complies. Delivery is
due before `plan_ready` (under the plan's scope estimate), the recognized review packet
carries `knowledge export` for the exact subject, and session start shows the rule of
each applicable record within the size a hook delivers (`cli/resume_renderer.py`).

The shared predicate is in `core/knowledge.py` (a view derived from records, Change state
and that Change's events); CLI, strict event emission and attestation use it. The merge
gate reads records at the base and head commits only and replays only the Change's own
knowledge events; no historical attestation or checkpoint is read. The initial surface
is one repository and the CLI. This does not implement full semantic recall, cross-repo
knowledge authority, or interception of every agent tool.

The craft of *writing* a check that bites without false positives (brittle
one-token signatures, scoping the grep to source paths, when to leave a decision
context-only) is taught in the **"Arming a decision"** recipe in the rendered
`AGENTS.md` keepsail section — not duplicated here.

## 8. Derivable-doc drift

Docs that have a generator (the CLI reference, the state-machine table) are the
conformance arm's **regen-diff rung**: `doc check` regenerates and diffs them,
blocking on drift (`--fix` rewrites). Registered in `.harness/derived-docs.yaml`.
Prose docs listed there under `command_docs` (the walkthroughs and shipped skills) get one
mechanical check: every `keepsail <command> [<subcommand>]` they show as code must name a
real command, so a removed command cannot stay taught.
Prose docs (this file, the README) have no ground truth and are deliberately **out of
scope** — they are maintained by discipline, not gated. (That gap is the
sedimentation arm's territory.)

## 9. Attestation

`attest write` writes one delivery record, `attestation/v4`, as a single canonical JSON
line at `.harness/attestations/v4/<slug>.jsonl` (`core/attestation_v4.py`). It binds the
trusted base, the base's recognition policy identity (none, `review-recognition/v1` or
`review-recognition/v2`) and recognition bases, the owner's policy acceptance when the
Change alters obligations, the check conclusions for the delivered product content, and a
derived lifecycle snapshot (`lifecycle-snapshot/v4`, with a `knowledge-trace/v1`
reference and the Change's own knowledge events) that the verifier replays. The replay
judges each step by the rules the strict writer applies to a new event
(`validate_authority_context` in `core/emit_validation.py`): an assessment belongs to the
current approval and names its commitments, an approval names the latest conclusion on the
plan, and a code review follows the completion it concludes on. Whether the trusted base's
policy recognizes the conclusions in effect is checked separately. The CI
`attest-verify` job blocks a merge unless every changed file is covered by such a record:
an applicable plan approval, the recomputed Git code subject, implementation coverage, and
passing required checks for exactly the merged product content. Code review or a no-review
decision is required according to the trusted base's delivery policy. A diff that adds or
modifies a file in an older format (`<slug>.jsonl`, `v2/`, `v3/`) is blocked; committed
older files that the diff does not touch are ignored. A record is bound to its trusted
base, so a moved target needs `attest write` again. `review import` evidence must be recognized by the owner policy;
no retained original is required. An empty result, failure to produce evidence, or old
skip record is never treated as approval. This is a trail and floor, not
cryptographic proof of the external process; see §11.

### Delivery policy and risk-boundary changes

The effective recognition policy and required checks are read directly from the
trusted base commit (`core/policy_snapshot.py`, `core/effective_policy.py`): one
`ls-tree` plus one batched blob read, constant per command and independent of how
many policy changes the history holds. There is no activation-chain replay and no
signature verification; where the base came from is the host's branch protection
and CI concern.

A delivery whose committed `HEAD` changes an enabled policy or the required-check
contract is a risk-boundary change (`core/risk_boundary.py`). Both sides are
normalized into one effective-obligation shape for v1 and v2
(`core/policy_obligations.py`; v1's implied `full` review and `keepsail-baseline/v1`
are made explicit) and compared with a generic field-by-field diff, so the record
is complete by construction; semantic labels are only a reading aid. The frozen
plan must carry a `RISK-BOUNDARY` commitment, and `keepsail policy accept` appends
one `policy_change_accepted` event (`policy-acceptance/v1`, a non-transition event)
bound to the effective plan approval. `done` and the merge gate recompute the
change and require the latest acceptance to match exactly; the v3 `authorization`
carries the payload plus the event's id, actor and timestamp. The Change making the
change still delivers under the base's obligations. First enablement is adoption
(`init` / `policy enable`, `core/policy_adoption.py`), not a Change.

Within one CLI operation `core/git_facts.py` reuses immutable, object-id keyed Git
facts and one persistent `git cat-file --batch`; refs are never cached. Ledger
bytes are expanded once per snapshot on the measured hot paths (`change resume`,
strict-write preconditions) and the expanded lines are passed downstream
explicitly; no module keeps ledger state.

## 10. Design principles (recurring across the code)

- **Event-sourcing**: append-only log is truth; state is a pure-fold cache.
- **Core is the base layer**: `core/` depends on no upper layer (`cli`, `gates`,
  `sensors`, `engineering`) and does not import `keepsail.store`; its modules form no
  import cycle, and the hooks (`daemon/`) do not load `cli`. The import contracts in
  `.importlinter` check this for static imports, and pytest runs them.
- **State is derived from values**: `core/reducer.py`, `core/transitions.py` and
  `core/state.py` use only what they are given; they read no file and start no process.
  Other core modules do: some read Git, some read or write workspace files, some run
  check commands.
- **One owner per runtime store**: every piece of runtime data keepsail writes under
  `.harness/` (Change logs, their summaries and the list of finished Changes, context session
  records, operation logs, gate-block records, verification archives, the observer
  host's pid file and log) has exactly one owner module in `keepsail.store`. That
  module alone decides the location, takes the locks and keeps reads consistent;
  other code calls it by identity (a Change id, a session) and gets **values**
  (immutable snapshots such as `ChangeLog`), never a runtime file path. Core
  derivations take those values, not log paths, so all facts of one command come
  from one read. Path text kept for display or as recorded evidence (e.g.
  `summary_path`) is never used to open a file. Owner input under `.harness/` is
  located only by `keepsail.core.paths`. Enforced by the `core-without-store` and
  `store-private` import contracts and the static scan in
  `tests/unit/store/test_runtime_store_guard.py` (a coarse denylist of literal forms;
  every other form — strings computed at run time, values bound or passed before a
  path is built — is left to review). The agent hosts' own configuration
  (`.claude/`, `.codex/`) is the one exception: `keepsail.adapters.agent` owns it.
  A command about one Change reads only that Change's log. Finding out which Change
  governs, when none is named, is a question about the workspace, like a listing: it looks
  at every unfinished Change, and lists the names of all (accepted by the owner on
  2026-12-15; the cost grows with the number of Changes, without opening finished ones).
- **The past is asked for by name**: `keepsail.store.changes` answers about one Change or
  about the current work. What reads or rebuilds every Change ever made is in
  `keepsail.store.history`, and the `history-by-name` import contract lists the command
  files that may import it. The contract works per file and on static imports.
- **Fail-closed**: ambiguity blocks. A check that times out, can't run, or emits
  garbage counts as a failure, not a pass.
- **Layered hardness**: soft local sensors for the cooperative agent, hard
  CI gates, required by branch protection, for the guarantee.
- **Everything through `gh`**: no privileged automation surface.

### Module map

| Area | Where |
|---|---|
| Core (records, fold, checks) | `src/keepsail/core/` (`decisions.py`, `decision_check.py`, `check_runner.py`, `doc_check.py`, `anchor_scanner.py`, `frontmatter.py`, `source_scope.py`) |
| CLI verbs | `src/keepsail/cli/` |
| Lifecycle state / events | `src/keepsail/core/` (state fold over values) + `.harness/changes/<id>/events.jsonl` |
| Runtime stores (one owner module each) | `src/keepsail/store/` (`changes.py`, `governing.py` (its lock-free, read-only query for the hooks), `context.py`, `gate_blocks.py`, `operation_log.py`, `verification_results.py`, `daemon_files.py`; `_`-prefixed modules are private) |
| Observer host (optional framework-event watcher) | `src/keepsail/daemon/` |
| Adapters | `src/keepsail/adapters/` |
| Sensors / verification | `src/keepsail/sensors/` |
| Attestation / gh | `src/keepsail/engineering/` |
| Generators for derivable docs | `scripts/gen_*.py` |

## 11. Honest limits

keepsail deliberately does not claim more than it can guarantee
(`plans/2026-06-12-...` §6, and the bedrock note in the design docs):

- **Solo-owner ceiling.** Anyone who controls the repo controls its CI and can
  self-sign reviews. In-repo gates are therefore *forgeable by the owner* — they
  raise the cost of, and leave a trail for, silent drift; they are not a proof
  against a determined owner. The hard guarantees are strongest **across actors**
  (a second contributor is bound by gates they didn't author).
- **External-evidence ceiling.** Imported evidence proves only the exact subject,
  conclusion, and provenance accepted by the owner-recognized process. It cannot prove an undeclared context was never read or cryptographically
  attest the physical producer. Explicit contradictions fail; absent evidence is
  not approval.
- **AI-written checks can be shallow.** An executable check + counterexample is
  written by the agent; "show it biting" raises the bar but a determined agent can
  craft a weak check. Real teeth, bounded to *what the check actually tests*.
- **The semantic core is human-judged.** Whether a check is *faithful to the
  decision* is a one-time human judgement at ratify time — pushed forward and frozen,
  not eliminated. Pure intent ("why X", "be elegant") has no mechanical ground truth;
  the honest program is to squeeze every checkable part into a mechanical fact and
  fence the irreducible remainder with counterexamples, trails, and forced human
  re-look.
