"""Single source of truth for the 10-state pre-tool-use gate matrix.

This module is the **canonical** home of lifecycle-event-model §3.7's "Gate
矩阵". Gate policy lives here in literals: `PRE_TOOL_USE_DECISIONS` (the
per-state default `(decision, reason)` matrix) and its narrowings
`PLAN_ARTIFACT_ALLOW_STATES` (the PLAN_REJECTED plan-artifact narrowing —
HG-PLAN-AUTHORING), `PLAN_PATH_ALLOW_STATES` (the INTENT_DECLARED plan document)
and `SCRATCH_ROOT` (the scratch area, every state); `LOCATION_DECISIONS` answers for
targets that are not in this repository. The in-process
`keepsail.gates.pre_tool_use.PreToolUseGate` — used by both the
`keepsail-hook` decision path and the `gate check` CLI — reads these literals
so the policy lives in exactly one module. The gate does NOT invent or fork policy
— it only executes what this module declares. (Cold-path gates in Phase 12/13 read
their own tables; the invariant is that no reader forks THESE.)

Kept import-light on purpose (pure literals, no heavy imports) so that importing
the policy never drags in the CLI or observer stacks.
"""
from __future__ import annotations

__all__ = [
    "LOCATION_DECISIONS",
    "LOCATION_SUGGESTIONS",
    "PLAN_ARTIFACT_ALLOW_STATES",
    "PLAN_PATH_ALLOW_STATES",
    "PRE_TOOL_USE_DECISIONS",
    "SCRATCH_ROOT",
    "SUGGESTIONS",
]

# 10-state decision table from lifecycle-event-model §3.7. Verbatim copy —
# every (decision, reason) pair must match the spec's Gate 矩阵 exactly.
PRE_TOOL_USE_DECISIONS: dict[str, tuple[str, str]] = {
    "INTENT_DECLARED": ("block", "INTENT_DECLARED: plan not drafted yet"),
    "AWAITING_PLAN_REVIEW": ("block", "AWAITING_PLAN_REVIEW: plan review in progress"),
    "PLAN_REJECTED": ("block", "PLAN_REJECTED: awaiting plan revision"),
    "PLAN_APPROVED": ("allow", "PLAN_APPROVED: implementation may proceed"),
    "IMPLEMENTATION_IN_PROGRESS": ("allow", "IMPLEMENTATION_IN_PROGRESS"),
    "AWAITING_CODE_REVIEW": ("block", "AWAITING_CODE_REVIEW: frozen pending review"),
    "CODE_REVIEW_REJECTED": (
        "allow",
        "CODE_REVIEW_REJECTED: edits permitted to fix review feedback",
    ),
    "READY_TO_MERGE": ("block", "READY_TO_MERGE: ready for merge, no further edits"),
    "ARCHIVED": ("block", "ARCHIVED: terminal state"),
    "ABANDONED": ("block", "ABANDONED: terminal state"),
}

# States whose default (above) is `block`, but where an edit to one of the change's
# recorded plan artifacts (ChangeState.plan_artifacts — marked `.md` only) is ALLOWED:
# the authorized in-gate plan-authoring path (HG-PLAN-AUTHORING). This lives HERE, in
# the single policy module, so every gate reader shares it — the gate READS this set,
# it does not fork its own per-path policy. The exception can only NARROW `block` to a
# specific allow for a marked `.md` the (reviewed) plan submission recorded; it never
# widens to source. PLAN_REJECTED is the only state that both blocks by default and is
# where plan revision legitimately happens (AWAITING_PLAN_REVIEW stays frozen;
# INTENT_DECLARED has no recorded artifact yet; PLAN_APPROVED onward already allow all
# edits, so the carve-out is moot there).
PLAN_ARTIFACT_ALLOW_STATES: frozenset[str] = frozenset({"PLAN_REJECTED"})

# States whose default is `block` but where an edit to a path matching the owner's
# configured plan-path patterns (`.harness/plan-paths.yaml`, validated in
# `core.plan_paths`) is ALLOWED. INTENT_DECLARED only, by design: it is the state with
# no recorded `plan_artifacts` yet (nothing to narrow to), and it is where first
# authoring happens. PLAN_REJECTED deliberately does NOT appear here — it already has
# the `plan_artifacts` carve-out above, whose "replaced wholesale on each plan_ready"
# revocation semantics a second pattern-based source would dilute.
PLAN_PATH_ALLOW_STATES: frozenset[str] = frozenset({"INTENT_DECLARED"})

