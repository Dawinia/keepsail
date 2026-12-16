---
schema_version: knowledge-signal/v1
record: d-gate-governs-git-product
kind: doubt
change: 2026-12-08-gate-source-of-truth
raised_at: '2026-12-15T15:58:54.844899Z'
text_hash: sha256:2788bc7a5ab8e875b13fe4175566319285cbfd1e5f843354c76880738ce7d418
authority: constraint
ref: doubt-d-gate-governs-git-product-ev_01M9B9J87AT7M6CSXHRYBNTA8Z
---
Its table describes .harness/state.yaml as 'the state the gate reads to decide'. Since #179 (plan revision 10) the gate no longer reads state.yaml: it lists .harness/changes/ and reads each Change's summary/log. The normative rule (no allowance reaches the four literals, compared after canonical_relpath) still holds and state.yaml stays unreachable; only that descriptive cell is outdated. Raised by code review round 4 (codex-code-f4eb929f74a0-bd0758c-20261209). Owner to decide whether to revise the text.
