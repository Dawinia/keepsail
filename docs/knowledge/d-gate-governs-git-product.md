---
id: d-gate-governs-git-product
status: ratified
ratified_by: keepsail-product-owner
ratified_at: '2026-12-03T13:26:17.580753Z'
ratified_text_hash: sha256:2788bc7a5ab8e875b13fe4175566319285cbfd1e5f843354c76880738ce7d418
authority: constraint
applies_to:
  global: true
source:
- legacy decision ratified by the owner 2026-07-29 (introduced in 6b3a26c)
- re-review text updated in docs/plans/2026-12-03-knowledge-use.md (RECORDS)
recognition:
  decision: ratify
  by: keepsail-product-owner
  process: keepsail-owner-knowledge
  at: '2026-12-03T13:26:17.580753Z'
  change_id: 2026-12-03-knowledge-use
  fields_digest: sha256:37b0be918170ef9b875a307d6434b855316e4593c1575524601a62103085a7f4
  human_authorization:
    by: keepsail-product-owner
    at: '2026-12-03T13:26:17.580753Z'
    statement: interactive confirmation 'recognize 9' of ratify for d-dangling-check
      (text_hash), d-events-append-only (text_hash), d-fixed-transition-matrix (text_hash),
      d-gate-governs-git-product (text_hash), d-keepsail-identity-resolution-order
      (text_hash), d-keepsail-pitfall-is-proposed-decision (text_hash), d-keepsail-single-gate-policy
      (text_hash), d-knowledge-records (text_hash), d-state-pure-fold (text_hash)
---
The pre-tool-use gate governs files that will enter git as product; its allowances inside the repository are hard-coded path whitelists, never derived from gitignore status.

The gate's job is to stop *product* from being written without an approved plan that
covers it. It is a brake on ordinary edits, not a security boundary: the shell is not
gated, and the merge gate and CI are the floor. It is not to stop the change from
thinking. Blocking a file no reviewer will ever see buys no safety — it only makes the
harness something to route around, and this project has already watched that happen: with
no legal way to revise a rejected plan, "write it through the shell" became documented
procedure in its own pothole list.

**Jurisdiction comes first, and it is drawn by location, not by an allowance.** The real
location of the target, with `..` and symlinks resolved, decides in this order
(`LOCATION_DECISIONS`, in every state):

1. In this repository (the workspace directory, or the git work tree it belongs to): the
   state table and the allowances below answer.
2. In another governed work tree (a `.harness/` is found walking up from the target within
   a git work tree), or in another work tree of this repository even without one: blocked.
   It is product, and the approval here does not cover it.
3. It cannot be resolved, or which of these holds cannot be told: blocked.
4. Anywhere else: allowed, with the reason stated. It is no product of a governed
   repository.

While no unfinished change governs the work, the gate constrains nothing.

Inside the repository, the same purpose gives the narrowings in `gates.decisions`: the
change's plan document (`INTENT_DECLARED`, `PLAN_PATH_ALLOW_STATES`), its recorded plan
artifacts (`PLAN_REJECTED`, `PLAN_ARTIFACT_ALLOW_STATES`), and its scratch area
(`SCRATCH_ROOT`, every state).

**Why allowances are never derived from gitignore status.** "Ignored by git, therefore
harmless" is the obvious shortcut and it is fatal. These are all gitignored:

| path | what it is |
|---|---|
| `.harness/gate-disabled` | the gate's own kill switch |
| `.claude/settings.local.json` | the hook registration that installs the gate |
| `.codex/hooks.json` | the same, for Codex |
| `.harness/state.yaml` | a derived state file of earlier versions; the gate no longer reads it |

Under a gitignore-derived rule, an agent blocked from editing source could simply write
`.harness/gate-disabled` and the gate would be gone. Allowances must therefore be
hard-coded path whitelists, compared **after** `canonical_relpath` has resolved `..` and
symlinks, so that a traversal out of an allowed prefix lands on its real target and is
judged there.

No allowance names or matches any of these four files. That too is judged by the real
location: when one of them, or its directory, was made a link beforehand, the target of
the link decides. This is not defended against, because whatever can place such a link
can write the kill switch directly.

```review
Confirm that every allowance inside the repository in `gates.decisions` is a literal,
hard-coded path or pattern shape, and that none is computed from gitignore status,
`git check-ignore`, `.gitignore` contents, or any other "is this tracked?" test. Confirm
the gate compares against the CANONICALIZED path (post-`canonical_relpath`), so `..` and symlink escapes
out of an allowed prefix are judged where they really lead. Confirm that
`.harness/gate-disabled`, `.claude/settings.local.json`, `.codex/hooks.json` and
`.harness/state.yaml`, as ordinary files of the workspace, are reachable by NO allowance in
any lifecycle state. Confirm that `LOCATION_DECISIONS` allows only `outside`, and that
`core.location` answers it only after the other three locations are ruled out.

Deliberately NOT armed with an executable check: a `counterexample` block can only ADD a
file, and no added file can make the gate allow a path the whitelists do not name — so
any check written here would pass its bite-test for the wrong reason, i.e. be hollow.
Re-review by reading the four literals whenever the gate paths change.

Still holds -> `keepsail knowledge reconcile <change> d-gate-governs-git-product --reason ...` in the Change that
modified the anchored code; broken -> do not reconcile: stop and ask the owner to revise or
retire this record.
```
