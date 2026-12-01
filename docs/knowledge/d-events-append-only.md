---
id: d-events-append-only
status: ratified
ratified_by: dawinialo@163.com
ratified_at: '2026-06-26T09:45:08.963090Z'
ratified_text_hash: sha256:8db7275f6ea859c6e8ada8b4e77ec8a954024d45bffcc6a822ede1d62f69254b
last_reconciled_by: dawinialo@163.com
last_reconciled_at: '2026-11-29T09:53:28.444062Z'
last_reconcile_kind: self
last_reconcile_justification: Validation uses an in-memory prefix and candidates under
  the existing writer lock. The event log remains the source of truth. Actual writes
  retain O_APPEND and fsync, and both journal recovery paths validate original bytes
  and append only the missing suffix.
authority: constraint
applies_to:
  global: true
source:
- docs/plans/2026-12-01-git-resident-knowledge.md (owner decisions of 2026-12-01)
recognition:
  decision: legacy-ratify
  note: ratified before Git-resident knowledge records; pending owner batch review
reconciled_anchors:
  src/keepsail/core/completion_transaction.py: sha256:f29f29265adeca0210bd7adc839d9abcbf10e131b7970aa4d027c2aee4883b70
  src/keepsail/core/events.py: sha256:58a6d6ff9a0d510d77976e8e9a998b0869c03b27ea44d9e47d73e6bb5126a1cc
  src/keepsail/core/writer.py: sha256:59a70e2a217d40a32c02a4e4d7492dfc58170061a608342ca086b596017d0a33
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
