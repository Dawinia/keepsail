---
id: p-merge-is-told-human-archives
status: retired
authority: constraint
applies_to:
  global: true
source:
- 'owner decision 2026-12-22 (#146, option b): detect the merge and tell; a human
  runs the command that archives; read commands write no event'
recognition:
  decision: reject
  by: keepsail-product-owner
  process: keepsail-owner-knowledge
  at: '2026-12-22T11:44:47.416421Z'
  change_id: 2026-12-22-merged-change-hint
  fields_digest: sha256:ac8bbe3acdb66bf58b4e5ec39590e1b5a2a3bc85d0e252c4b5469b4a8b1f5e1e
  human_authorization:
    by: keepsail-product-owner
    at: '2026-12-22T11:44:47.416421Z'
    statement: interactive confirmation 'recognize 2' of reject for p-merge-is-told-human-archives
      (applies_to, authority, status, superseded_by, supersedes, text_hash), p-bundled-ci-works-in-user-projects
      (applies_to, authority, status, superseded_by, supersedes, text_hash)
proposed:
  change: 2026-12-22-merged-change-hint
  at: '2026-12-22T08:46:51.860243Z'
---
When keepsail detects from fetched Git data that a Change was merged, commands that read (status, change resume, session starts, the edit gate) only say so and print the complete archive command. They write no event; the Change is archived only by a command a person runs.
