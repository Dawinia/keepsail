---
id: d-state-pure-fold
status: ratified
ratified_by: dawinialo@163.com
ratified_at: '2026-06-22T19:25:38.517675Z'
ratified_text_hash: sha256:8a106295b2f00df8c9f657c22e02af8cf6b37cee29ee005e772647d62be48ed0
last_reconciled_by: agent:claude-code
last_reconciled_at: '2026-12-01T12:11:41.686701Z'
last_reconcile_kind: self
last_reconcile_justification: reducer.py changes only the anchor keyword; derive_state
  remains a pure left fold.
authority: constraint
applies_to:
  global: true
recognition:
  decision: legacy-ratify
  note: ratified before Git-resident knowledge records; pending owner batch review
reconciled_anchors:
  src/keepsail/core/reducer.py: sha256:ef290f09d1d6d9b5b3a62773f422000c66f79010771da1b45333c9c479c03250
---
State is a pure left-fold over the event log; never mutated in place.

```review
reducer.derive_state is a pure left-fold over the event log: it constructs and
returns a fresh state and never mutates its inputs or any module-level global in
place (logging is permitted; referential transparency is about the returned value).
On any change to reducer.py, re-review the anchored fold: confirm no in-place
mutation of the accumulator or inputs was introduced and that it stays referentially
transparent (same events -> same state). If it still holds, `decision reconcile
d-state-pure-fold`. If purity was broken (in-place mutation or non-determinism
introduced), do NOT reconcile -- `decision betray d-state-pure-fold` with a
justification instead.
```
