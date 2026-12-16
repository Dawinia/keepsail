---
id: d-events-per-change-archived
status: retired
authority: constraint
applies_to:
  global: true
source:
- plan revision 10 of 2026-12-08-gate-source-of-truth (first filed in b9f8a55)
- 're-filed on 2026-12-15 with its original text only so that the owner can reject
  it: the branch that held it was replaced'
recognition:
  decision: reject
  by: keepsail-product-owner
  process: keepsail-owner-knowledge
  at: '2026-12-15T16:14:18.165575Z'
  change_id: 2026-12-08-gate-source-of-truth
  fields_digest: sha256:1a6342cf0b1ef3c1958c13b5fc460ea8df07b8a9f489d5f9ec31ebf193e2523a
  human_authorization:
    by: keepsail-product-owner
    at: '2026-12-15T16:14:18.165575Z'
    statement: interactive confirmation 'recognize 2' of reject for d-gate-source-of-truth
      (applies_to, authority, status, superseded_by, supersedes, text_hash), d-events-per-change-archived
      (applies_to, authority, status, superseded_by, supersedes, text_hash)
proposed:
  change: 2026-12-08-gate-source-of-truth
  at: '2026-12-15T15:58:50.104853Z'
---
Change lifecycle events are append-only; each Change's own log is the source of truth for that Change, and its state is derived. A finished Change's whole directory is moved once, unchanged, to .harness/archive/<change-id>/.

```review
The Event dataclass is frozen. Each Change's events live in that Change's own log, which is
append-only: events are appended and never edited, reordered or truncated in place. An unfinished
Change's log is .harness/changes/<change-id>/events.jsonl. When a Change has reached a terminal
state (ARCHIVED, ABANDONED), keepsail moves its whole directory -- log, summary and every other
file, contents unchanged -- to .harness/archive/<change-id>/ by one atomic rename; a move left
unfinished by an interruption is completed by the next command that touches that Change or lists
Changes. The move is the only relocation: it edits, reorders, drops or truncates no event, it
happens once per Change, and an append to that Change after the move goes to the archived log and
never re-creates .harness/changes/<change-id>/. For each Change's lifecycle state and its own
trace, including that Change's own knowledge process events (deliveries, statements, challenges,
acquisitions, conclusions), its log -- wherever it currently lives -- stays the source of truth,
and state is a deterministic fold over it (the same log lines always give the same state), never
persisted as the authority. Reading or writing one Change reads only that Change's log. The former
single log .harness/events.jsonl is left untouched as history and is read only once, for the
switch decision. Long-lived product knowledge is not lifecycle state: it lives in the Git-resident
knowledge records (see d-knowledge-records), not in these per-checkout logs. On any change to the
Event model, the event writer or the archive move, confirm no path mutates/truncates an existing
event, the move leaves the directory's contents byte-identical, and lifecycle state remains
log-derived. Still holds -> `keepsail knowledge reconcile <change>
d-events-per-change-archived --reason ...` in the Change that modified the anchored code; broken
-> do not reconcile: stop and ask the owner to revise or retire this record.
```
