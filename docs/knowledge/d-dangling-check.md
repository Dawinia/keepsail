---
id: d-dangling-check
status: ratified
ratified_by: keepsail-product-owner
ratified_at: '2026-12-01T09:40:30.197132Z'
ratified_text_hash: sha256:bfd2be734d9a46269315156418f8769a53e6f0213ab73b4e3c5c07bcca985d8f
last_reconciled_by: agent:claude-code
last_reconciled_at: '2026-12-01T12:11:34.339813Z'
last_reconcile_kind: self
last_reconcile_justification: 'Anchor keyword renamed to @knowledge: and the records
  directory exclusion now follows the configured records_dir. dangling_up (an anchor
  naming a non-ratified id) still blocks and dangling_down (a ratified record with
  no anchor) still warns; run_check is otherwise unchanged.'
authority: constraint
applies_to:
  global: true
source:
- docs/plans/2026-12-01-git-resident-knowledge.md (owner decisions of 2026-12-01)
recognition:
  decision: ratify
  by: keepsail-product-owner
  process: keepsail-owner-knowledge
  at: '2026-12-01T09:40:30.197132Z'
  fields_digest: sha256:4e2ac90712864aa0a8f507af1ffacf66181dc30e1257f5e2c74dc639ca6e3273
  human_authorization:
    by: keepsail-product-owner
    at: '2026-12-01T09:40:30.197132Z'
    statement: interactive confirmation 'recognize 4' of ratify for d-knowledge-records
      (applies_to, authority, status, superseded_by, supersedes, text_hash), d-events-append-only
      (applies_to, authority, status, superseded_by, supersedes, text_hash), d-dangling-check
      (applies_to, authority, status, superseded_by, supersedes, text_hash), d-keepsail-pitfall-is-proposed-decision
      (applies_to, authority, status, superseded_by, supersedes, text_hash)
reconciled_anchors:
  src/keepsail/core/decision_check.py: sha256:8b4876bf0ebc87e0e8e3749684c8d8582d7c243c06a34e4aef86e1d6d43ea30a
---
CI checks referential integrity: dangling-up blocks, dangling-down warns.

```review
The whole-repo referential-integrity check splits by direction: a dangling-up reference
(a code `@knowledge:` anchor naming no ratified record) BLOCKS (exit 2); a dangling-down
record (a ratified record with no code anchor) WARNS only. On any change to
decision_check.py, confirm the up=block / down=warn semantics are preserved. Still holds ->
`decision reconcile d-dangling-check`; broken -> `decision betray d-dangling-check` with a
justification.
```
