---
id: p-record-only-repo-content-and-assigned-ids
status: ratified
ratified_by: keepsail-product-owner
ratified_at: '2026-12-21T07:29:05.614026Z'
ratified_text_hash: sha256:061cbf7b16eda401e89ccd4e5fe446b46d666b4431ac04a5b740ea111f3750e0
authority: constraint
applies_to:
  global: true
source:
- owner ruling 2026-12-20 in Change 2026-12-20-checks-import-allowlist (#186), after
  plan review round 2
recognition:
  decision: ratify
  by: keepsail-product-owner
  process: keepsail-owner-knowledge
  at: '2026-12-21T07:29:05.614026Z'
  change_id: 2026-12-21-record-lines-lf-only
  fields_digest: sha256:52e2d13800bb1ff41008093e2cef4308968b7f8d47095c9e6ab989ba9b2ba706
  human_authorization:
    by: keepsail-product-owner
    at: '2026-12-21T07:29:05.614026Z'
    statement: interactive confirmation 'recognize 1' of ratify for p-record-only-repo-content-and-assigned-ids
      (status)
proposed:
  change: 2026-12-20-checks-import-allowlist
  at: '2026-12-19T17:36:12.474608Z'
---
A committed delivery record holds only the repository's own committed content and identifiers or digests assigned by keepsail or the host; nothing else a host or the local machine attaches is recorded.

```review
Delivery records are committed to the repository and may be public. Every recorded value comes from
one of three sources: (1) the repository's own committed content (paths relative to the repository,
names and paths in its committed configuration, commit ids, the repository identifier); (2) identifiers,
enumerations and digests assigned by keepsail or by the host (run ids, statuses, run page URLs,
hashes); (3) everything else the host or the local machine attaches (author, committer and actor
data, producer-supplied URLs, refs, machine-local paths, account names, emails). Only (1) and (2)
are recorded; (3) never reaches a Change log that feeds a delivery record. The boundary is drawn by
source, not by searching values for emails: fields a host adds later fall under (3). What committed
repository content says is the repository author's responsibility, like Git author data.
```
