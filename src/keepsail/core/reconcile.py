"""Reconcile: a ratified tier-2 record whose anchored code changed in a Change needs a
reconcile statement in that Change's trace.

A reconcile is something one Change does (its author re-reviewed the record against the
changed code and it still holds), so it lives in that Change's knowledge trace as a
`knowledge_noted` record of kind `reconcile`, never in the long-lived record file.

The obligation is computed against the trusted base: a record is touched when a file that
carries its anchor at head or at base changed in base...head (both ends of a rename).
Its latest reconcile note must name the record's current text hash and the fingerprints
of every file anchoring it at head, so a note written before a later code edit no longer
counts. Untouched records need nothing. One pure function (`reconcile_problems`) decides,
locally (`done`, `knowledge check --change`, `attest write`) and at the merge gate.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path
from typing import Any

RECONCILE_KIND = "reconcile"
RECONCILE_FIELDS = frozenset({"kind", "record_id", "text_hash", "anchors", "reason"})
ANCHOR_KEYWORD = "@knowledge:"
_ANCHOR_RE = re.compile(re.escape(ANCHOR_KEYWORD) + r"([A-Za-z0-9_-]+)")


@dataclass(frozen=True)
class ReconcileProblem:
    record_id: str
    reason: str  # "missing" | "stale"
    files: tuple[str, ...]

    def message(self) -> str:
        what = ("has no reconcile statement in this Change" if self.reason == "missing"
                else "has a reconcile statement older than its current text or anchored code")
        return (f"tier-2 record {self.record_id} {what} (anchored files changed: "
                f"{', '.join(self.files)}); re-review it and run "
                f"`keepsail knowledge reconcile <change> {self.record_id} --reason ...`, or "
                "stop and ask the owner if it no longer holds")


def fingerprint_bytes(content: bytes) -> str:
    """Hash anchored source independent of Git checkout line-ending conversion."""
    canonical = content.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return "sha256:" + hashlib.sha256(canonical).hexdigest()


def validate_reconcile_note(record: Mapping[str, Any]) -> None:
    """Shape of a reconcile note; raises ValueError."""
    if set(record) != RECONCILE_FIELDS:
        raise ValueError("reconcile note has missing or unknown fields")
    if not isinstance(record["record_id"], str) or not record["record_id"]:
        raise ValueError("reconcile note needs record_id")
    if not isinstance(record["text_hash"], str) or not record["text_hash"]:
        raise ValueError("reconcile note needs text_hash")
    anchors = record["anchors"]
    # Empty is valid: a Change that removed a record's last anchor reconciles it with no
    # anchored file left at head.
    if (not isinstance(anchors, dict)
            or not all(isinstance(k, str) and k and isinstance(v, str) and v
                       for k, v in anchors.items())):
        raise ValueError("reconcile note needs anchors: a file -> fingerprint map")
    if not isinstance(record["reason"], str) or not record["reason"].strip():
        raise ValueError("reconcile note needs a reason")


def reconcile_problems(
    *,
    tier2: Mapping[str, str],
    head_anchors: Mapping[str, Iterable[str]],
    base_anchors: Mapping[str, Iterable[str]],
    changed: Iterable[str],
    fingerprints: Mapping[str, str],
    notes: Iterable[Mapping[str, Any]],
) -> list[ReconcileProblem]:
    """Pure decision. tier2: record id -> current text hash (ratified tier-2 at head).
    head/base_anchors: record id -> files carrying its anchor. changed: base...head paths
    (both rename ends). fingerprints: head fingerprint of every head-anchored file.
    notes: this Change's reconcile notes, oldest first."""
    changed_set = set(changed)
    latest: dict[str, Mapping[str, Any]] = {}
    for note in notes:
        latest[str(note["record_id"])] = note
    problems: list[ReconcileProblem] = []
    for rid in sorted(tier2):
        at_head = set(head_anchors.get(rid, ()))
        touched = sorted((at_head | set(base_anchors.get(rid, ()))) & changed_set)
        if not touched:
            continue
        found = latest.get(rid)
        if found is None:
            problems.append(ReconcileProblem(rid, "missing", tuple(touched)))
            continue
        expected = {f: fingerprints[f] for f in sorted(at_head)}
        if found.get("text_hash") != tier2[rid] or dict(found.get("anchors") or {}) != expected:
            problems.append(ReconcileProblem(rid, "stale", tuple(touched)))
    return problems


def tier2_records(records: Iterable[Any]) -> dict[str, str]:
    """Ratified tier-2 records (reviewable acceptance, no executable check) -> text hash."""
    from keepsail.core.decisions import compute_body_hash, decision_tier

    return {d.id: compute_body_hash(d.body) for d in records
            if d.status == "ratified" and decision_tier(d) == 2}


