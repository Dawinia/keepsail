---
schema_version: knowledge-signal/v1
record: d-events-per-change-append-only-v2
kind: doubt
change: 2026-12-08-gate-source-of-truth
raised_at: '2026-12-15T14:43:31.762248Z'
text_hash: sha256:e8eec48aa5cef1b4f13946d11f0c1955069cfa9708cec45d5babd8f234ac75c2
authority: constraint
ref: doubt-d-events-per-change-append-only-v2-ev_01M9X2H6TQK9RHCYRMQATSBQPV
---
All obligations still hold. The exception for repairing a missing or unreadable index (.harness/state.yaml) is no longer used: #179 removed state.yaml and its repair, so a command about one Change reads only that Change's log. The sentence can be dropped at the next revision.
