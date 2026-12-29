---
id: p-reuse-settled-results-v4
status: ratified
ratified_by: keepsail-product-owner
ratified_at: '2026-12-29T08:59:52.551726Z'
supersedes: p-reuse-settled-results-v3
ratified_text_hash: sha256:72c0bf055a6caa3c95576460437d7efe9f8b996f925b879e8fbce50d35950c2d
authority: constraint
applies_to:
  global: true
source:
- 'owner decision 2026-12-29: what may be read of past Changes follows from the question
  a command is asked, not from the command (docs/plans/2026-12-29-skip-finished-changes.md)'
- successor of p-reuse-settled-results-v3, whose one exception for a single use (#179)
  is now part of the rule
recognition:
  decision: ratify
  by: keepsail-product-owner
  process: keepsail-owner-knowledge
  at: '2026-12-29T09:00:04.182453Z'
  change_id: 2026-12-29-skip-finished-changes
  fields_digest: sha256:85f81e827cdbc74fb734a602a9513ae407acaebf8f67e5f813db00cd3ace4b1b
  human_authorization:
    by: keepsail-product-owner
    at: '2026-12-29T09:00:04.182453Z'
    statement: interactive confirmation 'recognize 2' of supersede for p-reuse-settled-results-v4
      (applies_to, authority, status, superseded_by, supersedes, text_hash), p-reuse-settled-results-v3
      (status, superseded_by)
proposed:
  change: 2026-12-29-skip-finished-changes
  at: '2026-12-29T08:25:43.139594Z'
---
Remember a settled result; do not recompute it. The cost of a command must not grow with the number of past Changes, unless the command is asked about past Changes; the end of this record says what may be read for which question.

A result that is settled for an unchanged subject -- a verification or review bound to an exact
subject, a historical attestation that passed the gate, a fact derived from committed Git objects --
is recorded once and reused while that subject is unchanged. Commands do not re-derive it on every
invocation. Recompute only when the subject, or the rule that produced the result, changed; bind the
recorded result to exactly what it depends on so that such a change is detectable.

What may be read of past Changes follows from the question, not from the command:

- Any command may list the directory names of all Changes and read the list of finished Changes.
- A question about current work opens no file of a Change that the list names as finished.
- A command given one Change may read that Change's files, whatever its state.
- A question about past Changes may take time in proportion to the Changes it covers. It reads the
  recorded summary of each, and a log only when its summary is missing or out of date.
- Checking, rebuilding or printing the logs themselves reads the logs.
