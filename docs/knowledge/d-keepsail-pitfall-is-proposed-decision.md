---
id: d-keepsail-pitfall-is-proposed-decision
status: ratified
ratified_by: keepsail-product-owner
ratified_at: '2026-12-01T09:40:30.197132Z'
supersedes: d-pitfall-is-proposed-decision
ratified_text_hash: sha256:bdddf2753dfdaf8cf0cc9ef25fe59b8227a1fdcba4c7bc910d534061b78060c7
last_reconciled_by: agent:claude-code
last_reconciled_at: '2026-12-01T12:11:39.614684Z'
last_reconcile_kind: self
last_reconcile_justification: decision_check.py still builds the ratified set from
  status == ratified only, so a proposed record stays absent from every verdict and
  free to file; the sentinel still sits on that comprehension. The other changes are
  the anchor keyword and the configured records directory.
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
  fields_digest: sha256:b0946a22642830f3f5e5e6c7d53c73ad5ec17491ec970eacc50702d462faebfa
  human_authorization:
    by: keepsail-product-owner
    at: '2026-12-01T09:40:30.197132Z'
    statement: interactive confirmation 'recognize 4' of ratify for d-knowledge-records
      (applies_to, authority, status, superseded_by, supersedes, text_hash), d-events-append-only
      (applies_to, authority, status, superseded_by, supersedes, text_hash), d-dangling-check
      (applies_to, authority, status, superseded_by, supersedes, text_hash), d-keepsail-pitfall-is-proposed-decision
      (applies_to, authority, status, superseded_by, supersedes, text_hash)
reconciled_anchors:
  src/keepsail/core/decision_check.py: sha256:8b4876bf0ebc87e0e8e3749684c8d8582d7c243c06a34e4aef86e1d6d43ea30a
---
Negative knowledge is recorded as a proposed decision record; Keepsail grows no parallel pitfall corpus.

"Don't do this / here be dragons / doing X also requires Y" is recorded with
`knowledge new`, which creates a `status: proposed` record. That state is the vessel:
filing one is free — it is absent from the `ratified` set comprehension in
`core/decision_check.py` that drives every verdict, and it stays out of the tier
tally — and unlike a note it has an exit: recognition by a recognized issuer once the rule can be stated,
`retire` once it stops being true. There is no parallel pitfall directory, no pitfall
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
`core/decision_check.py` excludes it, and that set is what drives dangling-down,
the effective-ratified set, and the tier-2 suspect and unreconciled loops.

On any change to `core/decision_check.py`, confirm a proposed record is still absent from
that set and therefore still free to file. If it is not, this decision has become advice
that breaks CI, which is worse than no advice. Confirm too that the anchor sentinel still
sits on that set comprehension and not on the body-hash integrity filter below it — the
latter is redundant for a proposed record, so a sentinel there would point a re-reviewer
at a line carrying no invariant.

Note what this criterion does *not* claim: a proposed record can still fail CI if someone
anchors it, because dangling-up is computed against the ratified set. Filing is free;
anchoring is not.

Still holds -> `decision reconcile d-keepsail-pitfall-is-proposed-decision`; broken ->
`decision betray d-keepsail-pitfall-is-proposed-decision` with a justification.
```
