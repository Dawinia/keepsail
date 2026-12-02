---
id: d-events-append-only
status: ratified
ratified_by: keepsail-product-owner
ratified_at: '2026-12-01T09:40:30.197132Z'
ratified_text_hash: sha256:e9f5f9a193b36dc22a38fad74c75265d0d53c20d28f371600b0751bea00d4b13
last_reconciled_by: agent:claude-code
last_reconciled_at: '2026-12-01T12:11:35.374473Z'
last_reconcile_kind: self
last_reconcile_justification: events.py only registers the new per-Change knowledge
  event types and moves the retired ledger-wide types to a historical set that is
  never written; writer.py and completion_transaction.py change only the anchor keyword.
  No path edits, reorders or truncates an existing event, and lifecycle state remains
  a fold over the log.
authority: constraint
applies_to:
  global: true
source:
- docs/plans/2026-12-01-git-resident-knowledge.md (owner decisions of 2026-12-01)
recognition:
  decision: ratify
  by: keepsail-product-owner
  process: keepsail-owner-knowledge
  at: '2026-12-01T09:40:30.197132Z'
  fields_digest: sha256:5a9c1609b59d29cf082a33ca29864abd3341a27534d9c151e00c7532fe52788c
  human_authorization:
    by: keepsail-product-owner
    at: '2026-12-01T09:40:30.197132Z'
    statement: interactive confirmation 'recognize 4' of ratify for d-knowledge-records
      (applies_to, authority, status, superseded_by, supersedes, text_hash), d-events-append-only
      (applies_to, authority, status, superseded_by, supersedes, text_hash), d-dangling-check
      (applies_to, authority, status, superseded_by, supersedes, text_hash), d-keepsail-pitfall-is-proposed-decision
      (applies_to, authority, status, superseded_by, supersedes, text_hash)
reconciled_anchors:
  src/keepsail/core/completion_transaction.py: sha256:e9a52c140df092849466eed8702ab0ee7657dc06fab745fa23b6b396f5c992be
  src/keepsail/core/events.py: sha256:c8050e3e7c980c9dccadd32fb28cea1ec45226933695e9b54704466c6a2a7cbd
  src/keepsail/core/writer.py: sha256:b9d01a9905eefbf98fba1c145ff057f92a434d4e2ce482ca85492efd79fe577b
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
remains log-derived. Still holds -> `decision reconcile d-events-append-only`; broken ->
`decision betray d-events-append-only` with a justification.
```
