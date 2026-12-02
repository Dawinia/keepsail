---
id: d-fixed-transition-matrix
status: ratified
ratified_by: dawinialo@163.com
ratified_at: '2026-06-26T09:45:27.695262Z'
ratified_text_hash: sha256:bd22ae2dcac7f0630529e2d42457b809858d2ca19e33a4bf870b1bc76b1ba52b
last_reconciled_by: agent:claude-code
last_reconciled_at: '2026-12-01T12:11:36.464388Z'
last_reconcile_kind: self
last_reconcile_justification: transitions.py only adds the new and historical knowledge
  event types to the informational (non-transition) set; _TRANSITIONS is unchanged
  and compute_target_state remains the sole source of transitions.
authority: constraint
applies_to:
  global: true
recognition:
  decision: legacy-ratify
  note: ratified before Git-resident knowledge records; pending owner batch review
reconciled_anchors:
  src/keepsail/core/transitions.py: sha256:2a6d7a2d1142c2281f2f0eb8757efc008c5618259f600d8535f57d5f094600ee
---
State transitions come only from the fixed declared matrix; no ad-hoc transition.

```review
Every state transition is looked up in the fixed declared `_TRANSITIONS` matrix (via
compute_target_state); no module computes or assigns a change's state through an
ad-hoc transition outside this table. On any change to transitions.py, confirm the
matrix remains the sole source of transitions and no hardcoded/ad-hoc state change
was introduced elsewhere. Still holds -> `decision reconcile d-fixed-transition-matrix`;
broken -> `decision betray d-fixed-transition-matrix` with a justification.
```
