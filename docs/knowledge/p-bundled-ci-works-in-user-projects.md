---
id: p-bundled-ci-works-in-user-projects
status: proposed
authority: constraint
applies_to:
  paths:
  - src/keepsail/templates
source:
- 'owner decisions 2026-12-22 (#146): delete on-merge, verification and other parts
  that are useless in a user''s project; pinned version, changeable in one place'
proposed:
  change: 2026-12-22-merged-change-hint
  at: '2026-12-22T08:46:52.741447Z'
---
The CI workflow keepsail ships contains only jobs that work in a fresh checkout of a user's own project: no Change log is there, the project is not keepsail and may not be a Python package. Every job installs a pinned keepsail set in one place in that file.
