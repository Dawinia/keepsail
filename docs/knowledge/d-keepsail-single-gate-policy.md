---
id: d-keepsail-single-gate-policy
status: ratified
ratified_by: keepsail-product-owner
ratified_at: '2026-12-03T13:26:17.580753Z'
supersedes: d-single-gate-policy
ratified_text_hash: sha256:bf55cf682af40cbf8d6780aab8040089bea2f3c844a0e89d23c2b172b06cb29a
authority: constraint
applies_to:
  global: true
source:
- legacy decision ratified by the owner 2026-10-23 (63edce8, superseding d-single-gate-policy
  from ceada54)
- re-review text updated in docs/plans/2026-12-03-knowledge-use.md (RECORDS)
recognition:
  decision: ratify
  by: keepsail-product-owner
  process: keepsail-owner-knowledge
  at: '2026-12-03T13:26:17.580753Z'
  change_id: 2026-12-03-knowledge-use
  fields_digest: sha256:ade5682e95c3b7e820368716c479f3dc16791731fe9c36161251c59dc69570c4
  human_authorization:
    by: keepsail-product-owner
    at: '2026-12-03T13:26:17.580753Z'
    statement: interactive confirmation 'recognize 9' of ratify for d-dangling-check
      (text_hash), d-events-append-only (text_hash), d-fixed-transition-matrix (text_hash),
      d-gate-governs-git-product (text_hash), d-keepsail-identity-resolution-order
      (text_hash), d-keepsail-pitfall-is-proposed-decision (text_hash), d-keepsail-single-gate-policy
      (text_hash), d-knowledge-records (text_hash), d-state-pure-fold (text_hash)
---
Gate policy lives in one module (gates.decisions); the in-process gate reads it, neither invents nor forks policy.

```review
The gate decision policy lives in one module (`gates.decisions`), now in FOUR
literals: the per-state `PRE_TOOL_USE_DECISIONS` matrix, `PLAN_ARTIFACT_ALLOW_STATES`
(the PLAN_REJECTED plan-artifact narrowing — HG-PLAN-AUTHORING), `PLAN_PATH_ALLOW_STATES`
(the INTENT_DECLARED plan-document narrowing), and `SCRATCH_ROOT` (the per-change
scratch prefix, allowed in every state). The in-process gate (`PreToolUseGate`, shared
by the `keepsail-hook` decision path and the `gate check` CLI) reads these
declarations — it does not invent, hardcode, or fork its own per-state or per-path
allow/block policy, and no future gate may fork them.

Every narrowing only ever turns a `block` into a *specific* allow; none widens to
source:
- plan-artifact: a marked `.md` recorded by the reviewed `plan ready` submission;
- plan-path: a path matching an owner-configured pattern from the tracked
  `.harness/plan-paths.yaml`, where each pattern must contain `{slug}` (binding the
  allowance to the active change) and the RESOLVED path must end in `.md`;
- scratch: the `SCRATCH_ROOT/<change_id>/` prefix only — gitignored, never reviewed,
  never merged.

Two invariants a reviewer must re-confirm on any gate change: (a) the allow-state sets
stay disjoint, so branch ordering cannot change a verdict — there is a unit test in
tests/unit/gates asserting exactly this; (b) allowances are hard-coded path whitelists
and are NEVER derived from gitignore status — see the d-gate-governs-git-product record.

Confirm the reader still defers to this single SSOT module. Still holds -> `keepsail knowledge reconcile <change> d-keepsail-single-gate-policy --reason ...` in the Change that
modified the anchored code; broken -> do not reconcile: stop and ask the owner to revise or
retire this record.
```
