"""Which Change is *active*: the pure pick over a workspace's derived Change states.

The active change is the **most recently active** non-terminal change (by
`last_event_at`; was previously the first/oldest, a v0.1 placeholder that let a
stale merged-but-not-archived change hijack the gate — HG-STALE-MERGED-CHANGE).
state.yaml is reducer-generated and carries NO top-level `active_change_id` field
— "active" is a derived notion computed at read time. `pick_active_change` is the
single definition, shared with `keepsail status` so the two never drift.

Reading the state index is `store.state_index.read_active_change_id`'s job.
"""
from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timezone

from keepsail.core.parse_ts import parse_ts

# Lowest-sorting sentinel: an unparseable/absent ``last_event_at`` sorts LOWEST so
# it never wins the "most recent" pick unless every candidate is unparseable.
_TS_MIN = datetime.min.replace(tzinfo=timezone.utc)


def pick_active_change(candidates: Iterable[tuple[str, str, object]]) -> str | None:
    """THE definition of "which change is active": given ``(change_id,
    current_state, last_event_at)`` triples, return the non-terminal change with
    the latest (parsed) ``last_event_at``, ties broken by ``change_id``. None if
    there is no non-terminal change. PURE — no I/O, no git. The ``last_event_at``
    slot is typed ``object`` because a state.yaml value may be a ``str`` OR a
    ``datetime`` (PyYAML loads an unquoted ISO timestamp as a ``datetime``);
    ``parse_ts`` handles both and never raises, and ``or _TS_MIN`` turns its
    ``None`` (unparseable/absent) into the lowest-sorting sentinel."""
    from keepsail.core.state import TERMINAL_STATES

    live = [(cid, at) for cid, st, at in candidates if st not in TERMINAL_STATES]
    if not live:
        return None
    return max(live, key=lambda t: (parse_ts(t[1]) or _TS_MIN, t[0]))[0]

