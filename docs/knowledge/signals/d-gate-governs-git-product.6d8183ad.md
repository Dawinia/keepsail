---
schema_version: knowledge-signal/v1
record: d-gate-governs-git-product
kind: doubt
change: 2026-12-08-gate-source-of-truth
raised_at: '2026-12-15T14:43:33.332846Z'
text_hash: sha256:2788bc7a5ab8e875b13fe4175566319285cbfd1e5f843354c76880738ce7d418
authority: constraint
ref: doubt-d-gate-governs-git-product-ev_01M9X2H8CF7E7C4EKTC2WRM4PD
---
The rule still holds and no allowance reaches any of the four paths. One table cell is out of date: .harness/state.yaml is no longer the state the gate reads to decide (#179); the gate asks the Change records (keepsail.store.governing), and nothing reads state.yaml any more.
