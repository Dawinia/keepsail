---
id: d-fixed-transition-matrix
status: ratified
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
  decision: ratify
  by: keepsail-product-owner
  process: keepsail-owner-knowledge
  at: '2026-12-03T13:26:17.580753Z'
  change_id: 2026-12-03-knowledge-use
  fields_digest: sha256:a5b4e09241668411889d2eaa998ed932904040ec11a3ecf8e666016e366642b3
  human_authorization:
    by: keepsail-product-owner
    at: '2026-12-03T13:26:17.580753Z'
    statement: interactive confirmation 'recognize 9' of ratify for d-dangling-check
      (text_hash), d-events-append-only (text_hash), d-fixed-transition-matrix (text_hash),
      d-gate-governs-git-product (text_hash), d-keepsail-identity-resolution-order
      (text_hash), d-keepsail-pitfall-is-proposed-decision (text_hash), d-keepsail-single-gate-policy
      (text_hash), d-knowledge-records (text_hash), d-state-pure-fold (text_hash)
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
