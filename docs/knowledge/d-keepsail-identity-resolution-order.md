---
id: d-keepsail-identity-resolution-order
status: ratified
ratified_by: dawinialo@163.com
ratified_at: '2026-10-23T14:02:35.932361Z'
supersedes: d-identity-resolution-order
ratified_text_hash: sha256:0635403d3ec9b995aace7485eed68bec0d3726632d578629a16239bf3faca765
last_reconciled_by: agent:claude-code
last_reconciled_at: '2026-12-01T12:11:38.588380Z'
last_reconcile_kind: self
last_reconcile_justification: identity.py changes only the anchor keyword; the resolution
  order --as > env > git config > cli is unchanged.
authority: constraint
applies_to:
  global: true
recognition:
  decision: legacy-ratify
  note: ratified before Git-resident knowledge records; pending owner batch review
reconciled_anchors:
  src/keepsail/core/identity.py: sha256:c16894da14490c1e24eaa148d950b46c7cbf14cf0c48fef89f538044c7ff3b2e
---
Identity resolution order is fixed: --as > env > git config > "cli".

```review
`resolve_identity` resolves in the fixed precedence override(--as) > env
KEEPSAIL_ACTOR > git config user.email > "cli"; first non-empty value (after
strip) wins and the result is always non-empty. On any change to identity.py, confirm
this order is unchanged and no source is added or reordered. Still holds -> `decision
reconcile d-keepsail-identity-resolution-order`; broken -> `decision betray
d-keepsail-identity-resolution-order` with a justification.
```