def changed_paths(entries: Iterable[Any]) -> set[str]:
    """Every path a name-status diff touches, both ends of a rename or copy."""
    return {p for e in entries for p in e.paths}


# --- Anchors ------------------------------------------------------------------------

def _in_scope(path: str, include: list[str], exclude: list[str]) -> bool:
    if exclude and any(fnmatch(path, g) for g in exclude):
        return False
    if any(g in {"**/*", "**"} for g in include):
        return True
    return any(fnmatch(path, g) for g in include)


def anchors_in_text(text: str) -> set[str]:
    return set(_ANCHOR_RE.findall(text))


def anchors_at_commit(root: Path, commit: str, include: list[str],
                      exclude: list[str]) -> dict[str, set[str]]:
    """record id -> files carrying its anchor in `commit` (git grep, no checkout)."""
    proc = subprocess.run(
        ["git", "grep", "-l", "-z", "-I", "-F", ANCHOR_KEYWORD, commit, "--"],
        cwd=root, capture_output=True,
    )
    if proc.returncode not in (0, 1):
        raise ValueError(proc.stderr.decode("utf-8", errors="replace").strip()
                         or "git grep failed")
    files: set[str] = set()
    prefix = commit + ":"
    for name in proc.stdout.decode("utf-8").split("\0"):
        if not name:
            continue
        if name.startswith(prefix):
            name = name[len(prefix):]
        if _in_scope(name, include, exclude):
            files.add(name)
    from keepsail.core.git_objects import regular_blob_bytes

    found: dict[str, set[str]] = {}
    if not files:
        return found
    # The same files the working-tree side reads: regular UTF-8 text only. A symlink or a
    # non-UTF-8 file carries no anchor on either side. Git failures still raise.
    tree = subprocess.run(["git", "ls-tree", "-z", commit, "--", *sorted(files)], cwd=root,
                          capture_output=True, check=True).stdout
    regular = set()
    for entry in tree.split(b"\0"):
        if entry:
            header, raw_name = entry.split(b"\t", 1)
            if header.split()[0] in {b"100644", b"100755"}:
                regular.add(raw_name.decode("utf-8"))
    for name in sorted(files & regular):
        try:
            text = regular_blob_bytes(root, commit, name).decode("utf-8")
        except UnicodeDecodeError:
            continue
        for rid in anchors_in_text(text):
            found.setdefault(rid, set()).add(name)
    return found


def anchors_in_workspace(root: Path, include: list[str],
                         exclude: list[str]) -> dict[str, set[str]]:
    """Files Git tracks (index), read from the working tree. An untracked file is not part
    of the Change until it is added, so it counts neither as changed nor as an anchor here;
    after `git add` it counts locally exactly as the merge gate will see it committed."""
    from keepsail.core.anchor_scanner import scan_sentinel_locations

    locations = scan_sentinel_locations(root, file_globs=include, keyword=ANCHOR_KEYWORD,
                                        exclude_globs=exclude)
    # The scanner already skips non-UTF-8 files; symlinks are not regular blobs at the gate,
    # and a file Git classifies as binary (a NUL byte in its first 8000 bytes, the rule
    # `git grep -I` applies on the commit side) carries no anchor there either.
    found = {rid: {f for f, _ in locs if _text_like(root / f)}
             for rid, locs in locations.items()}
    return {rid: files for rid, files in found.items() if files}


def _text_like(path: Path) -> bool:
    if path.is_symlink():
        return False
    try:
        with path.open("rb") as handle:
            return b"\0" not in handle.read(8000)
    except OSError:
        return False


def fingerprints_at_commit(root: Path, commit: str, files: Iterable[str]) -> dict[str, str]:
    from keepsail.core.git_objects import regular_blob_bytes

    return {f: fingerprint_bytes(regular_blob_bytes(root, commit, f)) for f in sorted(set(files))}


def fingerprints_in_workspace(root: Path, files: Iterable[str]) -> dict[str, str]:
    return {f: fingerprint_bytes((root / f).read_bytes()) for f in sorted(set(files))}


def source_scope_at(root: Path, commit: str | None) -> tuple[list[str], list[str]]:
    """Include/exclude globs for anchors, from the workspace or a commit."""
    from keepsail.core.decision_check import always_exclude
    from keepsail.core.source_scope import DEFAULT_EXCLUDE, DEFAULT_INCLUDE, load_source_scope

    if commit is None:
        include, exclude = load_source_scope(root)
        return include, exclude + always_exclude(root)
    else:
        import yaml

        from keepsail.core.git_objects import optional_regular_blob_text

        include, exclude = list(DEFAULT_INCLUDE), list(DEFAULT_EXCLUDE)
        text = optional_regular_blob_text(root, commit, ".harness/source-paths.yaml")
        if text is not None:
            try:
                data = yaml.safe_load(text) or {}
            except yaml.YAMLError:
                data = {}
            sp = data.get("source_paths") if isinstance(data, dict) else None
            if isinstance(sp, dict):
                if isinstance(sp.get("include"), list) and sp["include"]:
                    include = list(sp["include"])
                if isinstance(sp.get("exclude"), list) and sp["exclude"]:
                    exclude = list(sp["exclude"])
        # The records directory comes from the same commit, never the working tree.
        from keepsail.core.decisions import CONFIG_PATH, DEFAULT_RECORDS_DIR, parse_records_config

        config = optional_regular_blob_text(root, commit, CONFIG_PATH)
        records_dir = (DEFAULT_RECORDS_DIR if config is None
                       else parse_records_config(yaml.safe_load(config)))
    return include, [*exclude, records_dir.rstrip("/") + "/**"]


