# Knowledge records and delivery

This is the CLI surface of the [product architecture](product-architecture.md) for
long-lived product knowledge: how knowledge is recorded, recognized, delivered to a
Change, traced, and checked at the merge gate. An unchecked effective constraint is
still binding. Knowledge recognition and work authorization remain separate.

## Where knowledge lives

Long-lived knowledge is a set of **records in Git**, one file per record under the
records directory (default `docs/knowledge/`; configurable in `.harness/knowledge.yaml`):

```yaml
version: knowledge-config/v1
records_dir: docs/knowledge
```

Choose another directory when `docs/knowledge/` is already used for something else
(for example architecture decision records in another format).

A record is Markdown with YAML frontmatter:

```yaml
---
id: database-choice
status: ratified            # proposed | ratified | superseded | retired
authority: constraint       # constraint | guidance
applies_to:
  global: true              # or: paths: [src/db, migrations]
source:
- "owner, 2026-12-01: use PostgreSQL for persistence"
recognition:
  decision: ratify
  by: authorized-owner
  process: owner-selected-process
  at: '2026-12-01T09:40:30Z'
  fields_digest: sha256:...
  human_authorization: {by: authorized-owner, at: '...', statement: '...'}
ratified_text_hash: sha256:...
---
Persist with PostgreSQL.
```

- `status` is the lifecycle: a `proposed` record is a candidate with no authority;
  `ratified` binds later work; `superseded` and `retired` keep their file and history.
- `authority`: a constraint must be respected; guidance is supplied but not adopting
  it is not a violation.
- `applies_to`: global, or POSIX relative segment prefixes (`src/db` matches
  `src/db/x`, not `src/db2`; no globs). Source-code `@knowledge:<id>` anchors are for
  conformance checks only; they never change what a record applies to.
- `source` is required for every record recognized with `keepsail knowledge recognize`.
- The body text is hash-locked once ratified.
- `revisit` (`{after: YYYY-MM-DD, when: "<condition>"}`) and `proposed` (`{change, at}`, written by
  `knowledge new`) are optional and, like `source`, not authority fields: editing them needs no
  recognition and does not make a delivery stale.

Because records live in Git, every checkout, worktree, clone and CI job sees the same
knowledge at the same commit. A recognized change takes effect for **other** Changes when
the Change that carries it merges into the trusted base; before that it applies only to
its own Change.

## Recognition

Only an issuer or process named by the trusted base's
`.harness/knowledge-recognition.yaml` can make a record effective, change it, supersede
it or retire it. Agents only propose candidates:

```
keepsail knowledge new <id> --text "..." --authority constraint --global --source "..."
```

A person (or a recognized process) recognizes one or several records at once:

```
keepsail knowledge recognize <id>... --decision ratify|supersede|retire|reject \
    --by <issuer> --process <process-id> --change <governing-change> \
    [--superseded-by <id>] [--evidence -]
```

- Without `--evidence`, the command needs an interactive terminal: it shows the records
  and their changed fields and the person types a confirmation phrase. That
  confirmation is recorded as `human_authorization`. This is an explicit human action,
  not an identity proof.
- With `--evidence`, a recognized process's conclusion is recorded instead: a
  `knowledge-evidence/v1` object of kind `recognition` whose `subject_id` is
  `knowledge-records:<sorted ids>`, with the same decision, issuer and process, validated
  like any other conclusion. A team can register, for example, its pull-request approval
  of the records directory as a process.
- `--change` names the Change that carries the recognition (`recognition.change_id`).
  A record version that is not yet in the trusted base binds only that Change; every other
  Change keeps the base version until the carrying Change merges, and the merge gate
  rejects a Change that carries a record recognized for another Change.
- Superseding a record also records the successor's `supersedes` link in the same act.
- Changing the body, authority or applicability of an effective constraint, or
  superseding or retiring it, always needs `human_authorization`. New constraints,
  widening a constraint's scope, and guidance can be recognized by a policy process.
- `reject` applies only to a candidate. A record with an executable check is
  bite-tested before it is ratified.
