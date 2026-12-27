# Concepts

## The lifecycle state machine

A *change* moves through a sequence of states. Each transition is caused by a
recorded event; the gate reads the current state to decide what is allowed. The
happy path:

```
INTENT_DECLARED
  → AWAITING_PLAN_REVIEW      (plan_ready, from the framework adapter or `plan ready`)
  → PLAN_APPROVED             (plan_approved, from a reviewer verdict)
  → IMPLEMENTATION_IN_PROGRESS (implementation_started)
  → AWAITING_CODE_REVIEW      (implementation_complete, emitted by `done`)
  → READY_TO_MERGE            (code_review_passed, when review is required)
  → ARCHIVED                  (merged, recorded by `on-merge` after the PR is merged)
```

When the active policy determines code review is not required, `done` records
`implementation_complete` and `code_review_not_required` together and reaches
READY_TO_MERGE without a reviewer verdict. The decision is bound to the trusted
policy and the actual implementation.

keepsail does not notice a merge by itself, and CI cannot record it, because a CI
checkout has no Change log. After the merge a person runs `git fetch` and
`keepsail on-merge` in the workspace that holds the log (see
[Merge](getting-started.md#8-merge)).

Reviews can send a change back: a rejected plan goes to PLAN_REJECTED (re-emit
`plan_ready` to retry) and a failed code review goes to CODE_REVIEW_REJECTED; a
change can also be ABANDONED. The state machine is fixed, not configurable — see
the generated [state-machine diagram](state-machine.md) for the authoritative
transition matrix.

In PLAN_REJECTED the gate blocks source edits as usual, but **revising the change's
own plan document is authorized**: if `plan ready` recorded the plan doc as a plan
artifact (a marked `.md` in the declared scope), editing that file through the normal
`Edit`/`Write` tools is allowed — the reject-loop revise path needs no shell bypass.
Source files stay blocked; only the recorded marked-`.md` plan doc is editable there.

## Recording what not to do

Some of what you learn while building is negative: don't do this, here be dragons,
doing X also requires Y. keepsail has no separate place for that. A `proposed`
knowledge record (`keepsail knowledge new`) *is* the place.

A proposed record is the state for "we got burned, we haven't settled the rule yet".
Filing one costs nothing — `knowledge check` excludes anything not yet ratified from every
verdict, so it cannot block a teammate — and it stays out of the tier tally. Its
advantage over a notes file is the **exit**: the owner ratifies it (`knowledge recognize
--decision ratify`) once the rule can be stated (arm it with a check if the violation has a
mechanical signature), or retires it once it stops being true. A note has no exit, which is why notes files fill up with entries nobody can
tell are still valid.

One exception, worth knowing before you act on the above: **filing is free, anchoring is
not.** Attaching a `@knowledge:` sentinel to a record that is not yet ratified makes it a
dangling-up reference, which is a hard CI failure. Anchoring a record at the site it
describes is otherwise good practice — just wait until the record is ratified.

Two shapes turn up, and only one of them lasts. A **defect** record says "the current
code has this hole"; it names the fix and dies when the fix ships — as a proposed
decision it exits cleanly, whereas as a note it would sit there advising you about a
hole that no longer exists. A **precondition** record says "doing X requires also
doing Y and Z"; no fix retires it, because it constrains code not yet written. The
second kind is what is worth ratifying.

This is not a preference. Standalone lessons-learned repositories have a documented
failure record — NASA's LLIS, audited in OIG report IG-12-012, went years with only
one contributing center and could not be searched usefully by its own knowledge
architect. The forms that survive in the field all impose an entry condition:
an executable detector (Clippy's lints), a subject stable enough not to move
(PostgreSQL's "Don't Do This"), or a named replacement (the AntiPatterns catalogue).
A knowledge record can carry all three, and adds two those forms lack: a lifecycle
that retires it, and anchors that make a Change re-review it (`knowledge reconcile`)
when that Change modifies the code it describes.

## keepsail does not review your code for you

The core checks recognized external evidence before implementation and merge.
The owner enables `.harness/review-recognition.yaml` for a process, issuer,
version and evidence form. The external process supplies an explicit approve or
reject conclusion and provenance for the exact frozen subject (the reviewer's
original output need not be retained; by guidance, not enforcement, evidence
should not copy local locations);
`review import` validates and records that conclusion. Execution, retry policy and
substantive judgment belong to the external process. Failure, empty output and
skip are not approval. The core does not mechanically prove reviewer quality or
identity beyond the owner-controlled recognition/evidence contract.

Plan approval covers commitments and explicit restrictions. Within those bounds,
new fixtures, file additions and implementation-method changes use
`implementation record --assessment` to retain reasoning and actual coverage.
Changing commitments or relaxing restrictions requires `plan redeclare --plan`
and approval of the new candidate. A changed Git HEAD alone does not revoke plan
approval; applicable code review and verification still need an accurate current subject.
Use `implementation reopen` for code fixes after freezing completion, then refresh
verification and any required code evidence. Finish or explicitly withdraw a pending revision
before delivery under the previously approved commitments.

After `CODE_REVIEW_REJECTED`, edits are allowed but the rejected code subject stays
frozen. `verify` records a result for the current commit; it does not re-submit the
implementation or replace that frozen subject. For corrected code, run
`implementation reopen <change> --reason "<why>"`, update the implementation
assessment/coverage, commit, and run `done <change>`. This preserves plan approval
and rejection history, clears the previous code/verification projection, and then
freezes the freshly verified subject. If the active policy requires code review,
import recognized external evidence for that exact subject to reach `READY_TO_MERGE`;
otherwise `done` records the policy-bound no-review decision. An approval
for an older subject cannot approve the new commit. A rejected plan still requires
plan revision and recognized plan approval; code recovery cannot bypass it.

`status` shows authority and current evidence. Events of the retired review rounds
stay in the Change's log, where `event log` lists them; `status` and `report` have no
display for them.
Removed execution commands are described as retired in the CLI reference and
cannot advance a new Change. See [Getting started](getting-started.md) for the
current workflow and [Report semantics](reporting.md) for observation boundaries.

## keepsail does not spawn your agent

Your agent or terminal calls keepsail through hooks and CLI. Keepsail gates
implementation and validates retained evidence. The external review workflow owns
invocation, retries, source retention and reviewer instructions; the core has no
model selection, automatic rounds, retry budget or human nonce executor.

## What the gate governs

> Product is implemented only under an approved plan that covers it. The gate stops an
> edit that would break this; it does not govern the change's own thinking artifacts,
> nor files that are no product of a governed repository.

It is a brake on ordinary edits, not a security boundary: the shell is not gated, and
the merge gate and CI are the floor.

Where the edited file really is, with `..` and links resolved, decides first:

| Location | Answer |
|---|---|
| This repository: the workspace directory, or the Git work tree it belongs to | The state table below |
| Another Git work tree with a `.harness/` at or above the file, or another work tree of this repository (with or without one) | Blocked in every state: the approval here does not cover it. Edit it from a session there |
| The path cannot be resolved, or where it belongs cannot be told | Blocked in every state |
| Anywhere else | Allowed in every state, with the reason stated |

While no unfinished Change governs the work, everything is allowed, as before.

Inside the repository, the same purpose explains every narrowing in the state table:

- **Source stays blocked** until a plan is approved — that is the whole point.
- **The change's plan document is writable in `INTENT_DECLARED`**, at any path
  matching `.harness/plan-paths.yaml` (default `docs/plans/*<slug>*.md`). Every
  pattern must contain `{slug}`, so the allowance is bound to the active change and
  can never name `AGENTS.md` or a ratified knowledge record. That file is *tracked*,
  so widening the allowance is itself a gated edit.
- **The change's scratch area `.harness/scratch/<slug>/` is writable in every
  state**, including terminal ones. It is gitignored, never enters a review bundle,
  and never reaches a merge gate — blocking it would prevent nothing and would only
  push an agent toward the shell to get around the gate.

Blocking a file the reviewer will never see buys no safety; it only makes the
gate something to route around. See [Limitations](limitations.md) for the
residuals.

## Two gate paths

- **Hot path** — the PreToolUse gate, decided in-process from the
  governing Change's own log (through its derived summary while that is current), blocks Edit / Write tool calls in Claude Code (and
  `apply_patch` in Codex, experimental — see [Adapter docs](adapters/)) when the
  current state forbids them. No resident process is on the decision path.
- **Cold path** — CI gates on the PR: the metadata names a Change this PR delivers, and
  the merge gate requires a compliant delivery record with a passing conclusion for every
  required check.
