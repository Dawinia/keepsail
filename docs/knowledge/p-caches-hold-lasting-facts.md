---
id: p-caches-hold-lasting-facts
status: ratified
ratified_by: keepsail-product-owner
ratified_at: '2026-12-28T16:39:10.637072Z'
ratified_text_hash: sha256:2ee47862f8ffaf59e8d99155dd9860ccae872a70c0d37371cfefe7a789d71c1b
authority: constraint
applies_to:
  global: true
source:
- '#179: a missing or broken state.yaml was read as "no Change" and opened the edit
  gate'
- docs/plans/2026-12-08-gate-source-of-truth.md (SETTLED)
recognition:
  decision: ratify
  by: keepsail-product-owner
  process: keepsail-owner-knowledge
  at: '2026-12-28T16:39:10.637072Z'
  change_id: 2026-12-28-settled-results-record
  fields_digest: sha256:4000266377515c754bf7664c12e3b2631e647dacc447a797d83e5b2fbe8a6935
  human_authorization:
    by: keepsail-product-owner
    at: '2026-12-28T16:39:10.637072Z'
    statement: interactive confirmation 'recognize 2' of ratify for p-reuse-settled-results-v3
      (applies_to, authority, status, superseded_by, supersedes, text_hash), p-caches-hold-lasting-facts
      (status)
proposed:
  change: 2026-12-08-gate-source-of-truth
  at: '2026-12-15T14:43:36.555469Z'
---
A cache never supports the answer "there is none".

What a decision may take from a derived file is either checked against its source when it is used (a summary whose log size matches), or a fact that cannot stop being true (a Change is finished). A cache that is missing, unreadable or leaves an entry out may make an answer slower, never different. So record the settled side of a question ("finished"), not the open side ("unfinished"): a missing "finished" entry costs one more read, a missing "unfinished" entry lifts a constraint.
