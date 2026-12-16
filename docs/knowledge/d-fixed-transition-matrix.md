---
id: d-fixed-transition-matrix
status: retired
ratified_by: keepsail-product-owner
ratified_at: '2026-12-03T13:26:17.580753Z'
ratified_text_hash: sha256:350c1c17c216f60c4a21125bc0a47fbce163526789032ba3e1c3b0ce9d6a4f3c
authority: constraint
applies_to:
  global: true
source:
- legacy decision ratified by the owner 2026-06-26 (introduced in feb28a6)
- re-review text updated in docs/plans/2026-12-03-knowledge-use.md (RECORDS)
recognition:
  decision: retire
  by: keepsail-product-owner
  process: keepsail-owner-knowledge
  at: '2026-12-04T09:30:47.631650Z'
  change_id: 2026-12-04-first-knowledge-recognition
  fields_digest: sha256:2da24833ad2ad35208fabdc8837f0fd1f30d448d6fc73aff346b1ac10e8526ae
  human_authorization:
    by: keepsail-product-owner
    at: '2026-12-04T09:30:47.631650Z'
    statement: interactive confirmation 'recognize 6' of retire for d-policy-replay-offline-v3
      (status), d-state-pure-fold (status), d-fixed-transition-matrix (status), d-keepsail-single-gate-policy
      (status), d-keepsail-identity-resolution-order (status), d-keepsail-gh-cli-not-rest
      (status)
---
State transitions come only from the fixed declared matrix; no ad-hoc transition.

```review
Every state transition is looked up in the fixed declared `_TRANSITIONS` matrix (via
compute_target_state); no module computes or assigns a change's state through an
ad-hoc transition outside this table. On any change to transitions.py, confirm the
matrix remains the sole source of transitions and no hardcoded/ad-hoc state change
was introduced elsewhere. Still holds -> `keepsail knowledge reconcile <change> d-fixed-transition-matrix --reason ...` in the Change that
modified the anchored code; broken -> do not reconcile: stop and ask the owner to revise or
retire this record.
```