# Per-change scratch area, allowed in EVERY state (including terminal ones). It is
# gitignored, never enters a review bundle, and never reaches a merge gate — blocking
# it prevents nothing and only pushes the agent toward the shell. Allowing it
# unconditionally is what lets the gate keep one rule ("the gate governs files that
# will enter git as product") instead of a second per-state table. The gate appends
# `/<change_id>/` and compares against the CANONICALIZED path, so `..` and symlink
# escapes out of this prefix resolve elsewhere and block.
SCRATCH_ROOT: str = ".harness/scratch"

# What the gate answers for a target that is not in this repository, by where it really
# is (`keepsail.core.location`), in every state and also when the state cannot be
# established. The gate exists so that product is not implemented without an approved
# plan that covers it: an outside file is no product; another governed work tree holds
# product the approval here does not cover; a path that leads nowhere known may be
# either. `in_repository` is absent on purpose: the tables above answer for it.
LOCATION_DECISIONS: dict[str, tuple[str, str]] = {
    "governed_elsewhere": (
        "block",
        "the file is in another work tree governed by keepsail, which the Change here "
        "does not cover",
    ),
    "unresolvable": (
        "block",
        "where the path really leads cannot be established",
    ),
    "outside": (
        "allow",
        "the file is outside every work tree governed by keepsail, so the gate does not "
        "judge it",
    ),
}

LOCATION_SUGGESTIONS: dict[str, str] = {
    "governed_elsewhere": "Edit it from a session in that work tree, under its own Change.",
    "unresolvable": "Repair the path, the link or the unreadable directory on the way to it.",
}

# Only the explicitly selected Claude context integration consumes this tool set.
CONTEXT_EDIT_TOOLS = frozenset({"Edit", "Write", "MultiEdit", "NotebookEdit"})

# Imperative "what to do next" line for each BLOCKING state. The reason string
# tells the agent WHY the edit was blocked; the suggestion tells it the next
# concrete step. Rejected code also needs guidance to re-freeze its subject even
# though edits are allowed. Status consumes these alongside the pre-tool-use gate.
SUGGESTIONS: dict[str, str] = {
    "INTENT_DECLARED": (
        "Author the plan document at a path configured in .harness/plan-paths.yaml "
        "(default docs/plans/*<slug>*.md), then `plan ready`. Working notes go in "
        ".harness/scratch/<slug>/, which is writable in any state."
    ),
    "AWAITING_PLAN_REVIEW": "Wait for the plan reviewer; `keepsail status` shows progress.",
    "PLAN_REJECTED": "Revise the plan and re-submit, then retry.",
    "CODE_REVIEW_REJECTED": (
        'Fix feedback, then `implementation reopen <change> --reason "<why>"` and '
        "`done <change>` to verify and freeze the corrected subject before importing "
        "its exact external code review evidence."
    ),
    # Both name `implementation reopen`, because both are states an agent reaches with
    # working code and a reason to touch it again — a finding to fold in, or something it
    # spotted while the reviewer was out. Before the verb existed the only route back was
    # `plan redeclare` into a full plan cycle, and this repository's own history
    # carries two redeclares whose recorded reason is that there was nothing else.
    "AWAITING_CODE_REVIEW": (
        "Code is frozen during review; address feedback once it lands. To edit before "
        'then, `implementation reopen <change> --reason "<why>"` — it voids the round.'
    ),
    "READY_TO_MERGE": (
        "Open/merge the PR; do not edit further. Once it is merged, run `git fetch` and have "
        "a human run `keepsail on-merge`, which archives the Change. To fold in a finding instead, "
        '`implementation reopen <change> --reason "<why>"` — the passed code review '
        "then has to run again."
    ),
    "ARCHIVED": "This change is terminal; start a new change.",
    "ABANDONED": "This change is terminal; start a new change.",
}


def entry_context_block(reasons: tuple[str, ...], *, state_available: bool = True) -> str | None:
    """Selected entry prerequisites only tighten an otherwise authorized edit."""
    if not state_available:
        return "selected Change state unavailable: " + "; ".join(reasons)
    return "context prerequisites: " + "; ".join(reasons) if reasons else None
