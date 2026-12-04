---
id: d-keepsail-pitfall-is-proposed-decision
status: ratified
ratified_by: keepsail-product-owner
ratified_at: '2026-12-04T09:30:27.277298Z'
supersedes: d-pitfall-is-proposed-decision
ratified_text_hash: sha256:f98064ba89eb86152abc49a7d3dbdb474d0c3b97a0629b3e033aab931021532a
authority: constraint
applies_to:
  global: true
source:
- docs/plans/2026-12-01-git-resident-knowledge.md (owner decisions of 2026-12-01)
- re-reviewed by value in docs/plans/2026-12-04-first-knowledge-recognition.md (owner
  decisions of 2026-12-04)
recognition:
  decision: ratify
  by: keepsail-product-owner
  process: keepsail-owner-knowledge
  at: '2026-12-04T09:30:27.277298Z'
  change_id: 2026-12-04-first-knowledge-recognition
  fields_digest: sha256:298d85356d3f48c7ee760436d2a9bc6d08dc52d2c5e3c3bcb9bcb8fdfc645f57
  human_authorization:
    by: keepsail-product-owner
    at: '2026-12-04T09:30:27.277298Z'
    statement: interactive confirmation 'recognize 8' of ratify for d-dangling-check
      (text_hash), d-events-append-only (text_hash), d-keepsail-core-is-base (no field
      change), d-keepsail-pitfall-is-proposed-decision (text_hash), p-owner-env-not-adversary
      (applies_to, authority, status, superseded_by, supersedes, text_hash), p-design-for-open-source-users
      (applies_to, authority, status, superseded_by, supersedes, text_hash), p-reuse-settled-results
      (applies_to, authority, status, superseded_by, supersedes, text_hash), p-delete-axiom-violations
      (applies_to, authority, status, superseded_by, supersedes, text_hash)
---
Negative knowledge is recorded as a proposed decision record; Keepsail grows no parallel pitfall corpus.

"Don't do this / here be dragons / doing X also requires Y" is recorded with
`knowledge new`, which creates a `status: proposed` record. That state is the vessel:
filing one is free — it is absent from the `ratified` set comprehension in
`core/decision_check.py` that drives every verdict, and it stays out of the tier
tally — and unlike a note it has an exit: recognition by a recognized issuer once the rule can be stated,
rejection (`--decision reject`, which leaves it `retired`) once it stops being true. There is no parallel pitfall directory, no pitfall
record type, and no hand-maintained maturity labels or usage counters.

**Filing is free; anchoring is not.** `dangling_up` is computed against the ratified set,
so a `@knowledge:` sentinel naming a proposed id is a dangling-up reference and a hard CI
failure. Do not anchor a record until it is ratified. The unqualified form of the claim
above — "a proposed record cannot fail CI" — is false, and stating it that way sends an
agent that files a trap and then anchors it at the site it describes, which is standing
practice here, into a failure the guidance called impossible.

The field evidence is why: standalone lessons-learned repositories have a documented
failure record (NASA LLIS, OIG IG-12-012), while every surviving form imposes an entry
condition — an executable detector (Clippy), a subject stable enough not to move
(PostgreSQL's "Don't Do This"), or a named replacement (AntiPatterns). A decision
record can carry all three and adds two they lack: a lifecycle that retires it, and
anchors that mark it suspect when the code it describes changes.

**Ceilings, recorded deliberately.**

(a) *The mechanism ceiling.* This record cannot be armed with a check, and that is a
property of the tooling rather than a shortfall here. A `counterexample` can only
*add* a file, so a check can only ever assert "no file contains or creates X". The
invariant that actually matters — that a `proposed` record does not gate — is
behavioural, cannot be bite-tested by adding a file, and an un-bite-tested check is
exactly what `ratify` refuses. Hence tier-2, whose anchor catches the failure a check
could not.

(b) *`core/decisions.py` is deliberately un-anchored.* It holds the four-state
lifecycle and the `decision_tier` ladder, but it is already anchored by
`d-knowledge-records`, whose subject *is* that shape. A second anchor on the same file
would spend reconcile budget without raising a signal the first one does not.

(c) *`cli/knowledge.py` is deliberately un-anchored.* Its `recognize` accepts `proposed`
(the exit path out of proposed), which is a genuine precondition, but the file churns
for unrelated reasons and anchoring it would spend the reconcile budget on noise.

```review
Negative knowledge is recorded as a proposed decision record; there is no parallel
pitfall directory, no pitfall record type, no hand-maintained usage metadata. The
load-bearing precondition is that filing one is free: the `ratified` set comprehension in
`core/decision_check.py` excludes it, and that set is what drives dangling-down and
the effective-ratified set; only ratified records carry a reconcile obligation
(`core/reconcile.py`).

On any change to `core/decision_check.py`, confirm a proposed record is still absent from
that set and therefore still free to file. If it is not, this decision has become advice
that breaks CI, which is worse than no advice. Confirm too that the anchor sentinel still
sits on that set comprehension and not on the body-hash integrity filter below it — the
latter is redundant for a proposed record, so a sentinel there would point a re-reviewer
at a line carrying no invariant.

Note what this criterion does *not* claim: a proposed record can still fail CI if someone
anchors it, because dangling-up is computed against the ratified set. Filing is free;
anchoring is not.

Still holds -> `keepsail knowledge reconcile <change> d-keepsail-pitfall-is-proposed-decision --reason ...` in the Change that
modified the anchored code; broken -> do not reconcile: stop and ask the owner to revise or
retire this record.
```
