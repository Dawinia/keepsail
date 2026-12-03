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
The pre-tool-use gate governs files that will enter git as product; its allowances are hard-coded path whitelists, never derived from gitignore status.

The gate's job is to stop unreviewed *product* from being written before its plan is
approved. It is not to stop the change from thinking. Blocking a file no reviewer will
ever see buys no safety — it only makes the harness something to route around, and this
project has already watched that happen: with no legal way to revise a rejected plan,
"write it through the shell" became documented procedure in its own pothole list.

Hence the narrowings in `gates.decisions`: the change's plan document (`INTENT_DECLARED`,
`PLAN_PATH_ALLOW_STATES`), its recorded plan artifacts (`PLAN_REJECTED`,
`PLAN_ARTIFACT_ALLOW_STATES`), and its scratch area (`SCRATCH_ROOT`, every state).

**Why allowances are never derived from gitignore status.** "Ignored by git, therefore
harmless" is the obvious shortcut and it is fatal. These are all gitignored:

| path | what it is |
|---|---|
| `.harness/gate-disabled` | the gate's own kill switch |
| `.claude/settings.local.json` | the hook registration that installs the gate |
| `.codex/hooks.json` | the same, for Codex |
| `.harness/state.yaml` | the state the gate reads to decide |

Under a gitignore-derived rule, an agent blocked from editing source could simply write
`.harness/gate-disabled` and the gate would be gone. Allowances must therefore be
hard-coded path whitelists, compared **after** `canonical_relpath` has resolved `..` and
symlinks, so that a traversal out of an allowed prefix lands on its real target and
blocks.

```review
Confirm that every allowance in `gates.decisions` is a literal, hard-coded path or
pattern shape, and that none is computed from gitignore status, `git check-ignore`,
`.gitignore` contents, or any other "is this tracked?" test. Confirm the gate compares
against the CANONICALIZED path (post-`canonical_relpath`), so `..` and symlink escapes
out of an allowed prefix resolve elsewhere and block. Confirm that
`.harness/gate-disabled`, `.claude/settings.local.json`, `.codex/hooks.json` and
`.harness/state.yaml` are reachable by NO allowance in any lifecycle state.

Deliberately NOT armed with an executable check: a `counterexample` block can only ADD a
file, and no added file can make the gate allow a path the whitelists do not name — so
any check written here would pass its bite-test for the wrong reason, i.e. be hollow.
Re-review by reading the four literals whenever the gate paths change.

Still holds -> `keepsail knowledge reconcile <change> d-gate-governs-git-product --reason ...` in the Change that
modified the anchored code; broken -> do not reconcile: stop and ask the owner to revise or
retire this record.
```
