---
id: p-reuse-settled-results
status: ratified
ratified_by: keepsail-product-owner
ratified_at: '2026-12-04T09:30:27.277298Z'
ratified_text_hash: sha256:d4abcae73ac044998b464d5c568afae177c739403345dc01e9bdb91b46c9aabe
authority: constraint
applies_to:
  global: true
source:
- "owner, 2026-11-27 (issue #143 discussion): \u8BB0\u4F4F\u7ED3\u679C\uFF0C\u4E0D\
  \u8981\u91CD\u8DD1 (remember results, do not rerun)"
- 'docs/plans/2026-12-01-git-resident-knowledge.md (decision 4: current code no longer
  re-verifies historical checkpoints)'
- docs/plans/2026-12-04-first-knowledge-recognition.md (owner decisions of 2026-12-04)
recognition:
  decision: ratify
  by: keepsail-product-owner
  process: keepsail-owner-knowledge
  at: '2026-12-04T09:30:27.277298Z'
  change_id: 2026-12-04-first-knowledge-recognition
  fields_digest: sha256:575df2566360a4455c199b4925e814bcdc95559eb037e6e03e6d5f2a17642bfe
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
Remember a settled result; do not recompute it.

A result that is settled for an unchanged subject -- a verification or review bound to an exact
subject, a historical attestation that passed the gate, a fact derived from committed Git objects --
is recorded once and reused while that subject is unchanged. Commands do not re-derive it on every
invocation, and their cost must not grow with the number of past Changes. Recompute only when the
subject, or the rule that produced the result, changed; bind the recorded result to exactly what it
depends on so that such a change is detectable.

Known gap (2026-12-04): done reruns the full verification even when the code subject is unchanged.
