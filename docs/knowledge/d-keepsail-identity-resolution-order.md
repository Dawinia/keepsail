---
id: d-keepsail-identity-resolution-order
status: retired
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
  decision: retire
  by: keepsail-product-owner
  process: keepsail-owner-knowledge
  at: '2026-12-04T09:30:47.631650Z'
  change_id: 2026-12-04-first-knowledge-recognition
  fields_digest: sha256:fed502200351c500eaf353d01634ddb4469ae15ce9458f7bf8d5a69686d99a04
  human_authorization:
    by: keepsail-product-owner
    at: '2026-12-04T09:30:47.631650Z'
    statement: interactive confirmation 'recognize 6' of retire for d-policy-replay-offline-v3
      (status), d-state-pure-fold (status), d-fixed-transition-matrix (status), d-keepsail-single-gate-policy
      (status), d-keepsail-identity-resolution-order (status), d-keepsail-gh-cli-not-rest
      (status)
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
