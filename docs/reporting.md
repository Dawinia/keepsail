# Report semantics after plan-authority cutover

`keepsail report` reads the existing ledger and gate-block telemetry. It
does not execute reviewers or modify history. `--brief` carries the same limits;
`--json` exposes per-record details in `cost_breakdown`. For current approval
applicability, use `status` and attestation, not aggregate report counts.

## Review observations

| Field | Meaning |
|---|---|
| `external_conclusions_imported` | Distinct new evidence IDs imported, including superseded/historical evidence. |
| `external_approvals`, `external_rejections` | Explicit decisions in those new evidence records; not counts of currently applicable approvals. |
| `review_invocations_total` | Unknown (`null`); these event formats do not establish actual invocation counts. |

Each external row retains process/version, issuer, subject, evidence ID,
`supersedes` and `historical_only`. The report reads the recorded decision; it
does not revalidate approval applicability.

The report has no figures for the retired review rounds. No current command writes
their records (round, run, authorization and budget events, findings on a
`code_review_failed` event, a `skipped` mark on an approval). If a log holds such
records, the report's numbers for it are not guaranteed; `keepsail event log` still
lists the events.

Event replay is deduplicated by Change/event ID before applying date bounds, and
repeated external imports by Change/evidence ID. A record without an evidence ID falls
back to its event ID rather than merging with unrelated records.

Usage is included only when recorded inside the window. Replaying an old import
inside a later window does not move its original observation date.
The event ledger itself is never normalized or rewritten.

## Usage and cost coverage

`review_records_total` counts distinct external evidence records in the window.
`review_records_with_usage` and `review_records_with_reported_cost` are the coverage
numerators. An external evidence record is not a reviewer run.

`review_tokens` and `review_reported_cost_usd` are recorded subtotals. No data is
`null`/unknown, while an explicitly recorded zero is zero. Missing records are not
free. A full record coverage ratio still does not prove all token components, all
invocations or total billing were captured.

Only the optional top-level `usage` and `reported_cost_usd` of an evidence record
are counted; opaque `original_evidence` prose and nested provider blobs are not
searched. The evidence producer is responsible for stating what its subtotal covers.
An explicit nonnegative integer `total_tokens` takes precedence. Otherwise sum
recorded `input_tokens`, `output_tokens`, `cache_read_input_tokens` and
`cache_creation_input_tokens`. These component-only sums are labelled by
`review_component_subtotals`; missing components remain unknown. Cached-input and
reasoning-output subset fields are not added again. Negative, boolean, nonfinite
or nonnumeric money/token values are excluded. No model-price conversion is made.

Coding-agent costs and unrecorded external executions are outside coverage. Neither
`0/0` nor a zero subtotal proves there were no attempts or no costs.

## Guardrail limits

Gate-held targets are deduplicated by Change/file/state, a conservative floor.
Verify and CI failures are not independent defect findings, and the report does not
parse findings out of review prose. These partial observations neither measure total
validation value nor support a total-value score or a claim that keepsail did nothing.

The optional `scope-vs-plan-final` verification sensor still compares the files
changed on this branch with the initial `scope.files` estimate, by exact path. It
compares with the trusted base keepsail resolves (the remote's default branch, else
`origin/main`, else a local `main`) and names it in its output; a pull request may
target another branch. Its advisory difference is shown as `warning` and is not an
approval or attestation verdict; recorded check conclusions keep it as `fail`. Within-approval additions update assessment and
actual coverage; the new-contract completion/attestation checks those separately.

For recognized external approvals, final attestation coverage uses the validated
actual implementation manifest. Historical lifecycles retain their initial-scope
rule. Exact code/verification subjects, retained recognized approvals and full
changed-path coverage remain required.

Attestation review disclosures classify referenced imported conclusions as
`external-evidence`, reporting process id/version, issuer, subject, evidence id and
importer separately. The importer actor is not the external reviewer. These are
recorded provenance claims, not verified identity or proof of independence. Legacy
identity-based classifications and skipped-review disclosures remain unchanged.