- Without an enabled recognition policy at the trusted base, `recognize` refuses;
  candidates can still be proposed.

## Delivery to a Change

`keepsail knowledge deliver <change> --operation-id <id> --expected-revision <rev>`
computes the applicable set from the ratified records in the working tree and retains it
before printing it: each record's version digest, text, authority, applicability, source
and recognition, the path context used, and a basis digest. Paths are the Change's
estimated scope, actual coverage and code-subject manifest (both ends of a rename).
`--scope` (the same format as `plan ready --scope`) delivers for the scope estimate the
next `plan ready` will carry: it replaces the stored estimate rather than adding to it, so
a revised plan with a narrower scope does not keep the old scope's records.

The basis binds the applicable result — policy, effective approval, the applicable
record versions, unresolved challenges and exemptions — not the raw paths. A commit that
only touches unrelated paths leaves a delivery current. A delivery is current when the same
records, by id and version digest (authority fields and text hash), apply under the same
basis; a commit that only edits a record's `source` leaves it current.

Delivery is required (when the trusted base has an enabled recognition policy) before
`plan_ready`, `implementation_started`, `implementation_complete`, `code_review_passed` and
`merged`. At `plan_ready` the delivery must be current under the scope that event carries,
and the plan subject records its basis. Approving the plan changes the basis (it includes
the effective approval), so the Change delivers again before implementation starts; `keepsail knowledge check --change <change>` reports what is missing. When a
recognized record changes in the trusted base, an in-flight Change that integrates it sees
its delivery go stale: it re-delivers and complies. Adjustments within the approved
commitments are implementation work; adjustments that change commitments go through plan
revision and review.

### Export for a reviewer

`keepsail knowledge export <change> --for plan|code` prints, read-only, the constraints
and guidance (id, authority, applicability, text hash, text) of the latest delivery,
bound to the plan subject or code subject that is awaiting review. `--for plan` works
whenever a submitted plan has no conclusion yet, including a revision submitted with
`plan redeclare --plan` during implementation. It refuses, and says why, when no plan was
submitted, when the plan already has a conclusion or was withdrawn, or when the Change is
finished. Both kinds refuse when the delivery is not current or the subject was not made
under that delivery. The recognized review process puts this output
verbatim into the reviewer's packet; the reviewer checks the work against each record in
addition to its own judgment, and the export is retained in the imported evidence.

## A Change's own conclusions and statements

`keepsail knowledge import --evidence -` records a conclusion about one Change:

- `applicability`: `apply` (a recognized process judges a record applicable) or
  `not_applicable` — an **exemption** from one record version for this Change, which
  requires `authorization_effect: requires-human-authorization` and `human_authorization`;
- `disposition` with decision `uphold`: resolves a challenge (of a constraint or of guidance); the
  record stays.

`keepsail knowledge record --record -` records statements (adopt / reject / challenge),
challenges with their dependent paths (or `dependency: global`), observed acquisitions,
context acquisitions and self-reported emitted output. A challenge never releases a
constraint: work that depends on it waits until it is upheld, exempted, or the
challenged version is replaced; independent work continues
(`knowledge check --change <change> --paths <path>`). A challenge of guidance stays unresolved
the same way but never blocks work (not adopting guidance is not a violation); it reaches the
owner as a signal at close-out.

### Reconcile

A ratified record with a `review` block and no executable check (tier 2) cannot be
judged mechanically. When a Change modifies a file that anchors such a record — at head
or at the trusted base, both ends of a rename — its author re-reviews the record against
the change and records the result in the Change's trace:

```bash
keepsail knowledge reconcile <change> <record-id> --reason "why it still holds"
```

The note (`knowledge_noted`, kind `reconcile`) carries the record's text hash and the
fingerprint of every file anchoring it, taken from the working tree; editing that code
again makes it stale. A Change that removes a record's last anchor states it too (the note
then names no anchored file). If the record no longer holds, do not reconcile: file a doubt with
`keepsail knowledge signal` (see below) and ask the owner to revise or retire it. `done`, `knowledge check --change <change>`, `attest write` and the
merge gate require a current note for every touched record; untouched records need
nothing. If the record no longer holds, do not reconcile: the owner revises or retires
it. Records no longer carry reconcile stamps; leftover `reconciled_*` fields are ignored
and `knowledge check` warns about them.

