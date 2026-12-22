---
id: p-bundled-ci-works-in-user-projects
status: retired
authority: constraint
applies_to:
  paths:
  - src/keepsail/templates
source:
- 'owner decisions 2026-12-22 (#146): delete on-merge, verification and other parts
  that are useless in a user''s project; pinned version, changeable in one place'
recognition:
  decision: reject
  by: keepsail-product-owner
  process: keepsail-owner-knowledge
  at: '2026-12-22T11:44:47.416421Z'
  change_id: 2026-12-22-merged-change-hint
  fields_digest: sha256:2a55f543d9d4d943e27950ca830fc92dbabbd0fa109bbe23c4915e685383675a
  human_authorization:
    by: keepsail-product-owner
    at: '2026-12-22T11:44:47.416421Z'
    statement: interactive confirmation 'recognize 2' of reject for p-merge-is-told-human-archives
      (applies_to, authority, status, superseded_by, supersedes, text_hash), p-bundled-ci-works-in-user-projects
      (applies_to, authority, status, superseded_by, supersedes, text_hash)
proposed:
  change: 2026-12-22-merged-change-hint
  at: '2026-12-22T08:46:52.741447Z'
---
The CI workflow keepsail ships contains only jobs that work in a fresh checkout of a user's own project: no Change log is there, the project is not keepsail and may not be a Python package. Every job installs a pinned keepsail set in one place in that file.
