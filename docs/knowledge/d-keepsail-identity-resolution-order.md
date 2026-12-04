---
id: d-keepsail-identity-resolution-order
status: ratified
ratified_by: keepsail-product-owner
ratified_at: '2026-12-03T13:26:17.580753Z'
supersedes: d-identity-resolution-order
ratified_text_hash: sha256:d6904aef50012fe0af985e1c44b67d0ca57c86b8aa5bd466fabb56329104269e
authority: constraint
applies_to:
  global: true
source:
- legacy decision ratified by the owner 2026-10-23 (63edce8, superseding d-identity-resolution-order
  from ceada54)
- re-review text updated in docs/plans/2026-12-03-knowledge-use.md (RECORDS)
recognition:
  decision: ratify
  by: keepsail-product-owner
  process: keepsail-owner-knowledge
  at: '2026-12-03T13:26:17.580753Z'
  change_id: 2026-12-03-knowledge-use
  fields_digest: sha256:4b3e292c017b11650a8f22615c20e4462c2d72a0ed41c3137dffa77eea576b94
  human_authorization:
    by: keepsail-product-owner
    at: '2026-12-03T13:26:17.580753Z'
    statement: interactive confirmation 'recognize 9' of ratify for d-dangling-check
      (text_hash), d-events-append-only (text_hash), d-fixed-transition-matrix (text_hash),
      d-gate-governs-git-product (text_hash), d-keepsail-identity-resolution-order
      (text_hash), d-keepsail-pitfall-is-proposed-decision (text_hash), d-keepsail-single-gate-policy
      (text_hash), d-knowledge-records (text_hash), d-state-pure-fold (text_hash)
---
Identity resolution order is fixed: --as > env > git config > "cli".

```review
`resolve_identity` resolves in the fixed precedence override(--as) > env
KEEPSAIL_ACTOR > git config user.email > "cli"; first non-empty value (after
strip) wins and the result is always non-empty. On any change to identity.py, confirm
this order is unchanged and no source is added or reordered. Still holds -> `keepsail knowledge reconcile <change> d-keepsail-identity-resolution-order --reason ...` in the Change that
modified the anchored code; broken -> do not reconcile: stop and ask the owner to revise or
retire this record.
```