Every operation carries `schema_version: knowledge-trace-op/v1`, an `operation_id`, the
`expected_revision` of that Change (`keepsail knowledge show --change <change>`), and the
`change_id`. The revision covers only that Change's knowledge operations, so other
Changes' operations do not cause conflicts. Reusing an
operation id with the same content returns the original receipt; a stale revision fails
with exit 5. Supplying, reading or stating does not prove understanding or compliance.

## Capture and review: close-out, signals, the owner's queue

keepsail does not judge what is worth keeping or whether a record still has value; it makes the
moments explicit, keeps what they produce in Git, and shows it to the owner.

**Close-out.** Before `done`, a Change records its knowledge close-out:

```bash
keepsail knowledge close-out <change>                 # lists the candidates it proposed
keepsail knowledge close-out <change> --none "<why>"  # when it proposed none
```

Owner rulings, review findings of principle and product-level pitfalls that should bind later
product work are proposed first with `knowledge new` (with a Change, that also notes the candidate
in the Change's trace); collaboration habits are not records. The close-out lists:

- the **candidates**: every record id present in the working tree (at the gate: at head) and
  absent from the trusted base, whatever its current status, plus every candidate noted in the
  trace. A noted candidate must still exist; it leaves only through `--decision reject`.
- the **facts** of the Change's trace, in order: every challenge (of any authority, even if later
  upheld), owner-authorized exemption, doubt and candidate note.

It writes a **signal file** for each unresolved challenge, exemption and doubt not yet handled;
commit them with the Change. A fact is handled by a signal file whose `ref` is its id, or by a
later recognition of its record made for this Change (below). Any new fact or candidate after the
close-out makes it stale: run it again. `done` and the merge gate require a current close-out when
the knowledge policy is enabled; `knowledge check --change` only reports it (`close_out`), and the
independence check (`--paths`) ignores it.

**Signals.** `<records_dir>/signals/<record-id>.<hash>.md` holds one doubt about one record's
value (`knowledge-signal/v1`: record, kind `challenge` | `exemption` | `doubt`, change, raised_at,
text_hash, authority, ref; the body is the reason). Signals carry no authority and never enter
delivery or export; the records loader does not read the subdirectory. File a doubt about any
ratified record with:

```bash
keepsail knowledge signal <record-id> --change <change> --reason "..."
```

A code/record mismatch or a missing anchor is not a signal by itself: a record stays while it has
value.

**Closing.** `knowledge recognize` (any decision) deletes the signal files of the records it
decides and appends a `close-signals` note to the `--change` trace naming the facts and files it
closed; it closes only facts raised before it. To keep a record as it is, re-ratify it unchanged;
`--revisit-after` / `--revisit-when` set when to look again. The merge gate refuses a signal file
of the trusted base that a Change removed without such a recognition.

**Queue.** `keepsail knowledge queue` (read-only, working tree only) lists candidates, signals
grouped by record, and ratified records whose `revisit.after` has passed. Session start shows a
one-line summary (counts and the oldest age): `change resume` prints it after the records, and the
knowledge-context session-start hint carries it as `knowledge_queue`, marked as the owner's review
queue rather than binding knowledge. Nothing blocks on the queue.

Known limit: a review finding made after the final code review approval enters only through a
reopened implementation or a later Change.

## Trace and the merge gate

The local event log keeps only each Change's own knowledge events
(`knowledge_supplied`, `knowledge_noted`, `knowledge_concluded`). The attestation/v4
lifecycle snapshot carries them as lifecycle rows, plus a `knowledge-trace/v1` reference
(`knowledge_checkpoint` field: `{schema_version, records_commit, digest}`). The version
supplied at the time stays recoverable from the delivery and from Git history.

For each newly added attestation, the merge gate reads records at the base and head commits
only, matched by id, and:

