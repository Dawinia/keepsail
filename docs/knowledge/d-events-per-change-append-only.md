---
id: d-events-per-change-append-only
status: superseded
ratified_by: keepsail-product-owner
ratified_at: '2026-12-07T07:09:23.200642Z'
supersedes: d-events-append-only
superseded_by: d-events-per-change-append-only-v2
ratified_text_hash: sha256:ae53d974f691303b482cb18ecd64c2ed0b99b3d49702d915113c5789807fa6e3
authority: constraint
applies_to:
  global: true
source:
- docs/plans/2026-12-06-delivery-cost-from-axioms.md (owner decisions of 2026-12-06/07;
  plan approved by codex-exec-review round r3-3)
recognition:
  decision: supersede
  by: keepsail-product-owner
  process: keepsail-owner-knowledge
  at: '2026-12-10T16:04:26.967898Z'
  change_id: 2026-12-09-runtime-store
  fields_digest: sha256:b3da7ea864dd06c30edb6e773ce5c475025029f4a5c8be8ff49b91ea33b47f6a
  human_authorization:
    by: keepsail-product-owner
    at: '2026-12-10T16:04:26.967898Z'
    statement: interactive confirmation 'recognize 2' of supersede for d-events-per-change-append-only-v2
      (applies_to, authority, status, superseded_by, supersedes, text_hash), d-events-per-change-append-only
      (status, superseded_by)
---
Change lifecycle events are append-only; each Change's own log is the source of truth for that Change, and its state is derived.

```review
The Event dataclass is frozen. Each Change's events live in that Change's own log
(.harness/changes/<change-id>/events.jsonl), which is append-only: events are appended and never
edited, reordered or truncated in place. For each Change's lifecycle state and its own trace,
including that Change's own knowledge process events (deliveries, statements, challenges,
acquisitions, conclusions), its log stays the source of truth, and state is a deterministic fold
over it (the same log lines always give the same state), never persisted as the authority.
Reading or writing one Change reads only that Change's log. The former single log
.harness/events.jsonl is left untouched as history and is read only once, for the switch
decision. Long-lived product knowledge is not lifecycle state: it lives in the Git-resident
knowledge records (see d-knowledge-records), not in these per-checkout logs. On any change to
the Event model or the event writer, confirm no path mutates/truncates an existing event and that
lifecycle state remains log-derived. Still holds -> `keepsail knowledge reconcile <change>
d-events-per-change-append-only --reason ...` in the Change that modified the anchored code;
broken -> do not reconcile: stop and ask the owner to revise or retire this record.
```
