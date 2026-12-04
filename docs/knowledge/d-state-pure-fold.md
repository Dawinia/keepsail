---
id: d-state-pure-fold
status: retired
ratified_by: keepsail-product-owner
ratified_at: '2026-12-03T13:26:17.580753Z'
ratified_text_hash: sha256:a94517168c725fa881f76be5f408e2fb5e00d442a4ee3f185df880802df7ca30
authority: constraint
applies_to:
  global: true
source:
- legacy decision ratified by the owner 2026-06-22 (introduced in feb28a6)
- re-review text updated in docs/plans/2026-12-03-knowledge-use.md (RECORDS)
recognition:
  decision: retire
  by: keepsail-product-owner
  process: keepsail-owner-knowledge
  at: '2026-12-04T09:30:47.631650Z'
  change_id: 2026-12-04-first-knowledge-recognition
  fields_digest: sha256:bb4dd93e4b9d02d435efcb4e1d0ec3ae28987ed692c18ba224717d4ecb5bcbad
  human_authorization:
    by: keepsail-product-owner
    at: '2026-12-04T09:30:47.631650Z'
    statement: interactive confirmation 'recognize 6' of retire for d-policy-replay-offline-v3
      (status), d-state-pure-fold (status), d-fixed-transition-matrix (status), d-keepsail-single-gate-policy
      (status), d-keepsail-identity-resolution-order (status), d-keepsail-gh-cli-not-rest
      (status)
---
State is a pure left-fold over the event log; never mutated in place.

```review
reducer.derive_state is a pure left-fold over the event log: it constructs and
returns a fresh state and never mutates its inputs or any module-level global in
place (logging is permitted; referential transparency is about the returned value).
On any change to reducer.py, re-review the anchored fold: confirm no in-place
mutation of the accumulator or inputs was introduced and that it stays referentially
transparent (same events -> same state). If it still holds, `keepsail knowledge reconcile <change>
d-state-pure-fold --reason ...` in the Change that modified it. If purity was broken
(in-place mutation or non-determinism introduced), do NOT reconcile -- stop and ask the
owner to revise or retire this record.
```