1. requires every record to parse and every ratified text to match its hash;
2. forbids deleting a record (retire it instead);
3. requires a new recognition, by an issuer in the base policy and matching the record's
   fields, for any change to status, authority, applicability, text, supersede links or
   recognition, and for any new non-candidate record; changing or ending an effective
   constraint also needs `human_authorization` (widening only does not);
   `legacy-ratify` is valid only on records whose authority fields are unchanged;
4. replays this Change's knowledge events and requires its final delivery to equal the
   applicable set at head (minus owner-authorized exemptions), no unmet obligations, and
   the code subject's knowledge basis to match;
5. requires a current reconcile note for every ratified tier-2 record whose anchored files
   changed in base...head, computed from the two commits (see Reconcile);
6. refuses a new attestation carrying the retired knowledge-checkpoint protocol;
7. requires the Change's latest close-out to be current at head (candidates from base and head,
   signal files at head, facts in trace order), and refuses a base signal file removed without a
   later `close-signals` note backed by a new recognition of its record for this Change.

It reads no historical attestation or checkpoint, so its cost does not grow with the
number of merged Changes. Whether history passed the gate is the host's branch protection
and CI.

## Policy

`.harness/knowledge-recognition.yaml` (unchanged format, `knowledge-recognition/v1`)
names `human_issuers`, `observation_issuers` and recognition `processes` with their
kinds (`recognition`, `applicability`, `disposition`). Effective authority comes only
from the policy in the trusted base; a first candidate policy delivered through an ordinary
approved Change does not activate anything until it is part of the trusted base.
Digests use the canonical JSON representation (sorted keys, UTF-8, no NaN).

## History

Before 2026-12-01 knowledge lived in the per-checkout event log and attestations retained a
checkpoint of it. Those committed attestations are unchanged and keep their meaning; current
code does not re-verify them. To read them:

- `knowledge-checkpoint/v1` (`events`, `view`, `policy`) retained native knowledge events;
- `knowledge-checkpoint/v2` (`baseline` with commit and referenced checkpoints, `delta`,
  contexts and an expected view digest) retained only facts not already in the baseline;
- a `legacy-bootstrap-derived-not-original-event-bytes` representation projected v1-readable
  facts during the reader-first upgrade;
- event types `knowledge_proposed`, `knowledge_imported`, `knowledge_delivered`,
  `knowledge_recorded`, `knowledge_operation_v2` and `knowledge_checkpointed` remain in
  old logs; they are not read and are no longer written.

Records under `docs/decisions/` moved to `docs/knowledge/` with the same ids; records ratified
before then carry `recognition: {decision: legacy-ratify}` until the owner reviews them.

## Coverage limits

Only global and explicitly matched applicability, plus recognized judgments, is covered.
Semantic omissions, all-agent tool interception, cross-repository knowledge, automatic
extraction and the full agent loop remain outside. A Change's lifecycle (approvals,
deliveries, review imports) lives in the log of the checkout it runs in; continuing the
same Change in another checkout is not supported; a delivery keeps its trace in its
attestation/v4 record.

## Session entry

The default SessionStart hook (`change resume`) prints the records that apply to the
active Change as readable text, with any blocking reasons; with no active Change, or when
the active Change cannot be established, it prints the global records. Each record is shown
by its id, its authority and its rule: the first paragraph of its text, verbatim. That is an
excerpt. Conditions and exceptions further down are only in the full text, which
`knowledge show <id>` prints and the reviewer's `knowledge export` carries, so write the
binding sentence of a record first.

Without a slug, the form the hook runs, the output stays within 10,000 characters, the
most Claude Code keeps of a hook's output in the session. When it does not fit, the
Change's events and scope are left out first, then the text of rules, then record ids; blocking
reasons are cut to what fits. The output counts what it leaves out and names the command that
shows it; the Change's id and state, the number of applicable records and the number of
blocking reasons always stay. `change resume <slug>` has no
limit and leaves none of these out; it too shows each record by its rule.

The optional [session-bound context integration](knowledge-context.md)
supplies the same applicable record set (`context-authority/v4`) through paginated returns
and records observed acquisition. Resume and show remain read-only.
