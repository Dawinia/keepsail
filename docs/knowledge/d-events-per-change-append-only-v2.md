---
id: d-events-per-change-append-only-v2
status: proposed
authority: constraint
applies_to:
  global: true
source:
- 'owner decision 2026-12-10 (option A, Change 2026-12-09-runtime-store): index repair
  is a workspace-level cache repair; same behaviour as main (core/post_emit.py _refresh_all)'
- successor of d-events-per-change-append-only; signal docs/knowledge/signals/d-events-per-change-append-only.3439532a.md
proposed:
  change: 2026-12-09-runtime-store
  at: '2026-12-10T14:07:20.690610Z'
---
Change lifecycle events are append-only; each Change's own log is the source of truth for that Change, and its state is derived.

```review
The Event dataclass is frozen. Each Change's events live in that Change's own log
(.harness/changes/<change-id>/events.jsonl), which is append-only: events are appended and never
edited, reordered or truncated in place. For each Change's lifecycle state and its own trace,
including that Change's own knowledge process events (deliveries, statements, challenges,
acquisitions, conclusions), its log stays the source of truth, and state is a deterministic fold
over it (the same log lines always give the same state), never persisted as the authority.
Reading or writing one Change reads only that Change's log, except the workspace-level repair of
a missing or unreadable index (.harness/state.yaml): like a listing command, it re-folds every
other Change whose summary is missing or stale from that Change's own log, so the rebuilt index
hides no unfinished Change from the gate. The former single log .harness/events.jsonl is left
untouched as history and is read only for the switch decision and for `init`'s display of an
existing workspace's files. Long-lived product knowledge is not lifecycle state: it lives in the Git-resident
knowledge records (see d-knowledge-records), not in these per-checkout logs. On any change to
the Event model or the event writer, confirm no path mutates/truncates an existing event and that
lifecycle state remains log-derived. Still holds -> `keepsail knowledge reconcile <change>
d-events-per-change-append-only-v2 --reason ...` in the Change that modified the anchored code;
broken -> do not reconcile: stop and ask the owner to revise or retire this record.
```
