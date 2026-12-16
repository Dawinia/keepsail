---
id: p-delete-axiom-violations
status: ratified
ratified_by: keepsail-product-owner
ratified_at: '2026-12-04T09:30:27.277298Z'
ratified_text_hash: sha256:3abf5b4578cd1cca75d5310cd0a109af88bbcedd1cd6a415bdd135cb537680c2
authority: guidance
applies_to:
  global: true
source:
- "owner, 2026-12-04 (task for this Change): \u660E\u663E\u4E0D\u7B26\u5408\u4EA7\u54C1\
  \u516C\u7406\u7684\u903B\u8F91\u76F4\u63A5\u5220\u9664\uFF0C\u4E0D\u6253\u8865\u4E01\
  \ (logic that plainly contradicts the product axioms is deleted, not patched)"
- docs/plans/2026-12-04-first-knowledge-recognition.md (owner decisions of 2026-12-04)
recognition:
  decision: ratify
  by: keepsail-product-owner
  process: keepsail-owner-knowledge
  at: '2026-12-04T09:30:27.277298Z'
  change_id: 2026-12-04-first-knowledge-recognition
  fields_digest: sha256:9decdc11b3c415b697a3e15b2f0f0618553d637fbc41cfedb1ecd005b5935ae3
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
Logic that plainly contradicts the product axioms is deleted, not patched.

When existing code or a mechanism plainly contradicts docs/product-architecture.md or
docs/product-foundations.md, the Change that finds it removes it rather than adding exceptions,
flags or compatibility paths around it, and states the removal in its plan. "Plainly" means the
contradiction can be stated against a named foundation or confirmed choice, not merely that a
simpler design exists. If the removal changes an owner commitment, the recognition policy, a trust
boundary or a required check, it is the owner's decision: stop and ask.