# --- Inputs -------------------------------------------------------------------------

def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, check=True,
                          ).stdout.decode("utf-8")


def workspace_problems(root: Path, notes: Iterable[Mapping[str, Any]]) -> list[ReconcileProblem]:
    """The obligation for the working tree against the trusted base (local sensor)."""
    from keepsail.core.approval import resolve_contract_base
    from keepsail.core.git_diff import parse_name_status_z
    from keepsail.core.knowledge_records import records_in_workspace
    from keepsail.core.scope_match import merge_base_commit

    found = records_in_workspace(root)
    tier2 = tier2_records(found.records.values())
    if not tier2:
        return []
    base = merge_base_commit(root, resolve_contract_base(root), "HEAD")
    raw = _git(root, "diff", "--name-status", "-z", "--find-renames", base)
    # Tracked changes only (worktree and index against base): the same file set as the
    # anchors above, so the local obligation and the gate's agree once committed.
    changed = changed_paths(parse_name_status_z(raw))
    if not changed:
        return []
    include, exclude = source_scope_at(root, None)
    head_anchors = anchors_in_workspace(root, include, exclude)
    base_anchors = anchors_at_commit(root, base, *source_scope_at(root, base))
    anchored = {f for rid in tier2 for f in head_anchors.get(rid, ())}
    return reconcile_problems(tier2=tier2, head_anchors=head_anchors, base_anchors=base_anchors,
                              changed=changed,
                              fingerprints=fingerprints_in_workspace(root, anchored),
                              notes=notes)


def commit_problems(root: Path, *, base: str, head: str, head_records: Iterable[Any],
                    notes: Iterable[Mapping[str, Any]]) -> list[ReconcileProblem]:
    """The obligation between two commits (merge gate); reads no working tree."""
    from keepsail.core.git_diff import parse_name_status_z

    tier2 = tier2_records(head_records)
    if not tier2:
        return []
    raw = _git(root, "diff", "--name-status", "-z", "--find-renames", f"{base}...{head}")
    changed = changed_paths(parse_name_status_z(raw))
    if not changed:
        return []
    merge_base = _git(root, "merge-base", base, head).strip()
    head_anchors = anchors_at_commit(root, head, *source_scope_at(root, head))
    base_anchors = anchors_at_commit(root, merge_base, *source_scope_at(root, merge_base))
    anchored = {f for rid in tier2 for f in head_anchors.get(rid, ())}
    return reconcile_problems(tier2=tier2, head_anchors=head_anchors, base_anchors=base_anchors,
                              changed=changed,
                              fingerprints=fingerprints_at_commit(root, head, anchored),
                              notes=notes)


def reconcile_note(root: Path, record_id: str, reason: str) -> dict[str, Any]:
    """The note for one record, computed from the working tree (the author fills only
    the reason)."""
    from keepsail.core.knowledge_records import records_in_workspace

    found = records_in_workspace(root)
    record = found.records.get(record_id)
    if record is None:
        raise ValueError(f"unknown knowledge record {record_id!r}")
    tier2 = tier2_records([record])
    if record_id not in tier2:
        raise ValueError(f"{record_id} is not a ratified tier-2 record (a review block and "
                         "no executable check); it needs no reconcile")
    include, exclude = source_scope_at(root, None)
    files = anchors_in_workspace(root, include, exclude).get(record_id, set())
    if not files:
        # The Change may have removed the last anchor: that still owes a statement.
        from keepsail.core.approval import resolve_contract_base
        from keepsail.core.scope_match import merge_base_commit

        base = merge_base_commit(root, resolve_contract_base(root), "HEAD")
        if record_id not in anchors_at_commit(root, base, *source_scope_at(root, base)):
            raise ValueError(f"{record_id} has no code anchor in the working tree or at "
                             "the trusted base")
    note = {"kind": RECONCILE_KIND, "record_id": record_id, "text_hash": tier2[record_id],
            "anchors": fingerprints_in_workspace(root, files), "reason": reason}
    validate_reconcile_note(note)
    return note
