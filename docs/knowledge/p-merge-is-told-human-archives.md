---
id: p-merge-is-told-human-archives
status: proposed
authority: constraint
applies_to:
  global: true
source:
- 'owner decision 2026-12-22 (#146, option b): detect the merge and tell; a human
  runs the command that archives; read commands write no event'
proposed:
  change: 2026-12-22-merged-change-hint
  at: '2026-12-22T08:46:51.860243Z'
---
When keepsail detects from fetched Git data that a Change was merged, commands that read (status, change resume, session starts, the edit gate) only say so and print the complete archive command. They write no event; the Change is archived only by a command a person runs.
