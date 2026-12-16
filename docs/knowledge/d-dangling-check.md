---
id: d-dangling-check
status: ratified
ratified_by: keepsail-product-owner
ratified_at: '2026-12-04T09:30:27.277298Z'
ratified_text_hash: sha256:60f1902e9ad2728f6bc8e7941928fc3e609ca9927720351902f04246fde7cf4c
authority: constraint
applies_to:
  global: true
source:
- docs/plans/2026-12-01-git-resident-knowledge.md (owner decisions of 2026-12-01)
- re-reviewed by value in docs/plans/2026-12-04-first-knowledge-recognition.md (owner
  decisions of 2026-12-04)
recognition:
  decision: ratify
  by: keepsail-product-owner
  process: keepsail-owner-knowledge
  at: '2026-12-04T09:30:27.277298Z'
  change_id: 2026-12-04-first-knowledge-recognition
  fields_digest: sha256:310cfc15a3ff7db0c7b72a96c2712e85964b6348ef0fb314be3007af129a7659
  human_authorization:
    by: keepsail-product-owner
    at: '2026-12-04T09:30:27.277298Z'
    statement: interactive confirmation 'recognize 8' of ratify for d-dangling-check
      (text_hash), d-events-append-only (text_hash), d-keepsail-core-is-base (no field
      change), d-keepsail-pitfall-is-proposed-decision (text_hash), p-owner-env-not-adversary
      (applies_to, authority, status, superseded_by, supersedes, text_hash), p-design-for-open-source-users
      (applies_to, authority, status, superseded_by, supersedes, text_hash), p-reuse-settled-results
      (applies_to, authority, status, superseded_by, supersedes, text_hash), p-delete-axiom-violations
      (applies_to, authority, status, superseded_by, supersedes, text_hash)
---
CI checks referential integrity between code anchors and records: a dangling-up anchor blocks, a record without an anchor only warns.

```review
The whole-repo referential-integrity check (knowledge check; CI job decision-check) splits by
direction, and the asymmetry is the point. A dangling-up reference -- a code `@knowledge:` anchor
naming an id that is not a ratified record, or a ratified record whose text no longer matches
its ratified_text_hash -- BLOCKS (exit 2): an anchor pointing at nothing, at a candidate or at a superseded record tells a
re-reviewer that a binding decision lives here when none does. A dangling-down record -- a ratified
record with no code anchor -- only WARNS: a record does not need an anchor to exist; global
principles and context-only records have none, and making this direction block would fail every
such record. On any change to decision_check.py, confirm up=block / down=warn is preserved. Still
holds -> `keepsail knowledge reconcile <change> d-dangling-check --reason ...` in the Change that
modified the anchored code; broken -> do not reconcile: stop and ask the owner to revise or retire
this record.
```
