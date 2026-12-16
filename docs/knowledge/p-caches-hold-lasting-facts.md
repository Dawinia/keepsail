---
id: p-caches-hold-lasting-facts
status: proposed
authority: constraint
applies_to:
  global: true
source:
- '#179: a missing or broken state.yaml was read as "no Change" and opened the edit
  gate'
- docs/plans/2026-12-08-gate-source-of-truth.md (SETTLED)
proposed:
  change: 2026-12-08-gate-source-of-truth
  at: '2026-12-15T14:43:36.555469Z'
---
A cache never supports the answer "there is none".

What a decision may take from a derived file is either checked against its source when it is used (a summary whose log size matches), or a fact that cannot stop being true (a Change is finished). A cache that is missing, unreadable or leaves an entry out may make an answer slower, never different. So record the settled side of a question ("finished"), not the open side ("unfinished"): a missing "finished" entry costs one more read, a missing "unfinished" entry lifts a constraint.
