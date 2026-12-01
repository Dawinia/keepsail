---
id: d-decision-records
status: superseded
ratified_by: dawinialo@163.com
ratified_at: '2026-06-26T09:45:29.090702Z'
superseded_by: d-knowledge-records
ratified_text_hash: sha256:b2ee29066411206363cb90de2251e44e17d4f53bca0c4d4018fc9dd538f4badd
last_reconciled_by: dawinialo@163.com
last_reconciled_at: '2026-10-23T14:04:07.906580Z'
last_reconcile_kind: self
last_reconcile_justification: Compared the complete anchored modules with 9442ba0
  after normalizing only namespace, environment and product names. No behavior changed;
  decision_check only repoints its sentinel to the ratified successor. Event append-only/frozen
  semantics, pure fold, transition matrix, integrity verdicts, record lifecycle and
  canonical hard-coded gate allowances remain intact. Re-stamp anchors at src/keepsail.
authority: constraint
applies_to:
  global: true
recognition:
  decision: supersede
  by: keepsail-product-owner
  process: keepsail-owner-knowledge
  at: '2026-12-01T09:40:44.417293Z'
  fields_digest: sha256:eb6a900a3931689138ad47aa49824af893ad58568319f90a0dc5ff0932a295da
  human_authorization:
    by: keepsail-product-owner
    at: '2026-12-01T09:40:44.417293Z'
    statement: interactive confirmation 'recognize 1' of supersede for d-decision-records
      (applies_to, authority, status, superseded_by, supersedes, text_hash)
reconciled_anchors:
  src/keepsail/core/decisions.py: sha256:72f807061b65b67e7cf3d67d6048c950667915d08e91364592a0c68567ba694a
---
Decisions are one-file-per-record under docs/decisions/, four-state lifecycle.

```review
Decisions are stored one-file-per-record at docs/decisions/<id>.md with a four-state
lifecycle (proposed -> ratified -> superseded / retired). The loader in decisions.py
enforces this shape; there is no multi-record file and no fifth state. On any change
to decisions.py, confirm the one-file-per-record model and the four-state lifecycle
are preserved. Still holds -> `decision reconcile d-decision-records`; broken ->
`decision betray d-decision-records` with a justification.
```
