---
id: p-reuse-settled-results-v2
status: superseded
ratified_by: keepsail-product-owner
ratified_at: '2026-12-07T07:09:23.200642Z'
supersedes: p-reuse-settled-results
superseded_by: p-reuse-settled-results-v3
ratified_text_hash: sha256:3be7ede9cbbb4b4efa3808550ac8a7f3be147fd4fd37d2552f63791fee3a3393
authority: constraint
applies_to:
  global: true
source:
- docs/plans/2026-12-06-delivery-cost-from-axioms.md (owner decisions of 2026-12-06/07;
  plan approved by codex-exec-review round r3-3)
- 'revision of p-reuse-settled-results: the known gap (done reruns full verification)
  is closed by this plan'
recognition:
  decision: supersede
  by: keepsail-product-owner
  process: keepsail-owner-knowledge
  at: '2026-12-28T16:39:17.260075Z'
  change_id: 2026-12-28-settled-results-record
  fields_digest: sha256:258bd1e8506abff5851a86890f933dcb99fe4e94825dd9812ab4d8e96cad52bd
  human_authorization:
    by: keepsail-product-owner
    at: '2026-12-28T16:39:17.260075Z'
    statement: interactive confirmation 'recognize 2' of supersede for p-reuse-settled-results-v3
      (applies_to, authority, status, superseded_by, supersedes, text_hash), p-reuse-settled-results-v2
      (status, superseded_by)
---
Remember a settled result; do not recompute it.

A result that is settled for an unchanged subject -- a verification or review bound to an exact
subject, a historical attestation that passed the gate, a fact derived from committed Git objects --
is recorded once and reused while that subject is unchanged. Commands do not re-derive it on every
invocation, and their cost must not grow with the number of past Changes. Recompute only when the
subject, or the rule that produced the result, changed; bind the recorded result to exactly what it
depends on so that such a change is detectable.
