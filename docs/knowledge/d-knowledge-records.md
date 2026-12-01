---
id: d-knowledge-records
status: proposed
supersedes: d-decision-records
authority: constraint
applies_to:
  global: true
source:
- docs/plans/2026-12-01-git-resident-knowledge.md (owner decisions of 2026-12-01)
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
