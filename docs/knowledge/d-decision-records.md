---
id: d-decision-records
status: superseded
ratified_by: dawinialo@163.com
ratified_at: '2026-06-26T09:45:29.090702Z'
superseded_by: d-knowledge-records
ratified_text_hash: sha256:b2ee29066411206363cb90de2251e44e17d4f53bca0c4d4018fc9dd538f4badd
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
