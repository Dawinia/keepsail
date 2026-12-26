"""Knowledge records at a commit, and the rules that guard their authority.

Records live in Git (see core/decisions.py). A Change may only change what a
record means for later work through a recognition by an issuer the trusted
policy names; changing an effective constraint also needs a person's
authorization. These rules read two commits and nothing else.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from keepsail.core.decisions import (
    CONFIG_PATH,
    DEFAULT_RECORDS_DIR,
    LEGACY_RECOGNITION,
    Decision,
    authority_digest,
    authority_fields,
    parse_decision_text,
    parse_records_config,
)

RESERVED = frozenset({"README.md"})


@dataclass(frozen=True)
class RecordSet:
    records_dir: str
    records: dict[str, Decision]
    errors: tuple[str, ...]


def markdown_files_at_commit(root: Path, commit: str, prefix: str) -> list[str]:
    """The ``.md`` files directly under PREFIX at ``commit``, sorted.

    A name that is not UTF-8 is refused, whatever it starts with: it cannot be read, and
    leaving it out would hide it.
    """
    from keepsail.core.canonical_record import ApprovalError
    from keepsail.core.git_paths import not_utf8
    from keepsail.core.scope_match import tracked_files_at_commit

    paths = [p for p in tracked_files_at_commit(root, commit)
             if p.startswith(prefix) and p.endswith(".md") and "/" not in p[len(prefix):]]
    if unreadable := not_utf8(paths):
        raise ApprovalError("file names that are not UTF-8 are not supported: "
                            + ", ".join(unreadable))
    return paths


def records_at_commit(root: Path, commit: str) -> RecordSet:
    """Every record at ``commit`` (its own records_dir), read from Git objects only."""
    from keepsail.core.git_objects import optional_regular_blob_text, regular_blob_texts

    config = optional_regular_blob_text(root, commit, CONFIG_PATH)
    records_dir = (parse_records_config(yaml.safe_load(config)) if config is not None
                   else DEFAULT_RECORDS_DIR)
    prefix = records_dir.rstrip("/") + "/"
    paths = [p for p in markdown_files_at_commit(root, commit, prefix)
             if PurePosixPath(p).name not in RESERVED
             and not PurePosixPath(p).name.startswith(("_", "."))]
    texts = regular_blob_texts(root, commit, paths) if paths else {}
    return parse_record_texts(records_dir, texts)


def parse_record_texts(records_dir: str, texts: dict[str, str]) -> RecordSet:
    records: dict[str, Decision] = {}
    errors: list[str] = []
    for path, text in sorted(texts.items()):
        stem = PurePosixPath(path).stem
        try:
            record = parse_decision_text(text, stem)
        except (ValueError, yaml.YAMLError) as exc:
            errors.append(f"{path}: {exc}")
            continue
        key = record.id.casefold()
        if any(existing.casefold() == key for existing in records):
            errors.append(f"{path}: duplicate record id {record.id!r}")
            continue
        records[record.id] = record
    return RecordSet(records_dir, records, tuple(errors))


def records_in_workspace(root: Path) -> RecordSet:
    from keepsail.core.decisions import load_decisions, records_dir_name

    decisions, errors = load_decisions(root)
    return RecordSet(records_dir_name(root), {d.id: d for d in decisions},
                     tuple(f"{e.file}: {e.detail}" for e in errors))


def _covers(paths: list[str], path: str) -> bool:
    return any(path == p or path.startswith(p + "/") for p in paths)


def applies_to_widens(old: dict[str, Any] | None, new: dict[str, Any] | None) -> bool:
    """True when every context the old applies_to matched is still matched."""
    if old is None or new is None:
        return False
    if new == {"global": True}:
        return True
    if old == {"global": True}:
        return False
    return all(_covers(list(new["paths"]), p) for p in old["paths"])


def needs_human_authorization(base: Decision | None, head: Decision) -> bool:
    """Changing an effective constraint, or ending it, needs a person's authorization."""
    if base is None or base.status != "ratified" or base.authority != "constraint":
        return False
    if head.status in {"superseded", "retired"}:
        return True
    before, after = authority_fields(base), authority_fields(head)
    changed = {k for k in before if before[k] != after[k]}
    if not changed:
        return False
    return not (changed == {"applies_to"} and applies_to_widens(base.applies_to, head.applies_to))


def issuer_allowed(policy: dict[str, Any], issuer: str, process: str) -> bool:
    return any(p["id"] == process and issuer in p["issuers"] and "recognition" in p["kinds"]
               for p in policy.get("processes", []))


def changed_ids(base: RecordSet, head: RecordSet) -> list[str]:
    """Records whose authority-bearing fields or recognition differ between two commits."""
    return sorted(rid for rid, record in head.records.items()
                  if rid not in base.records
                  or authority_fields(base.records[rid]) != authority_fields(record)
                  or base.records[rid].recognition != record.recognition)


def effective_records(base: RecordSet, current: RecordSet, change: str) -> list[Decision]:
    """The record versions in effect for ``change``.

    A record version that is not in the trusted base binds only the Change that
    recognized it (``recognition.change_id``); every other Change keeps the base
    version until the owning Change merges. A ratified record therefore takes effect
    for other Changes when it reaches the trusted base.
    """
    owned = set(changed_ids(base, current))
    result: dict[str, Decision] = {}
    for rid in sorted(set(base.records) | set(current.records)):
        record = current.records.get(rid)
        if rid in owned and record is not None:
            if (record.recognition or {}).get("change_id") == change:
                chosen: Decision | None = record
            else:
                chosen = base.records.get(rid)
        else:
            chosen = record if record is not None else base.records.get(rid)
        if chosen is not None and chosen.status == "ratified":
            result[rid] = chosen
    return [result[rid] for rid in sorted(result)]


