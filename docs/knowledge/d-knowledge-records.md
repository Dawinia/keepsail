---
id: d-knowledge-records
status: ratified
ratified_by: keepsail-product-owner
ratified_at: '2026-12-01T09:40:30.197132Z'
supersedes: d-decision-records
ratified_text_hash: sha256:c310c69614bb7364dccc7d914a24d7127f8602d1f3394a4dcb43147586290817
last_reconciled_by: agent:claude-code
last_reconciled_at: '2026-12-01T13:30:50.185857Z'
last_reconcile_kind: self
last_reconcile_justification: core/decisions.py now accepts the reject recognition
  decision and an optional recognition.change_id (the governing Change). One file
  per record, the four-state lifecycle and the field set are unchanged; authority
  still changes only through a recognition by a policy-named issuer, enforced at the
  merge gate in core/knowledge_records.py.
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
  fields_digest: sha256:972f7e140b228b326792df34ee43e8471f30ea83cf12273617eb7934bdf2f542
  human_authorization:
    by: keepsail-product-owner
    at: '2026-12-01T09:40:30.197132Z'
    statement: interactive confirmation 'recognize 4' of ratify for d-knowledge-records
      (applies_to, authority, status, superseded_by, supersedes, text_hash), d-events-append-only
      (applies_to, authority, status, superseded_by, supersedes, text_hash), d-dangling-check
      (applies_to, authority, status, superseded_by, supersedes, text_hash), d-keepsail-pitfall-is-proposed-decision
      (applies_to, authority, status, superseded_by, supersedes, text_hash)
reconciled_anchors:
  src/keepsail/core/decisions.py: sha256:6241167e95abe74d25ff6bcac2fb9177dcbcfe819750a920f7cbb1d4bc7773f0
---
Knowledge records are one file per record in the configured records directory (default docs/knowledge/), with a four-state lifecycle, and only recognized issuers change their authority.

```review
Knowledge is stored one file per record at <records_dir>/<id>.md (default docs/knowledge/,
configurable in .harness/knowledge.yaml), with a four-state lifecycle (proposed -> ratified ->
superseded / retired) and the authority, applies_to, source and recognition fields. The loader
in core/decisions.py enforces this shape; there is no multi-record file and no fifth state.
A record leaves proposed, is superseded or is retired only through a recognition by an issuer
or process named in the trusted .harness/knowledge-recognition.yaml; writing a rule into a
record does not recognize it, and changing or ending an effective constraint needs a person's
authorization. On any change to core/decisions.py, confirm the one-file-per-record model, the
four-state lifecycle and the recognition requirement are preserved. Still holds ->
`decision reconcile d-knowledge-records`; broken -> `decision betray d-knowledge-records` with a
justification.
```
