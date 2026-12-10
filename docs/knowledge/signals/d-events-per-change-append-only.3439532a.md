---
schema_version: knowledge-signal/v1
record: d-events-per-change-append-only
kind: doubt
change: 2026-12-09-runtime-store
raised_at: '2026-12-10T10:21:52.814770Z'
text_hash: sha256:ae53d974f691303b482cb18ecd64c2ed0b99b3d49702d915113c5789807fa6e3
authority: constraint
ref: doubt-d-events-per-change-append-only-ev_01M9FQJG58HQ0DKRF595YDVJ3W
---
The record says 'Reading or writing one Change reads only that Change's log'. On 2026-12-10 the owner decided (option A, Change 2026-12-09-runtime-store) that repairing a missing or unreadable state.yaml inside a one-Change command is a workspace-level cache repair: another Change's missing or stale summary is re-folded from that Change's own log, so the rebuilt index hides no unfinished Change from the gate (store/_index.py refresh repair branch; docs/implementation-architecture.md §10). The record text does not state this exception; the owner should revise it (e.g. 'except the workspace-level repair of a missing or unreadable index') or decide otherwise. The earlier reconcile in this Change (reconcile-d-events-per-change-append-only-ev_01M9FKFGW07FSMWVNPRA999XFX) predates the decision and its statement that repair reads no other log no longer describes the code.
