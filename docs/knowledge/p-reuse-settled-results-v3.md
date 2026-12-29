---
id: p-reuse-settled-results-v3
status: superseded
ratified_by: keepsail-product-owner
ratified_at: '2026-12-28T16:39:10.637072Z'
supersedes: p-reuse-settled-results-v2
superseded_by: p-reuse-settled-results-v4
ratified_text_hash: sha256:eb7e6243f67daf2156b06fafdbbfa2ee190e9e0041b5306e5ee53921459604bf
authority: constraint
applies_to:
  global: true
source:
- 'owner decision 2026-12-28: both requirements in the first paragraph, because session
  start shows only that; the exception accepted on 2026-12-15 (#179) is named (docs/plans/2026-12-28-settled-results-record.md)'
- successor of p-reuse-settled-results-v2; signal docs/knowledge/signals/p-reuse-settled-results-v2.6349f8db.md
recognition:
  decision: supersede
  by: keepsail-product-owner
  process: keepsail-owner-knowledge
  at: '2026-12-29T09:00:04.182453Z'
  change_id: 2026-12-29-skip-finished-changes
  fields_digest: sha256:aac480a8ef4089f536df01652fe80cf07d76683a39b5bc758dce17540b0a2b85
  human_authorization:
    by: keepsail-product-owner
    at: '2026-12-29T09:00:04.182453Z'
    statement: interactive confirmation 'recognize 2' of supersede for p-reuse-settled-results-v4
      (applies_to, authority, status, superseded_by, supersedes, text_hash), p-reuse-settled-results-v3
      (status, superseded_by)
proposed:
  change: 2026-12-28-settled-results-record
  at: '2026-12-28T16:29:40.495496Z'
---
Remember a settled result; do not recompute it. The cost of a command must not grow with the number of past Changes; the one accepted exception is stated at the end.

A result that is settled for an unchanged subject -- a verification or review bound to an exact
subject, a historical attestation that passed the gate, a fact derived from committed Git objects --
is recorded once and reused while that subject is unchanged. Commands do not re-derive it on every
invocation. Recompute only when the subject, or the rule that produced the result, changed; bind the
recorded result to exactly what it depends on so that such a change is detectable.

The exception, accepted by the owner on 2026-12-15 (#179): finding out which unfinished Change
governs the work may list the directory names of all Changes and read the list of finished Changes.
It must not open any file of a Change known to be finished.
