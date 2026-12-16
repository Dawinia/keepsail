---
id: d-events-append-only
status: superseded
ratified_by: keepsail-product-owner
ratified_at: '2026-12-04T09:30:27.277298Z'
superseded_by: d-events-per-change-append-only
ratified_text_hash: sha256:530f30368266834496dc31e112815eee2ba9355a3608332ad052970ab5163674
authority: constraint
applies_to:
  global: true
source:
- docs/plans/2026-12-01-git-resident-knowledge.md (owner decisions of 2026-12-01)
- re-reviewed by value in docs/plans/2026-12-04-first-knowledge-recognition.md (owner
  decisions of 2026-12-04)
recognition:
  decision: supersede
  by: keepsail-product-owner
  process: keepsail-owner-knowledge
  at: '2026-12-07T07:09:41.466951Z'
  change_id: 2026-12-06-delivery-cost-from-axioms
  fields_digest: sha256:e5f1e3ffb6e44f905f440de102fe5179f0475c9e63c30151f9d7d0110dc169c2
  human_authorization:
    by: keepsail-product-owner
    at: '2026-12-07T07:09:41.466951Z'
    statement: interactive confirmation 'recognize 2' of supersede for d-events-per-change-append-only
      (applies_to, authority, status, superseded_by, supersedes, text_hash), d-events-append-only
      (status, superseded_by)
---
Change lifecycle events are append-only; the lifecycle log is their source of truth and lifecycle state is derived.

```review
The Event dataclass is frozen and .harness/events.jsonl is append-only: events are appended
and never edited, reordered, or truncated in place. For each Change's lifecycle state and its
own trace, including that Change's own knowledge process events (deliveries, statements,
challenges, acquisitions, conclusions), the log stays the source of truth, and state is a
deterministic fold over it (the same log lines always give the same state), never persisted as the
authority. Long-lived
product knowledge is not lifecycle state: it lives in the Git-resident knowledge records (see
d-knowledge-records), not in this per-checkout log. On any change to the Event model or the
event writer, confirm no path mutates/truncates an existing event and that lifecycle state
remains log-derived. Still holds -> `keepsail knowledge reconcile <change> d-events-append-only --reason ...` in the Change that
modified the anchored code; broken -> do not reconcile: stop and ask the owner to revise or
retire this record.
```
