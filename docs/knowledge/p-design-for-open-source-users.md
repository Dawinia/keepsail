---
id: p-design-for-open-source-users
status: ratified
ratified_by: keepsail-product-owner
ratified_at: '2026-12-04T09:30:27.277298Z'
ratified_text_hash: sha256:a6f7f97904ae191e1cae765f62008a5bba0b2e6bdf6ecd4700e38d08b21eccc7
authority: constraint
applies_to:
  global: true
source:
- 'owner, 2026-11-27 (issue #143 discussion): do not design the product around how
  this repository itself is used; keepsail is open source'
- 'owner, 2026-12-01 (docs/plans/2026-12-01-git-resident-knowledge.md, decision 12):
  only this project uses keepsail today, so renames need no user migration, but design
  for other open-source users'
- docs/plans/2026-12-04-first-knowledge-recognition.md (owner decisions of 2026-12-04)
recognition:
  decision: ratify
  by: keepsail-product-owner
  process: keepsail-owner-knowledge
  at: '2026-12-04T09:30:27.277298Z'
  change_id: 2026-12-04-first-knowledge-recognition
  fields_digest: sha256:a480e264ea3de252f2be3aa11ede6e8cb74c5173b4baa8475b11587f63438b2d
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
Keepsail is open source: design the product for its users' workflows, not for this repository's own habits.

This repository is one user of keepsail. A product rule, default or mechanism must not be justified
only by how this repository happens to work: one owner, a branch named main, one machine, Claude
Code and Codex, docs/knowledge as the records directory. Keep such things configured or resolved
(trusted-base resolution, a configurable records directory, policy-named issuers and processes,
harness-neutral CLI output), and consider existing ADR directories, teams with several recognizers,
other branch models and other agent harnesses. This repository's own conventions belong in its
knowledge records and configuration, not in keepsail code.

This does not ask for compatibility layers for formats only this repository has used: while it is
the only user (owner, 2026-12-01), renames and format changes need no user migration. Re-check that
once other users exist.
