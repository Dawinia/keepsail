---
change: 2026-12-09-workflow-pr-slug
stage: plan
---

# Resolve bundled workflow Change slugs from PR metadata

Issue #148. In a temporary repository using the installed template, the
on-merge step selected branch `feature/x` instead of the PR metadata slug
`2026-01-01-x`. The real CLI rejected the branch as an invalid slug. Only the
GitHub query response was stubbed. This Change ports the fix onto the current
per-Change logs and v4 attestation baseline.

## Commitments

- **PR-METADATA** — Use the strict metadata parser for a read-only PR slug
  lookup. When opening a PR with absent metadata or an empty placeholder,
  bootstrap from one distinct valid `change:` on eligible changed plans at
  the exact PR head, using configured plan paths. Fail on invalid or ambiguous
  input. Pass the result explicitly to the existing decorator.
- **PR-CHECKS** — On opening, wait for decoration before validation and
  verification. Surface a failed decoration in the required jobs. On later PR
  events, run both checks from existing metadata. Give verification the PR
  number, read permission, and token for `verify --pr`.
- **MERGE-LOOKUP** — For the template's existing push target, select the
  unique merged PR matching the push's commit and target branch. A clean
  no-match result skips the merge handler. API errors, ambiguous matches, and
  invalid PR metadata fail before the handler. Pass the PR's slug explicitly
  and preserve the standalone merge command and event ownership (#146).
- **REGRESSION** — Cover different branch and slug values, first-open
  bootstrap, invalid or conflicting inputs, sequencing and permissions, and
  zero, one, multiple, or failed merge queries. Update the getting-started
  guide and generate the current CLI reference. Preserve current per-Change
  event paths and v4 attestation workflow behavior. Deliver using current CI
  conclusions and a review of the frozen implementation.

## Scope

- `src/keepsail/templates/keepsail_workflow.yml`
- `src/keepsail/cli/pr.py`
- `tests/integration/cli/test_pr_resolve_slug.py`
- `tests/unit/templates/test_keepsail_workflow.py`
- `docs/getting-started.md`
- `docs/cli-reference.md`
- `scripts/gen_cli_reference.py`
- This plan artifact

The repository's own workflows, required checks, recognition policy, and
merge lifecycle remain outside the scope.
