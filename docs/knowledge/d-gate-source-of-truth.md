---
id: d-gate-source-of-truth
status: proposed
authority: constraint
applies_to:
  paths:
  - src/keepsail/core/state_snapshot.py
  - src/keepsail/daemon/hook_entry.py
source:
- 'owner decisions 2026-12-08 on issue #179 (first filed in ccca3f1)'
- 're-filed on 2026-12-15 with its original text only so that the owner can reject
  it: the branch that held it was replaced'
proposed:
  change: 2026-12-08-gate-source-of-truth
  at: '2026-12-15T15:58:48.551624Z'
---
The PreToolUse edit gate decides whether there is a Change, and that Change's state, from each Change's own log (the source of truth). A derived view (state.yaml, summary.json) is used only after it is verified against the log; its absence, unreadability, version mismatch, staleness or a missing entry never yields 'no Change', and unknown extra keys in an entry are ignored. When a Change's log or .harness/changes cannot be read, or deciding raises, product edits are blocked (the Change's scratch area stays allowed). A human bypass that cannot be recorded in the Change's log is disclosed to the hook caller, never silently dropped or redirected. On any change to core/state_snapshot.py or the hook decision path, confirm unknown stays distinct from none.
