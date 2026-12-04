---
id: d-knowledge-records
status: ratified
ratified_by: keepsail-product-owner
ratified_at: '2026-12-03T13:26:17.580753Z'
supersedes: d-decision-records
ratified_text_hash: sha256:96b65c4e98f635cf28dd941ea829d1b1d862ab357580b2985e3d3e074509ee8f
authority: constraint
applies_to:
  global: true
source:
- docs/plans/2026-12-01-git-resident-knowledge.md (owner decisions of 2026-12-01)
recognition:
  decision: ratify
  by: keepsail-product-owner
  process: keepsail-owner-knowledge
  at: '2026-12-03T13:26:17.580753Z'
  change_id: 2026-12-03-knowledge-use
  fields_digest: sha256:51137438cb9712071994c4075659c40da824fefc7e3af3e76eddd808d8392802
  human_authorization:
    by: keepsail-product-owner
    at: '2026-12-03T13:26:17.580753Z'
    statement: interactive confirmation 'recognize 9' of ratify for d-dangling-check
      (text_hash), d-events-append-only (text_hash), d-fixed-transition-matrix (text_hash),
      d-gate-governs-git-product (text_hash), d-keepsail-identity-resolution-order
      (text_hash), d-keepsail-pitfall-is-proposed-decision (text_hash), d-keepsail-single-gate-policy
      (text_hash), d-knowledge-records (text_hash), d-state-pure-fold (text_hash)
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
four-state lifecycle and the recognition requirement are preserved. Still holds -> `keepsail knowledge reconcile <change> d-knowledge-records --reason ...` in the Change that
modified the anchored code; broken -> do not reconcile: stop and ask the owner to revise or
retire this record.
```
