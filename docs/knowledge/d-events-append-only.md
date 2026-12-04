---
id: d-events-append-only
status: ratified
ratified_by: keepsail-product-owner
ratified_at: '2026-12-03T13:26:17.580753Z'
ratified_text_hash: sha256:f81eb0b4e540245da0768e00f41c8b5718522da1be35ff102a20335e15cbee3f
authority: constraint
applies_to:
  global: true
source:
- docs/plans/2026-12-01-git-resident-knowledge.md (owner decisions of 2026-12-01)
recognition:
  decision: ratify
  by: keepsail-product-owner
  process: keepsail-owner-knowledge
  at: '2026-12-03T13:26:17.580753Z'
  change_id: 2026-12-03-knowledge-use
  fields_digest: sha256:48ef2246e18f892d2a0e5d44ef34ad66108e49a86862c49f1faff00b06a3256b
  human_authorization:
    by: keepsail-product-owner
    at: '2026-12-03T13:26:17.580753Z'
    statement: interactive confirmation 'recognize 9' of ratify for d-dangling-check
      (text_hash), d-events-append-only (text_hash), d-fixed-transition-matrix (text_hash),
      d-gate-governs-git-product (text_hash), d-keepsail-identity-resolution-order
      (text_hash), d-keepsail-pitfall-is-proposed-decision (text_hash), d-keepsail-single-gate-policy
      (text_hash), d-knowledge-records (text_hash), d-state-pure-fold (text_hash)
---
Change lifecycle events are append-only; the lifecycle log is their source of truth and lifecycle state is derived.

```review
The Event dataclass is frozen and .harness/events.jsonl is append-only: events are appended
and never edited, reordered, or truncated in place. For each Change's lifecycle state and its
own trace, including that Change's own knowledge process events (deliveries, statements,
challenges, acquisitions, conclusions), the log stays the source of truth, and state is a
derived fold over it (see d-state-pure-fold), never persisted as the authority. Long-lived
product knowledge is not lifecycle state: it lives in the Git-resident knowledge records (see
d-knowledge-records), not in this per-checkout log. On any change to the Event model or the
event writer, confirm no path mutates/truncates an existing event and that lifecycle state
remains log-derived. Still holds -> `keepsail knowledge reconcile <change> d-events-append-only --reason ...` in the Change that
modified the anchored code; broken -> do not reconcile: stop and ask the owner to revise or
retire this record.
```