def recognition_problems(base: RecordSet, head: RecordSet,
                         policy: dict[str, Any] | None,
                         change: str | None = None) -> list[str]:
    """Gate rules 1-3: parse, no deletion, recognized and authorized authority changes.

    With ``change``, every changed record must have been recognized for that Change:
    a record recognized in another, unmerged Change cannot ride along.
    """
    problems = [f"invalid knowledge record {e}" for e in head.errors]
    for rid in sorted(base.records):
        if rid not in head.records:
            problems.append(f"knowledge record {rid} was deleted; retire it instead")
    for rid, record in sorted(head.records.items()):
        prior = base.records.get(rid)
        if record.status == "ratified" and record.ratified_text_hash is not None:
            from keepsail.core.decisions import compute_body_hash
            if record.ratified_text_hash != compute_body_hash(record.body):
                problems.append(f"knowledge record {rid}: ratified text changed without "
                                "recognition")
        same = (prior is not None and authority_fields(prior) == authority_fields(record)
                and prior.recognition == record.recognition)
        if same:
            continue
        if prior is None and record.status == "proposed":
            continue
        recognition = record.recognition or {}
        if recognition.get("decision") == LEGACY_RECOGNITION:
            problems.append(f"knowledge record {rid}: legacy-ratify is only valid on an "
                            "unchanged record")
            continue
        if not recognition:
            problems.append(f"knowledge record {rid}: authority changed without a recognition")
            continue
        if policy is None:
            problems.append(f"knowledge record {rid}: no enabled knowledge-recognition policy "
                            "at the trusted base")
            continue
        if change is not None and recognition.get("change_id") != change:
            problems.append(f"knowledge record {rid} was recognized for another Change "
                            f"({recognition.get('change_id')!r}); it takes effect after that "
                            "Change merges")
        if not issuer_allowed(policy, str(recognition.get("by")), str(recognition.get("process"))):
            problems.append(f"knowledge record {rid}: recognizer is not named by the "
                            "trusted policy")
        if recognition.get("fields_digest") != authority_digest(record):
            problems.append(f"knowledge record {rid}: recognition does not match the "
                            "record's fields")
        if needs_human_authorization(prior, record):
            auth = recognition.get("human_authorization")
            if not isinstance(auth, dict) or auth.get("by") not in policy.get("human_issuers", []):
                problems.append(f"knowledge record {rid}: changing an effective constraint needs "
                                "human_authorization from a human issuer")
    return problems


def apply_recognition(records: dict[str, Decision], ids: list[str], decision: str, *,
                      issuer: str, process: str, at: str, change_id: str,
                      superseded_by: str | None = None) -> list[Decision]:
    """Return the records as they are after this recognition (pure; nothing written).

    The caller attaches human_authorization where needs_human_authorization says so.
    """
    from copy import deepcopy

    from keepsail.core.decisions import compute_body_hash

    changed: list[Decision] = []
    for rid in ids:
        if rid not in records:
            raise ValueError(f"no knowledge record {rid!r}")
        record = deepcopy(records[rid])
        if decision == "ratify":
            if record.status not in {"proposed", "ratified"}:
                raise ValueError(f"{rid} is {record.status}; only proposed or ratified "
                                 "records ratify")
            if record.authority is None or record.applies_to is None:
                raise ValueError(f"{rid} needs authority and applies_to before recognition")
            if not record.source:
                raise ValueError(f"{rid} needs a source before recognition")
            record.status = "ratified"
            record.ratified_text_hash = compute_body_hash(record.body)
            record.ratified_by, record.ratified_at = issuer, at
        elif decision == "supersede":
            if record.status != "ratified":
                raise ValueError(f"{rid} is {record.status}; only a ratified record is superseded")
            successor = records.get(superseded_by or "")
            if successor is None or successor.status != "ratified" or successor.id == rid:
                raise ValueError("supersede needs --superseded-by naming another ratified record")
            record.status, record.superseded_by = "superseded", successor.id
            if successor.supersedes != rid:
                # The successor's link is an authority field too: recognize it in the
                # same act, so both records carry a recognition matching their fields.
                linked = deepcopy(successor)
                linked.supersedes = rid
                linked.recognition = {"decision": "ratify", "by": issuer, "process": process,
                                      "at": at, "change_id": change_id,
                                      "fields_digest": authority_digest(linked)}
                changed.append(linked)
                records = {**records, linked.id: linked}
        elif decision == "retire":
            if record.status != "ratified":
                raise ValueError(f"{rid} is {record.status}; only a ratified record is retired")
            record.status = "retired"
        elif decision == "reject":
            if record.status != "proposed":
                raise ValueError(f"{rid} is {record.status}; reject applies only to a candidate")
            record.status = "retired"
        else:
            raise ValueError(f"unsupported recognition decision {decision!r}")
        record.recognition = {"decision": decision, "by": issuer, "process": process, "at": at,
                              "change_id": change_id, "fields_digest": authority_digest(record)}
        changed.append(record)
    return changed
