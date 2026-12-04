---
id: p-owner-env-not-adversary
status: ratified
ratified_by: keepsail-product-owner
ratified_at: '2026-12-04T09:30:27.277298Z'
ratified_text_hash: sha256:463f1ebb900acd4ba9d274ce3c3c84d876819fdb72cabf8a98f1c6bd3d5be3a1
authority: constraint
applies_to:
  global: true
source:
- 'owner, 2026-11-27/28 (issue #143 discussion): users gain nothing by forging their
  own local history; the core is not policy management or anti-tamper'
- 'owner, 2026-11-27 (issue #159): the v1 transition guard blocked the owner, not
  the agent, from changing the recognized reviewer and required checks'
- docs/product-architecture.md (Responsibility and trust; Trace and guarantee boundaries)
- docs/plans/2026-12-04-first-knowledge-recognition.md (owner decisions of 2026-12-04;
  absorbs the proposed d-risk-boundary-owner-recorded)
recognition:
  decision: ratify
  by: keepsail-product-owner
  process: keepsail-owner-knowledge
  at: '2026-12-04T09:30:27.277298Z'
  change_id: 2026-12-04-first-knowledge-recognition
  fields_digest: sha256:b1e3b5bc2f9479f3306c7015dc58033c6ee25b9f3c579a669291cbf9c1c51f56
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
The local repository is the owner's own environment: keepsail constrains agents within the owner's commitments and does not defend against the owner forging their own history.

Do not add signatures, per-command cryptographic replay, activation chains or other anti-tamper
machinery whose purpose is to stop the owner, or a local process acting for the owner, from
rewriting local history. A user gains nothing by forging their own records, and whether history
reached the target branch through the gate is the host's branch protection and CI, a separate
evidence layer. Owner recognition is an explicit human act, not a cryptographic identity.

When the owner changes their own decisions -- recognition policy, required checks, the authority
of knowledge -- keepsail makes the change visible and records the owner's acceptance at the Change
that carries it (a declared plan commitment such as RISK-BOUNDARY with `keepsail policy accept`,
or an interactive `keepsail knowledge recognize`). It never prevents the owner from making it: a
mechanism that blocks the owner rather than an agent is a defect.

When a reviewer or a design argues from a threat model in which the owner forges local history,
check it against this record and the product architecture instead of adding machinery.
