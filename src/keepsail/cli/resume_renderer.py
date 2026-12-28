"""The text `change resume` prints, whole or within the size a session-start hook delivers.

One renderer for every form of the command, so they cannot drift. Each applicable record is
shown by its rule: the first paragraph of its text, verbatim. With a size limit, what is not
shown is counted in the output, next to the command that shows it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Any

from keepsail.core.events import Event
from keepsail.core.state import ChangeState

# Claude Code keeps at most this many characters of a hook's output in the session; a longer
# output becomes a file path and a short preview (https://code.claude.com/docs/en/hooks).
HOOK_OUTPUT_LIMIT = 10_000

# Markdown block starts, indented by at most three spaces.
_HEADING_RE = re.compile(r" {0,3}#{1,6}(\s|$)")
_UNDERLINE_RE = re.compile(r" {0,3}(=+|-+)\s*$")
_FENCE_RE = re.compile(r" {0,3}(`{3,}|~{3,})(.*)$")


def first_paragraph(body: str) -> str:
    """The first paragraph of a record's text; headings and fenced blocks are not one."""
    found: list[str] = []
    fence = ""  # the marker that opened the block we are in
    for line in re.split(r"\r?\n", body.strip()):
        marker = _FENCE_RE.match(line)
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = ""
        elif marker or not line.strip() or _HEADING_RE.match(line):
            if found:
                break
            fence = marker[1] if marker else ""
        elif _UNDERLINE_RE.match(line):
            found = []  # it made the lines above a heading, or is a rule across the page
        else:
            found.append(line)
    return "\n".join(found).strip() or body.strip().split("\n", 1)[0]


@dataclass(frozen=True)
class Records:
    """The applicable records, in the order they are shown, under one heading."""

    heading: str
    versions: list[dict[str, Any]]
    blockers: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _Shown:
    """How much of the output is there: the first `ids` records, the rules at these
    positions, the first `blockers` reasons, and the Change's events and scope."""

    ids: int
    rules: frozenset[int]
    blockers: int
    details: bool


def render_resume(*, head: str, change: ChangeState | None = None,
                  recent: list[Event] | None = None, records: Records | None = None,
                  queue: str | None = None, limit: int | None = None) -> str:
    """The output of `change resume`, without its final newline.

    `limit` bounds what is printed. Events and scope are left out first, then the text of
    rules, then record ids; the Change, its state and every total always stay."""
    versions = records.versions if records else []
    blockers = records.blockers if records else []
    see_all = (f"`keepsail change resume {change.change_id}`" if change
               else "`keepsail knowledge show`")

    def text(shown: _Shown) -> str:
        parts = [head] if head else []
        if change is not None:
            parts.append(_details(change, recent or []) if shown.details else
                         f"Not shown here: {len(recent or [])} recent events and the scope "
                         f"({_scope_size(change)} entries). See {see_all}.")
            if records is None and not shown.details:
                parts.append("Records that apply: 0 (no knowledge policy is enabled). "
                             "Blocking reasons: 0")
        if records is not None:
            parts.append(_records(records, shown, see_all, change))
        if queue:
            parts.append(queue)
        return "\n\n".join(parts)

    whole = _Shown(len(versions), frozenset(range(len(versions))), len(blockers), True)
    if limit is None or _printed_size(text(whole)) <= limit:
        return text(whole)

    def fits(shown: _Shown) -> bool:
        return _printed_size(text(shown)) <= limit

    shown = _Shown(0, frozenset(), 0, False)
    while shown.ids < len(versions) and fits(more := replace(shown, ids=shown.ids + 1)):
        shown = more
    if shown.ids == len(versions):
        for position in range(len(versions)):  # one long rule does not push out the others
            if fits(more := replace(shown, rules=shown.rules | {position})):
                shown = more
    while shown.blockers < len(blockers) and fits(
            more := replace(shown, blockers=shown.blockers + 1)):
        shown = more
    return text(shown)


def _printed_size(text: str) -> int:
    """Characters as the host counts them (UTF-16 units), each newline as Windows prints it."""
    return len(text.encode("utf-16-le", "surrogatepass")) // 2 + text.count("\n") + 2


def change_head(cs: ChangeState) -> str:
    return "\n".join([
        f"# change {cs.change_id}",
        "",
        f"**State:** {cs.current_state}",
        f"**Last event:** {cs.last_event_type or '(none)'} @ {cs.last_event_at or '(none)'}",
        f"**Framework:** {cs.framework}",
    ])


def _details(cs: ChangeState, recent: list[Event]) -> str:
    """Recent events, scope and pending sensors; "(none)" where a section is empty."""
    lines = ["## Recent events"]
    lines += [f"- {ev.type} @ {ev.timestamp} ({ev.actor.identifier})" for ev in recent] or [
        "(none)"]
    # Scope values are agent-authored: `!r` keeps one with newlines on its own bullet.
    lines += ["", "## Scope"]
    lines += [f"- {key}: {value!r}" for key, value in cs.scope.items()] or ["(none)"]
    # v0.1 contract: no sensors registered yet. The placeholder shows nothing was cut.
    lines += ["", "## Pending sensors", "(none)"]
    return "\n".join(lines)


def _scope_size(cs: ChangeState) -> int:
    return sum(len(v) if isinstance(v, list) else 1 for v in cs.scope.values())


def _records(records: Records, shown: _Shown, see_all: str, change: ChangeState | None) -> str:
    total = len(records.versions)
    lines = [f"## {records.heading}", ""]
    if total:
        lines += [f"Records that apply: {total}. Each is shown by its first paragraph only, an "
                  "excerpt that can leave out conditions and exceptions. Before work a record "
                  "touches, read its full text: `keepsail knowledge show <id>`.", ""]
    else:
        lines += ["No ratified record applies.", ""]
    without_rule = shown.ids - len(shown.rules)
    if without_rule:
        # Without a Change the listing names every record but not its text.
        see_text = see_all if change is not None else "`keepsail knowledge show <id>`"
        lines += [f"Rule text not shown for {without_rule} of them (marked *). "
                  f"See {see_text}.", ""]
    for position, version in enumerate(records.versions[:shown.ids]):
        label = f"### {version['knowledge_id']} ({version['authority']})"
        if position in shown.rules:
            lines += [label, "", first_paragraph(version["body"]), ""]
        else:
            lines.append(f"{label} *")
    if shown.ids < total:
        lines += ["", f"{total - shown.ids} more records apply and are not shown. "
                      f"See {see_all}."]
    if change is not None:
        lines += ["", f"Blocking reasons: {len(records.blockers)}"]
        lines += [f"- {reason}" for reason in records.blockers[:shown.blockers]]
        hidden = len(records.blockers) - shown.blockers
        if hidden:
            lines.append(f"{hidden} of them are not shown. See {see_all}.")
    if change is not None:
        lines += ["", f"Delivery and trace: `keepsail knowledge show --change {change.change_id}`; "
                      f"deliver with `keepsail knowledge deliver {change.change_id}`."]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).rstrip()
