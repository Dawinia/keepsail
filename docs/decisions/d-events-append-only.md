---
id: d-events-append-only
status: ratified
ratified_by: dawinialo@163.com
ratified_at: '2026-06-26T09:45:08.963090Z'
ratified_text_hash: sha256:8db7275f6ea859c6e8ada8b4e77ec8a954024d45bffcc6a822ede1d62f69254b
last_reconciled_by: maintainer
last_reconciled_at: '2026-11-30T05:42:43.093015Z'
last_reconcile_kind: self
last_reconcile_justification: 'Plan 2026-11-30-seed-worktree-knowledge WRITE: events.py
  only registers knowledge_baseline_seeded as a known extension event type. No path
  edits, reorders or truncates an existing event; the seed is appended through the
  normal strict writer, and state remains a fold over the log.'
reconciled_anchors:
  src/keepsail/core/completion_transaction.py: sha256:f29f29265adeca0210bd7adc839d9abcbf10e131b7970aa4d027c2aee4883b70
  src/keepsail/core/events.py: sha256:6dab83a917e3b73c04f8d632b5c52cc1dc94fd0e0232ec69fe85758480efa865
  src/keepsail/core/writer.py: sha256:0994d70002d034e8785a257cba2f194dfbdf812e5a0fcbb673c499bc88a6de7d
---
Events are append-only; the log is the source of truth, state is derived.

```review
The Event dataclass is frozen and events.jsonl is append-only: events are appended
and never edited, reordered, or truncated in place; the log stays the single source
of truth and all state is a derived fold over it (see d-state-pure-fold), never
persisted as the authority. On any change to the Event model or the event writer,
confirm no path mutates/truncates an existing event and that state remains
log-derived. Still holds -> `decision reconcile d-events-append-only`; broken ->
`decision betray d-events-append-only` with a justification.
```
